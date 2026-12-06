// Service worker mínimo: la app abre aunque no haya señal (con lo último que vio) y los íconos no se re-bajan.
// Las promos y la API van siempre a la red primero: nunca mostramos datos viejos si hay conexión.
const CACHE = "codito-v2";
const BASE = ["/", "/manifest.webmanifest", "/static/icon-192.png", "/static/icon-512.png", "/static/favicon.png"];
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(BASE))); self.skipWaiting(); });
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin) return;
  if (u.pathname.startsWith("/static/")) {
    e.respondWith(caches.match(e.request).then(r => r || fetch(e.request).then(res => {
      const copia = res.clone(); caches.open(CACHE).then(c => c.put(e.request, copia)); return res; })));
    return;
  }
  const pedido = e.request.mode === "navigate" ? new Request(e.request, {cache: "no-cache"}) : e.request;
  e.respondWith(fetch(pedido).then(res => {
    if (res.ok && (u.pathname === "/" || u.pathname.startsWith("/api/promos") || u.pathname.startsWith("/api/meta"))) {
      const copia = res.clone(); caches.open(CACHE).then(c => c.put(e.request, copia));
    }
    return res;
  }).catch(() => caches.match(e.request).then(r => r || caches.match("/"))));
});
