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
const VERSION = "36f9da45a700";
const FILES = {
 "app.js": "e747c3c611f29f42",
 "icon-180.png": "b0bd4e240465f7b9",
 "icon-192.png": "c80e94b821b0d14f",
 "icon-512.png": "ae8810c67d834933",
 "icon-maskable-512.png": "ad6ffaa908122a76",
 "icon.png": "f88262a9badc422b",
 "index.html": "e46679da106053cb",
 "licenses/AGPL-3.0.txt": "8486a10c4393cee1",
 "licenses/MPL-2.0.txt": "24a05c14fa1e7009",
 "licenses/Miai-MODEL-LICENSE.txt": "b11e4bdff0567412",
 "licenses/Mikiri-LICENSE.txt": "146dec692dfc2633",
 "licenses/Python-LICENSE.txt": "cbf0cfb1f11f3250",
 "licenses/mahjong-LICENSE.txt": "47e3745fba1f6656",
 "licenses/riichi-mahjong-tiles-LICENSE.md": "17996c5e7de4cbbc",
 "licenses/お知らせ.txt": "27ecab6c4c3ff184",
 "manifest.webmanifest": "80a360621827ba42",
 "miai/MODEL-LICENSE.txt": "b11e4bdff0567412",
 "miai/riichi-4p-2612.safetensors": "00c647edef44bcce",
 "mikiri/mikiri.js": "edcde50331b2c4a4",
 "mikiri/mikiri.json": "7ddfeddcaea83c98",
 "mikiri/mikiri.wasm": "07c63839d2064329",
 "mjapp.zip": "94edb69a66fb1e9d",
 "mjcore.js": "d63ea6fe5354e14d",
 "mjcore.wasm": "46a870079d440625",
 "mjmiai.js": "ef6f7daf9ab68339",
 "mjmiai_worker.js": "e002d4f3c14d00db",
 "mjoffline.js": "7d85a5e12c73cd5b",
 "mjworker.js": "548135c8bbf8eaa4",
 "phone.css": "26d0f64ed139bcfb",
 "phone.js": "daaad8b6743906f0",
 "pyodide/pyodide-lock.json": "5dc2fc119108bc14",
 "pyodide/pyodide.asm.js": "22514b8be6980e28",
 "pyodide/pyodide.asm.wasm": "e14d49ceca9b4a0e",
 "pyodide/pyodide.esm.js": "1bb8cc14f9405aaa",
 "pyodide/python_stdlib.zip": "2bd3394a145bfbbe",
 "style.css": "f4a2d61017c374f0",
 "tiles/Chun.svg": "6f4a1390d3cd9586",
 "tiles/Haku.svg": "54539e97df69cda5",
 "tiles/Hatsu.svg": "bffb3020921665f4",
 "tiles/Man1.svg": "d7b4250a7a5dd42c",
 "tiles/Man2.svg": "e7243fa19439d2ca",
 "tiles/Man3.svg": "c1d507b51078734e",
 "tiles/Man4.svg": "6c2e5b72b82459d5",
 "tiles/Man5-Dora.svg": "aa287530aead6075",
 "tiles/Man5.svg": "e1e4b8fb663ffa69",
 "tiles/Man6.svg": "96b47ec4f070aa84",
 "tiles/Man7.svg": "76b10577fa5fd6da",
 "tiles/Man8.svg": "f08b074570520f99",
 "tiles/Man9.svg": "15f45b173b253974",
 "tiles/Nan.svg": "9eadd4f657afa138",
 "tiles/Pei.svg": "c826e1078745f205",
 "tiles/Pin1.svg": "063f98f244bf8428",
 "tiles/Pin2.svg": "1737b6cdea8ed9fb",
 "tiles/Pin3.svg": "db8e7f2305c136dd",
 "tiles/Pin4.svg": "f9c57a9dd796d0b7",
 "tiles/Pin5-Dora.svg": "101252e7c4b51ace",
 "tiles/Pin5.svg": "388567eeaf99762b",
 "tiles/Pin6.svg": "5e1f7a01422f4c96",
 "tiles/Pin7.svg": "cdd8f1c5d5271d5f",
 "tiles/Pin8.svg": "dfeeb33b9329a90a",
 "tiles/Pin9.svg": "b5d36c5e55e4bbf7",
 "tiles/Shaa.svg": "78ae2729891c71b1",
 "tiles/Sou1.svg": "eb22fe2ceae56dea",
 "tiles/Sou2.svg": "59dce0fc3774bb78",
 "tiles/Sou3.svg": "3fc57fa77270741a",
 "tiles/Sou4.svg": "7f012c9b61c9bc13",
 "tiles/Sou5-Dora.svg": "8f9e4395e7710e9e",
 "tiles/Sou5.svg": "5fd8479c3e847f3c",
 "tiles/Sou6.svg": "3ddf4506b75916bd",
 "tiles/Sou7.svg": "bb7f2bbee60a40f0",
 "tiles/Sou8.svg": "faaadc132afc1720",
 "tiles/Sou9.svg": "d96f0bf4921e6c51",
 "tiles/Ton.svg": "9078675bca975d14"
};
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
