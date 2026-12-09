// spark-music service worker: makes the player installable and lets the page open offline.
// Only the page shell and icons are cached. Audio, MIDI and the API always go to the network
// (audio uses Range requests, and the piece list should be live).
const CACHE = "spark-music-__VERSION__";
const SHELL = ["/", "/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/apple-touch-icon.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", e => {
  e.waitUntil(caches.keys()
    // Also drops "sm-shell-v1", left by the first, simpler service worker (commit d53e605).
    .then(ks => Promise.all(ks.filter(k => (k.startsWith("spark-music-") && k !== CACHE) || k.startsWith("sm-shell-"))
      .map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;
  if (req.mode === "navigate") {
    // Network first: the page carries the current piece list. Fall back to the cached copy.
    e.respondWith(fetch(req).then(res => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put("/", copy)); }
      return res;
    }).catch(() => caches.match("/")));
    return;
  }
  if (SHELL.includes(url.pathname)) {
    e.respondWith(caches.match(url.pathname).then(hit => hit || fetch(req)));
  }
});
