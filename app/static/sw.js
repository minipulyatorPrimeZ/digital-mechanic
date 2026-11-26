/* Service worker «Цифровой механик»: приложение ставится на телефон и открывается без сети в смотровой яме —
   оболочка интерфейса из кэша, данные и ответы агента — только по сети (устаревший вердикт хуже, чем никакого). */
const CACHE = "mechanic-shell-v1";
const SHELL = ["/", "/static/style.css", "/static/app.js", "/static/demo.js", "/static/manifest.webmanifest",
  "/static/icons/icon-192.png", "/static/icons/icon-512.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  // сначала сеть (всегда свежая версия), без сети — оболочка из кэша
  e.respondWith(fetch(e.request).then((r) => {
    if (r.ok && (url.pathname === "/" || url.pathname.startsWith("/static/"))) {
      const copy = r.clone();
      caches.open(CACHE).then((c) => c.put(url.pathname === "/" ? "/" : e.request, copy));
    }
    return r;
  }).catch(() => caches.match(url.pathname === "/" ? "/" : e.request)));
});
