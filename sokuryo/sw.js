// 測量士 合格トレーナー：オフラインで開けるようにするサービスワーカー
// 版を変えるときは VERSION を上げる。ページ（index.html）はネットを先に見て、つながらなければしまった物を返す。
const VERSION = "2026-12-20-1";
const CACHE = "sokuryo-" + VERSION;
const FILES = ["./", "index.html", "manifest.webmanifest", "icon-180.png", "icon-192.png", "icon-512.png", "icon-maskable-512.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (k.startsWith("sokuryo-") && k !== CACHE) await caches.delete(k);
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  const scope = new URL(self.registration.scope);
  if (url.origin !== scope.origin || !url.pathname.startsWith(scope.pathname)) return;
  if (req.mode === "navigate") {
    e.respondWith((async () => {
      try {
        const res = await fetch(req, { cache: "no-cache" });
        if (res.ok) (await caches.open(CACHE)).put("index.html", res.clone());
        return res;
      } catch {
        return (await caches.match("index.html")) || Response.error();
      }
    })());
    return;
  }
  e.respondWith((async () => (await caches.match(req)) || fetch(req))());
});
