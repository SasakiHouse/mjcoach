// 麻雀コーチ（スマホ単体版）のサービスワーカー。
// ページのファイルを全部この端末にしまっておき、2 回目からは電波が無くても開けるようにする。
//
// このファイルはひな形。scripts/build_mobile.py が __VERSION__ と __FILES__ を埋めて dist/mobile/sw.js に書き出す。
//   VERSION = 中身全体の印（ファイルが 1 つでも変わると変わる）
//   FILES   = { "ファイルの名前": "中身の印（SHA-256 の先頭）" }。sw.js 自身は入れない
//
// 動き:
//   入れる時（install）  FILES を全部しまう。前の版のしまい場所に同じ印のファイルがあれば、そこから写す
//                        （44MB のモデルを、版が変わるたびに落とし直さないため）。同時に 4 つまで。
//   切り替え（activate） 前の版のしまい場所を消す。新しい版に切り替わるのは、開いているページを全部閉じた後
//                        （対局の途中で中身が入れ替わらないように、skipWaiting はしない）。
//   読み込み（fetch）    FILES にあるファイルは、しまってある物を返す。無ければネットから。
//                        ? 以下（?seed=N など）は見ないで名前だけで探し、応答の URL は頼まれた URL のままにする。
const VERSION = "__VERSION__";
const FILES = __FILES__;
const PREFIX = "mjcoach-";
const CACHE = PREFIX + VERSION;
const META = "__files.json";
const BASE = new URL("./", self.location).pathname;

async function tell(msg) {
  for (const c of await self.clients.matchAll({ includeUncontrolled: true, type: "window" })) c.postMessage(msg);
}

self.addEventListener("install", (e) => {
  e.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    const olds = [];
    for (const k of await caches.keys()) {
      if (!k.startsWith(PREFIX) || k === CACHE) continue;
      const c = await caches.open(k);
      const m = await c.match(META);
      if (m) olds.push([c, await m.json()]);
    }
    const names = Object.keys(FILES);
    const queue = names.slice();
    let done = 0, fetched = 0, copied = 0;
    const work = async () => {
      for (;;) {
        const name = queue.shift();
        if (name === undefined) return;
        // 同じ版のしまい場所に既にある（前の install が途中で止まった時の続き）なら、そのまま
        if (!(await cache.match(name))) {
          let res = null;
          for (const [c, map] of olds) {
            if (map[name] !== FILES[name]) continue;
            res = await c.match(name);
            if (res) break;
          }
          if (res) copied++;
          else {
            res = await fetch(name, { cache: "no-cache" });
            if (!res.ok) throw new Error(`${name}: ${res.status}`);
            fetched++;
          }
          await cache.put(name, res);
        }
        done++;
        tell({ type: "sw-progress", version: VERSION, done, total: names.length });
      }
    };
    await Promise.all([work(), work(), work(), work()]);
    await cache.put(META, new Response(JSON.stringify(FILES), { headers: { "content-type": "application/json" } }));
    tell({ type: "sw-installed", version: VERSION, total: names.length, fetched, copied });
  })());
});

self.addEventListener("activate", (e) => {
  e.waitUntil((async () => {
    for (const k of await caches.keys()) if (k.startsWith(PREFIX) && k !== CACHE) await caches.delete(k);
    await self.clients.claim();
    tell({ type: "sw-active", version: VERSION });
  })());
});

self.addEventListener("message", (e) => {
  if (e.data && e.data.type === "sw-version" && e.source) e.source.postMessage({ type: "sw-active", version: VERSION });
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin || !url.pathname.startsWith(BASE)) return;
  let name;
  try { name = decodeURIComponent(url.pathname.slice(BASE.length)) || "index.html"; } catch { return; }
  if (!(name in FILES)) return;
  e.respondWith((async () => {
    const hit = await (await caches.open(CACHE)).match(name);
    if (!hit) return fetch(req);
    // しまった応答をそのまま返すと、応答の URL が「しまった時の URL」になり、? 以下が消える。ワーカーは自分の URL を
    // 応答の URL から決めるので、mjworker.js?seed=N の種が届かなくなる（確認の時の PC 版との突き合わせがずれた）。
    // 中身と見出しだけを写した新しい応答（URL なし = 頼まれた URL のまま）で返す
    return new Response(hit.body, { status: hit.status, statusText: hit.statusText, headers: hit.headers });
  })());
});
