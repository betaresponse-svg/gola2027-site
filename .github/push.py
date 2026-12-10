"""GOLA 2027 web-push sender (runs every 10 minutes from .github/workflows/push.yml in the public site repo).

iPhones (and any browser) that turned on GOLA alerts post their own reminder plan, sealed to this sender
(P-256 ECDH + HKDF-SHA256 + AES-256-GCM), as a retained message on the public MQTT relays:
    gola2027-push-v1/s/<subId>     {"v":1,"k":<ephemeral pub>,"n":<iv>,"c":<ciphertext>}
The plan inside: {"v":1, "sub": <PushSubscription JSON>, "jobs": [{"i","at","t","b","u","g"}], "upd": <ms>}
This script opens each plan, sends every job that is due (not older than 2 hours) and not sent yet, and keeps
the ids it sent in  gola2027-push-v1/sent/<subId>  so a late or repeated run never double-sends.

It never holds the gang code or any gang list: only what each phone chose to send. Logs print counts only.
Secrets: SENDER_PRIV (PEM, P-256), VAPID_PRIVATE (PEM, P-256). Optional: PUSH_BROKERS, PUSH_NOW_MS (tests).
"""
import base64, json, os, sys, threading, time

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ROOT = 'gola2027-push-v1'
MAX_SUBS, MAX_JOBS, MAX_BLOB = 500, 80, 48000
LATE_MS = 2 * 3600 * 1000           # a job more than 2 hours late is dropped, not sent
KEEP_SENT_MS = 4 * 24 * 3600 * 1000  # sent ids are remembered for 4 days
STALE_MS = 45 * 24 * 3600 * 1000     # plans nobody refreshed for 45 days are ignored


def b64u(s):
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def open_blob(priv, blob):
    """Decrypt a phone's sealed plan. Raises on anything malformed."""
    o = json.loads(blob)
    if o.get('v') != 1: raise ValueError('version')
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64u(o['k']))
    shared = priv.exchange(ec.ECDH(), pub)
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b'gola-push-v1').derive(shared)
    plan = json.loads(AESGCM(key).decrypt(b64u(o['n']), b64u(o['c']), None))
    if plan.get('v') != 1 or not isinstance(plan.get('sub'), dict) or not str(plan['sub'].get('endpoint', '')).startswith('https://'):
        raise ValueError('plan')
    return plan


def due(plan, now_ms, sent):
    """Jobs to send now: at <= now, not more than LATE_MS (or the job's own x minutes) late, not sent before."""
    out = []
    for j in (plan.get('jobs') or [])[:MAX_JOBS]:
        try:
            at, i = int(j['at']), str(j['i'])
        except (KeyError, TypeError, ValueError):
            continue
        late = LATE_MS
        try:
            if j.get('x') is not None: late = max(60_000, min(LATE_MS, int(j['x']) * 60_000))   # a job can say "pointless after x minutes"
        except (TypeError, ValueError):
            pass
        if i in sent or at > now_ms or at < now_ms - late:
            continue
        out.append(j)
    return sorted(out, key=lambda j: j['at'])


def payload(j):
    return json.dumps({k: str(j.get(k, ''))[:400] for k in ('t', 'b', 'u', 'g') if j.get(k)}, ensure_ascii=False)


class Relay:
    """Reads retained plans/sent-lists from one or more MQTT brokers and writes sent-lists back."""

    def __init__(self, brokers):
        import paho.mqtt.client as mqtt
        self.clients, self.msgs, self.lock = [], {}, threading.Lock()
        for host, port, tls in brokers:
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f'gola-push-{os.getpid()}-{port}-{int(time.time()) % 100000}')
            if tls: c.tls_set()
            c.on_connect = lambda cl, u, f, rc, p=None: cl.subscribe([(f'{ROOT}/s/+', 1), (f'{ROOT}/sent/+', 1)])
            c.on_message = self._on
            try:
                c.connect(host, port, 30); c.loop_start(); self.clients.append(c)
            except Exception as e:
                print(f'relay {host}: {type(e).__name__}')

    def _on(self, cl, u, m):
        if not m.retain: return
        with self.lock:
            key = m.topic
            if len(self.msgs) < 4 * MAX_SUBS: self.msgs.setdefault(key, []).append(m.payload)

    def collect(self, wait=8):
        time.sleep(wait)
        with self.lock: return dict(self.msgs)

    def publish(self, topic, data):
        for c in self.clients:
            try: c.publish(topic, data, qos=1, retain=True).wait_for_publish(5)
            except Exception: pass

    def close(self):
        for c in self.clients:
            try: c.loop_stop(); c.disconnect()
            except Exception: pass


def run(now_ms, relay, priv, send):
    """One pass. send(subscription, payload) -> HTTP status. Returns counters."""
    got = relay.collect()
    plans, sent = {}, {}
    for topic, vals in got.items():
        part = topic.split('/')
        if len(part) != 3: continue
        sid = part[2][:64]
        if part[1] == 's':
            for v in vals:
                if not v or len(v) > MAX_BLOB: continue
                try:
                    p = open_blob(priv, v.decode('utf-8'))
                except Exception:
                    continue
                if now_ms - int(p.get('upd', 0)) > STALE_MS: continue
                if sid not in plans or int(p.get('upd', 0)) > int(plans[sid].get('upd', 0)): plans[sid] = p
        elif part[1] == 'sent':
            for v in vals:
                try:
                    for i, at in json.loads(v or b'{}').items(): sent.setdefault(sid, {})[str(i)] = max(int(at), sent.get(sid, {}).get(str(i), 0))
                except Exception:
                    pass
    n = {'plans': len(plans), 'sent': 0, 'gone': 0, 'failed': 0}
    for sid, p in list(plans.items())[:MAX_SUBS]:
        mine = sent.get(sid, {})
        todo = due(p, now_ms, mine)
        changed = False
        for j in todo:
            status = send(p['sub'], payload(j))
            if status in (404, 410):
                relay.publish(f'{ROOT}/s/{sid}', b'')   # the phone unsubscribed: forget its plan
                n['gone'] += 1; changed = False; break
            if 200 <= status < 300:
                mine[str(j['i'])] = now_ms; n['sent'] += 1; changed = True
            else:
                n['failed'] += 1
        if changed:
            keep = {i: at for i, at in mine.items() if now_ms - at < KEEP_SENT_MS}
            relay.publish(f'{ROOT}/sent/{sid}', json.dumps(keep).encode())
    return n


def norm_pem(s):
    """A key pasted from a phone can lose its line breaks or gain spaces and \r: rebuild a clean PEM from it."""
    import re
    s = (s or '').replace('\r', '').strip()
    m = re.search(r'-----BEGIN ([A-Z ]+)-----(.*?)-----END \1-----', s, re.S)
    if not m: return s
    body = re.sub(r'\s+', '', m.group(2))
    return f'-----BEGIN {m.group(1)}-----\n' + '\n'.join(body[i:i + 64] for i in range(0, len(body), 64)) + f'\n-----END {m.group(1)}-----\n'


# Who to contact about these pushes. py_vapid only accepts a mailto: or a bare https origin (a path fails to sign).
VAPID_SUB = 'https://betaresponse-svg.github.io'


def webpush_sender(vapid_pem):
    from py_vapid import Vapid
    from pywebpush import WebPushException, webpush
    vapid = Vapid.from_pem(norm_pem(vapid_pem).encode())
    claims_sub = VAPID_SUB

    def why(sub, status, text):
        # Public log: the push service's host, the status and its short reason word, never the endpoint path or keys
        import re
        from urllib.parse import urlparse
        host = urlparse(str((sub or {}).get('endpoint', ''))).hostname or '?'
        reason = re.sub(r'[^A-Za-z0-9 _.:-]', '', str(text or ''))[:90]
        send.fails.append(f'{status} {reason} ({host})')

    def send(sub, data):
        try:
            r = webpush(subscription_info=sub, data=data, vapid_private_key=vapid, vapid_claims={'sub': claims_sub}, ttl=4 * 3600, timeout=15)
            return getattr(r, 'status_code', 201)
        except WebPushException as e:
            st = getattr(e.response, 'status_code', 500) if e.response is not None else 500
            why(sub, st, getattr(e.response, 'text', '') if e.response is not None else str(e)[:90])
            return st
        except Exception as e:
            why(sub, 500, type(e).__name__)
            return 500
    send.fails = []
    return send


def brokers_from_env():
    raw = os.environ.get('PUSH_BROKERS', 'broker.emqx.io:8883:tls,broker.hivemq.com:8883:tls')
    out = []
    for b in raw.split(','):
        host, port, mode = (b.strip().split(':') + ['tls'])[:3]
        out.append((host, int(port), mode == 'tls'))
    return out


def main():
    priv = serialization.load_pem_private_key(norm_pem(os.environ['SENDER_PRIV']).encode(), None)
    send = webpush_sender(os.environ['VAPID_PRIVATE'])
    now_ms = int(os.environ.get('PUSH_NOW_MS') or time.time() * 1000)
    relay = Relay(brokers_from_env())
    try:
        n = run(now_ms, relay, priv, send)
    finally:
        relay.close()
    print(f"push: {n['plans']} phones, {n['sent']} sent, {n['gone']} unsubscribed, {n['failed']} failed")
    for f in getattr(send, 'fails', [])[:10]: print('push: failed', f)


if __name__ == '__main__':
    main()
