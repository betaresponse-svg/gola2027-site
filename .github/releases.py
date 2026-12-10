"""Weekly South Indian theatrical releases → releases.json (runs every Monday on GitHub, see site-extra/).

  python3 releases.py releases.json          fetch, merge into the file, keep 3 weeks back to 6 weeks ahead

Source: Wikipedia's "List of Telugu/Tamil/Malayalam/Kannada films of <year>" pages (public, CC BY-SA), read through the
MediaWiki API. BookMyShow has no public API, so it isn't used. Films added by hand (with "m": 1) are kept while upcoming.
Standard library only.
"""
import datetime, html.parser, json, re, sys, urllib.parse, urllib.request

LANGS = {'te': 'Telugu', 'ta': 'Tamil', 'ml': 'Malayalam', 'kn': 'Kannada'}
MONTHS = {m: i + 1 for i, m in enumerate(['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'])}


class _Tables(html.parser.HTMLParser):
    """Every table as a grid of cell texts, with rowspan/colspan filled in."""
    def __init__(self):
        super().__init__(convert_charrefs=True); self.tables, self.stack = [], []
    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == 'table': self.stack.append({'rows': [], 'row': None, 'cell': None})
        elif not self.stack: return
        t = self.stack[-1] if self.stack else None
        if tag == 'tr' and t: t['row'] = []; t['rows'].append(t['row'])
        elif tag in ('td', 'th') and t and t['row'] is not None:
            t['cell'] = {'text': [], 'rs': int(re.sub(r'\D', '', a.get('rowspan', '1')) or 1), 'cs': int(re.sub(r'\D', '', a.get('colspan', '1')) or 1), 'th': tag == 'th'}
            t['row'].append(t['cell'])
        elif tag == 'br' and t and t['cell'] is not None: t['cell']['text'].append('\n')
        elif tag == 'sup' and t and t['cell'] is not None: t['cell']['skip'] = t['cell'].get('skip', 0) + 1
    def handle_endtag(self, tag):
        if not self.stack: return
        t = self.stack[-1]
        if tag == 'sup' and t['cell'] is not None: t['cell']['skip'] = max(0, t['cell'].get('skip', 0) - 1)
        elif tag in ('td', 'th'): t['cell'] = None
        elif tag == 'table': self.tables.append(_grid(self.stack.pop()['rows']))
    def handle_data(self, d):
        if self.stack and self.stack[-1]['cell'] is not None and not self.stack[-1]['cell'].get('skip'): self.stack[-1]['cell']['text'].append(d)


def _grid(rows):
    out, carry = [], {}
    for r in rows:
        line, ci, cells = [], 0, list(r)
        while cells or ci in carry:
            if ci in carry:
                txt, left, th = carry[ci]; line.append((txt, th))
                if left > 1: carry[ci] = (txt, left - 1, th)
                else: del carry[ci]
                ci += 1; continue
            c = cells.pop(0); txt = ''.join(c['text']).strip()
            for k in range(c['cs']):
                line.append((txt, c['th']))
                if c['rs'] > 1: carry[ci] = (txt, c['rs'] - 1, c['th'])
                ci += 1
        out.append(line)
    return out


def _names(s):
    return [x.strip() for x in re.split(r'[\n;,]+', s or '') if x.strip()][:4]


def parse(page_html, lang, year):
    """Films from the release tables of one Wikipedia list page: [{t, l, d, s}]"""
    p = _Tables(); p.feed(page_html); films = []
    for g in p.tables:
        if not g: continue
        head = [t.lower() for t, th in g[0]]
        if not any('opening' in h for h in head) or 'title' not in head: continue
        ti = head.index('title'); ci = next((i for i, h in enumerate(head) if h.startswith('cast') or 'starring' in h), None)
        for row in g[1:]:
            if len(row) <= ti or all(th for _, th in row): continue
            mon = re.sub(r'[^A-Z]', '', row[0][0].upper())[:3]; day = re.sub(r'\D', '', row[1][0])
            title = re.sub(r'\s+', ' ', row[ti][0].replace('\n', ' ')).strip()
            if mon not in MONTHS or not day or not title: continue
            try: d = datetime.date(year, MONTHS[mon], int(day))
            except ValueError: continue
            films.append({'t': title, 'l': lang, 'd': d.isoformat(), 's': _names(row[ci][0]) if ci is not None and ci < len(row) else []})
    return films


def merge(old, new, today, back=21, ahead=42):
    """New films win; hand-added upcoming ones ("m": 1) stay; everything outside the window drops."""
    t = datetime.date.fromisoformat(today); lo, hi = (t - datetime.timedelta(days=back)).isoformat(), (t + datetime.timedelta(days=ahead)).isoformat()
    seen, out = set(), []
    key = lambda f: (re.sub(r'\W+', '', f['t'].lower()), f['l'])
    for f in new + [f for f in old if f.get('m')]:
        if not (lo <= f['d'] <= hi) or key(f) in seen: continue
        seen.add(key(f)); out.append(f)
    return sorted(out, key=lambda f: (f['d'], list(LANGS).index(f['l']) if f['l'] in LANGS else 9))


def fetch(lang, year):
    page = f'List of {LANGS[lang]} films of {year}'
    url = 'https://en.wikipedia.org/w/api.php?' + urllib.parse.urlencode({'action': 'parse', 'page': page, 'prop': 'text', 'format': 'json', 'formatversion': 2, 'redirects': 1})
    req = urllib.request.Request(url, headers={'User-Agent': 'GOLA2027-releases/1.0 (https://betaresponse-svg.github.io/gola2027-site/)'})
    with urllib.request.urlopen(req, timeout=30) as r: data = json.load(r)
    return parse(data.get('parse', {}).get('text', ''), lang, year)


def main(path):
    today = datetime.date.today(); years = sorted({today.year, (today + datetime.timedelta(days=42)).year})
    try: old = json.load(open(path)).get('films', [])
    except Exception: old = []
    new, errors = [], []
    for lang in LANGS:
        for y in years:
            try: got = fetch(lang, y); new += got; print(f'{LANGS[lang]} {y}: {len(got)} films')
            except Exception as e: errors.append(f'{lang} {y}: {e}'); print('skip', lang, y, e)
    if not new: print('nothing fetched, keeping the old file'); return 1
    films = merge(old, new, today.isoformat())
    json.dump({'updated': today.isoformat(), 'source': 'Wikipedia lists of Telugu, Tamil, Malayalam and Kannada films (CC BY-SA)', 'films': films}, open(path, 'w'), ensure_ascii=False, indent=0)
    print(len(films), 'films in the window', '; errors:', errors or 'none')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'releases.json'))
