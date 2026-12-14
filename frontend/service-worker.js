// ScentHunter PWA (Fase 11) — prezzi MAI stantii spacciati per attuali:
// - app shell/statici: cache-first con versione (aggiornamento controllato)
// - navigazione e API/offerte: network-first; offline = pagina offline,
//   mai prezzi vecchi dalla cache senza avviso.
const VERSION = "scenthunter-v1";
const SHELL = ["/offline.html", "/manifest.webmanifest"];
self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((keys) =>
    Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET") return;
  const isApi = url.pathname.startsWith("/api/");
  if (isApi || e.request.mode === "navigate") {
    // Network-first: offerte sempre fresche da PostgreSQL via API.
    e.respondWith(fetch(e.request).catch(() =>
      e.request.mode === "navigate"
        ? caches.match("/offline.html")
        : new Response(JSON.stringify({error: "offline", offers: []}),
                       {status: 503, headers: {"Content-Type": "application/json"}})));
    return;
  }
  e.respondWith(caches.match(e.request).then((hit) => hit || fetch(e.request).then((res) => {
    const copy = res.clone();
    caches.open(VERSION).then((c) => c.put(e.request, copy));
    return res;
  })));
});
