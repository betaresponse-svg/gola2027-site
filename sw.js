/* GOLA 2027 service worker
   - The page itself (index.html): network-first, so every deploy reaches installed phones; cached copy when offline.
   - Icons, manifest and bundled fonts: cache-first (instant, offline).
   - Art (art/*.webp): stale-while-revalidate, so a re-generated drawing reaches phones on the next open.
   - calendar-2027.json, gang-pack.json, releases.json, ipl-2027.json: network-first, so new jokes (and the IPL schedule) ship without an app update.
   - Google Fonts: stale-while-revalidate. */
const SHELL = 'gola-shell-v72', DATA = 'gola-data-v1', FONTS = 'gola-fonts-v1';
const SHELL_FILES = ['./', 'index.html', 'art/logo-gola.webp', 'art/logo-gola-k.png', 'opening-intro.mp4', 'manifest.webmanifest', 'icon.svg', 'icon-192.png', 'icon-512.png', 'apple-touch-icon.png', 'favicon-32.png', 'fonts/bangers.woff2', 'fonts/bebas-neue.woff2', 'fonts/ramabhadra.woff2', 'fonts/shantell-sans.woff2', 'fonts/permanent-marker.woff2', 'fonts/gochi-hand.woff2', 'fonts/gidugu.woff2', 'fonts/gola-ink.woff2', 'fonts/poppins-bold.woff2', 'art/ebk-logo.webp', 'ipl-2027.json'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(SHELL_FILES)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  const keep = [SHELL, DATA, FONTS];
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => !keep.includes(k)).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  if (/calendar-2027\.json$|gang-pack\.json$|widget-feed-2027\.json$|releases\.json$|ipl-2027\.json$/.test(url.pathname)) {
    e.respondWith(fetch(e.request).then(r => { const copy = r.clone(); if (r.ok) caches.open(DATA).then(c => c.put(e.request, copy)); return r; })
      .catch(() => caches.match(e.request)));
    return;
  }
  if (/fonts\.(googleapis|gstatic)\.com$/.test(url.hostname)) {
    e.respondWith(caches.open(FONTS).then(async c => {
      const hit = await c.match(e.request);
      const net = fetch(e.request).then(r => { c.put(e.request, r.clone()); return r; }).catch(() => hit);
      return hit || net;
    }));
    return;
  }
  if (url.origin === location.origin && (e.request.mode === 'navigate' || /\/(index\.html)?$/.test(url.pathname))) {
    e.respondWith(fetch(e.request).then(r => { const copy = r.clone(); if (r.ok) caches.open(SHELL).then(c => c.put('index.html', copy)); return r; })
      .catch(() => caches.match('index.html')));
    return;
  }
  if (url.origin === location.origin && /\/art\//.test(url.pathname)) {
    e.respondWith(caches.open(SHELL).then(async c => {
      const hit = await c.match(e.request, {ignoreSearch: true});
      const net = fetch(e.request).then(r => { if (r.ok) c.put(e.request, r.clone()); return r; }).catch(() => hit);
      return hit || net;
    }));
    return;
  }
  if (url.origin === location.origin) {
    e.respondWith(caches.match(e.request, {ignoreSearch: true}).then(hit => hit || fetch(e.request).then(r => {
      if (r.ok && /\/fonts\//.test(url.pathname)) { const copy = r.clone(); caches.open(SHELL).then(c => c.put(e.request, copy)); }
      return r;
    })));
  }
});

// ---- GOLA alerts (Web Push from .github/push.py in the site repo): show it, and open GOLA where it points ----
self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (x) { d = {t: 'GOLA 2027', b: e.data ? e.data.text() : ''}; }
  e.waitUntil(self.registration.showNotification(d.t || 'GOLA 2027', {
    body: d.b || '', icon: 'icon-192.png', badge: 'icon-192.png', tag: d.g || undefined, renotify: !!d.g, data: {u: d.u || '#'}
  }));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const u = (e.notification.data && e.notification.data.u) || '#';
  e.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(cs => {
    for (const c of cs) if ('focus' in c) { c.postMessage({golaOpen: u}); return c.focus(); }   // the page routes it (golaRoute)
    return self.clients.openWindow(new URL('./' + u, self.registration.scope).href);
  }));
});
