// mjworker.js — スマホ単体版（サーバーなし・ブラウザの中だけで動く版）の中身を全部動かす Web Worker（ES モジュール）。
//
// 中で動かす物:
//   Pyodide（ブラウザの中の Python）… mjcoach の WebSession（卓・コーチ・理由。PC 版の server.Session と同じ文を同じ順で送る）
//   mjcore.wasm（mjcore.js）……………… Mortal のルール（libriichi の写し）。Python からは libriichi の代わり
//   mikiri.wasm（mjmiai.js）…………………… 麻雀 AI「Miai」（Miai Mahjong by nanomena）の推論エンジン Mikiri。1 スレッド
// ページ（web/app.js。window.MJ_LOCAL = true の時）とは postMessage でやり取りする。
//
//   ページ → ワーカー:
//     {t:"msg", data}               data = PC 版で WebSocket に送っていた JSON の文字列そのまま
//     {t:"api", id, path}           path = PC 版の fetch の URL（"/api/games" など）
//   ワーカー → ページ:
//     {t:"msg", data}               data = PC 版で WebSocket から来ていた JSON の文字列そのまま
//     {t:"api", id, status, body}   body = PC 版の fetch の中身（JSON の文字列）
//     {t:"progress", step, loaded, total}   読み込みの進み具合（バイト）。step はファイル（python・stdlib・engine・
//                                   model・rules・app）か段階（setup）。total 0 は大きさが分からない
//                                   （engine は mikiri.wasm、model は Miai の重み riichi-4p-2612.safetensors）
//     {t:"ready", timings, info}    準備完了（hello を送った後）。timings は読み込みにかかった時間の内訳（ミリ秒）
//     {t:"fatal", text}             止まった・例外（Python は traceback の最後の数行）
//   準備が済む前に来た msg・api は、済んでから順に処理する。
//
// ファイルの並びは dist/mobile（scripts/build_mobile.py が作る）。下の PATHS がこのファイルからの場所。
// .mjs は .js に名前を変えて置く（.mjs を text/plain で返すサーバーがある。この PC の python -m http.server も）。
// Pyodide は pyodide.asm を自分で import して createPyodideModule で渡す（Pyodide が .mjs の名前で読みに行かないように）。
//
// 確かめる時だけ: ワーカーの URL に ?seed=N（app.js がページの ?seed=N を渡す）→ WebSession の種（牌山と席が決まる）。
// テスト用の問い合わせ: {t:"api", path:"/local/stats"} → 読み込みの内訳とボットの時間（画面は使わない）。
//
// 1 スレッドの理由: スレッド（SharedArrayBuffer）は COOP/COEP のヘッダーが要り、ふつうの静的な置き場所に
// そのまま置けない。代わりに Miai は席ごとに別のワーカー（mjmiai_worker.js）で同時に計算する（mjmiai.js）。
//
// 罠:
// - Pyodide の今の版は JS の null を None ではなく jsnull にする。Python に返す「無い」は空の文字列にしている。
// - 浅い所（/app）に Python のファイルを置くと mjcoach の parents[1] が IndexError。/srv/mj/app に置く。

import { loadMjCore, pyBridge } from "./mjcore.js";
import { loadMiai } from "./mjmiai.js";

const PATHS = {
  pyodideDir: "pyodide/",                     // Pyodide の indexURL（pyodide.asm.wasm・python_stdlib.zip・pyodide-lock.json）
  pyodideJs: "pyodide/pyodide.esm.js",        // 元の名前 pyodide.mjs
  pyodideAsm: "pyodide/pyodide.asm.js",       // 元の名前 pyodide.asm.mjs
  mikiriJs: "mikiri/mikiri.js",               // 元の名前 mikiri.mjs（mikiri.json も同じフォルダから読む）
  mikiriWasm: "mikiri/mikiri.wasm",
  model: "miai/riichi-4p-2612.safetensors",   // Miai Model License 1.0（同じフォルダの MODEL-LICENSE.txt）
  mjcore: "mjcore.wasm",
  app: "mjapp.zip",                           // Python の中身（mjcoach・mahjong・libriichi の代わり・mjglue.py）
};
const APP_DIR = "/srv/mj/app";
const at = (p) => new URL(p, import.meta.url).href;

// 進み具合を出すファイル（URL の終わり → step の名前）
const STEPS = [
  ["pyodide.asm.wasm", "python"], ["python_stdlib.zip", "stdlib"], ["mikiri.wasm", "engine"],
  ["riichi-4p-2612.safetensors", "model"], ["mjcore.wasm", "rules"], ["mjapp.zip", "app"],
];

// ---------------------------------------------------------------- ページへ
const post = (m) => self.postMessage(m);
let ready = false;
let failed = false;

/** 例外を画面に出す。準備が済む前は最初の 1 つだけ（後のは同じ原因の続きのことが多い） */
function fatal(text) {
  text = String(text || "不明なエラー");
  console.error("[mjworker]", text);
  if (!ready) {
    if (failed) return;
    failed = true;
  }
  post({ t: "fatal", text });
}
const errText = (e) => {
  if (!e) return "不明なエラー";
  const s = String(e.stack || e.message || e);
  // Python の例外（PythonError）は traceback 全体が入っている。最後の数行だけにする
  const lines = s.trimEnd().split("\n");
  return lines.length > 14 ? lines.slice(-14).join("\n") : s;
};
self.addEventListener("error", (e) => fatal(errText(e.error || e.message)));
self.addEventListener("unhandledrejection", (e) => fatal(errText(e.reason)));

// ---------------------------------------------------------------- 読み込みの進み具合（fetch を包んで、届いたバイトを数える）
const realFetch = globalThis.fetch.bind(globalThis);
globalThis.fetch = async function (input, init) {
  const res = await realFetch(input, init);
  try {
    const u = String(typeof input === "string" || input instanceof URL ? input : input.url).split("?")[0];
    const hit = STEPS.find(([name]) => u.endsWith("/" + name));
    if (hit && res.ok && res.body) countBytes(hit[1], res.clone(), res.headers);
  } catch (e) { /* 進み具合が出ないだけ */ }
  return res;
};
async function countBytes(step, res, headers) {
  const enc = headers.get("content-encoding");
  // 圧縮して送られた時は content-length が圧縮後の大きさなので、全体は「分からない」にする
  const total = !enc || enc === "identity" ? Number(headers.get("content-length")) || 0 : 0;
  let loaded = 0;
  let last = 0;
  post({ t: "progress", step, loaded, total });
  try {
    const reader = res.body.getReader();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      loaded += value.byteLength;
      const now = performance.now();
      if (now - last > 150) { last = now; post({ t: "progress", step, loaded, total }); }
    }
  } catch (e) { /* 読み込みの失敗は、読んでいる側（Pyodide など）が出す */ }
  post({ t: "progress", step, loaded, total: total || loaded });
}

// ---------------------------------------------------------------- Python の標準出力・標準エラー
// WebSession は対局の中の例外を traceback.print_exc で書いて続ける（PC 版と同じ）。ここでは黙って止まらないように、
// 標準エラーに traceback が出たら最後の数行を fatal で画面に出す。それ以外（警告など）は console だけ。
let errLines = [];
let errTimer = 0;
function onStderr(line) {
  console.warn("[py]", line);
  errLines.push(line);
  clearTimeout(errTimer);
  errTimer = setTimeout(() => {
    const lines = errLines;
    errLines = [];
    const k = lines.findIndex((l) => l.startsWith("Traceback (most recent call last)"));
    if (k >= 0) fatal("Python の例外:\n" + lines.slice(Math.max(k, lines.length - 12)).join("\n"));
  }, 80);
}

// ---------------------------------------------------------------- 置き場所（IndexedDB）
// DB "mjcoach"（版 1）: settings（キー "settings" → 設定の JSON）、games（牌譜の id → 牌譜の JSON）、
// metas（牌譜の id → 一覧用の小さい JSON）。中身は文字列のまま置く（Python が JSON にした物）。
const DB_NAME = "mjcoach";
let dbPromise = null;
function openDb() {
  if (!dbPromise) {
    dbPromise = new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        for (const s of ["settings", "games", "metas"]) if (!db.objectStoreNames.contains(s)) db.createObjectStore(s);
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error("IndexedDB を開けない"));
    });
  }
  return dbPromise;
}
/** 1 つのトランザクション。fn(tx, done) の done に渡した値を、書き終わってから返す */
async function idb(stores, mode, fn) {
  const db = await openDb();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(stores, mode);
    let out;
    fn(tx, (v) => { out = v; });
    tx.oncomplete = () => resolve(out);
    tx.onerror = () => reject(tx.error || new Error("IndexedDB の読み書きに失敗"));
    tx.onabort = () => reject(tx.error || new Error("IndexedDB の読み書きが取り消された"));
  });
}
const idbGet = (store, key) => idb([store], "readonly", (tx, done) => {
  const r = tx.objectStore(store).get(key);
  r.onsuccess = () => done(typeof r.result === "string" ? r.result : "");
});
const store = {
  store_get_settings: () => idbGet("settings", "settings"),
  store_put_settings: (text) => idb(["settings"], "readwrite", (tx) => { tx.objectStore("settings").put(String(text), "settings"); }),
  store_list_games: () => idb(["metas"], "readonly", (tx, done) => {
    const r = tx.objectStore("metas").getAll();
    r.onsuccess = () => done("[" + r.result.filter((s) => typeof s === "string").join(",") + "]");
  }),
  store_get_game: (id) => idbGet("games", String(id)),
  store_put_game: (id, record, meta) => idb(["games", "metas"], "readwrite", (tx) => {
    tx.objectStore("games").put(String(record), String(id));
    tx.objectStore("metas").put(String(meta), String(id));
  }),
};

// ---------------------------------------------------------------- 書き出しと読み込み（データの引っ越し）
// iPhone はホーム画面のアプリを消すと、置き場所（IndexedDB）も消えることが多い。牌譜と設定を 1 つの
// ファイルに書き出し、入れ直した後に読み込めるようにする。ファイルの中身は置き場所の文字列そのまま。
const BACKUP_FORMAT = "mjcoach-backup";
const validId = (id) => typeof id === "string" && id.length > 0 && id.length <= 120 && /^[A-Za-z0-9_-]+$/.test(id);
const isObjText = (s) => {
  if (typeof s !== "string") return false;
  try { const v = JSON.parse(s); return v !== null && typeof v === "object" && !Array.isArray(v); } catch { return false; }
};

async function exportData() {
  const [settings, ids, games, metaVals, metaKeys] = await idb(["settings", "games", "metas"], "readonly", (tx, done) => {
    const out = [null, [], [], [], []];
    const s = tx.objectStore("settings").get("settings");
    s.onsuccess = () => { out[0] = typeof s.result === "string" ? s.result : null; };
    const k = tx.objectStore("games").getAllKeys();
    k.onsuccess = () => { out[1] = k.result; };
    const g = tx.objectStore("games").getAll();
    g.onsuccess = () => { out[2] = g.result; };
    const m = tx.objectStore("metas").getAll();
    m.onsuccess = () => { out[3] = m.result; };
    const mk = tx.objectStore("metas").getAllKeys();
    mk.onsuccess = () => { out[4] = mk.result; };
    done(out);
  });
  const metas = new Map(metaKeys.map((key, i) => [key, metaVals[i]]));
  const list = [];
  ids.forEach((id, i) => {
    const meta = metas.get(id);
    if (typeof games[i] === "string" && typeof meta === "string") list.push({ id: String(id), record: games[i], meta });
  });
  return JSON.stringify({ format: BACKUP_FORMAT, version: 1, exported_at: new Date().toISOString(),
    settings, games: list });
}

/** 読み込む。壊れていたら何も書かずに投げる。同じ id の牌譜がもうあれば飛ばす（上書きしない） */
async function importData(text) {
  let d;
  try { d = JSON.parse(String(text)); } catch { throw new Error("麻雀コーチの書き出したファイルではありません（JSON として読めない）"); }
  if (!d || d.format !== BACKUP_FORMAT || d.version !== 1 || !Array.isArray(d.games)) {
    throw new Error("麻雀コーチの書き出したファイルではありません");
  }
  if (d.settings !== null && d.settings !== undefined && !isObjText(d.settings)) throw new Error("ファイルの設定が壊れています");
  const seen = new Set();
  for (const g of d.games) {
    if (!g || !validId(g.id) || !isObjText(g.record) || !isObjText(g.meta) || seen.has(g.id)) {
      throw new Error("ファイルの牌譜が壊れています（何も読み込んでいません）");
    }
    seen.add(g.id);
  }
  const added = await idb(["games", "metas"], "readwrite", (tx, done) => {
    const keys = tx.objectStore("games").getAllKeys();
    keys.onsuccess = () => {
      const have = new Set(keys.result.map(String));
      let n = 0;
      for (const g of d.games) {
        if (have.has(g.id)) continue;
        tx.objectStore("games").put(g.record, g.id);
        tx.objectStore("metas").put(g.meta, g.id);
        n++;
      }
      done(n);
    };
  });
  return { added, skipped: d.games.length - added, settings: d.settings ? JSON.parse(d.settings) : null };
}

async function dataCall(m) {
  try {
    const value = m.t === "export" ? await exportData() : await importData(m.text);
    post({ t: m.t, id: m.id, ok: true, value });
  } catch (e) {
    post({ t: m.t, id: m.id, ok: false, error: String(e && e.message || e) });
  }
}

// ---------------------------------------------------------------- ボット（mjmiai.js）と時間の記録
const stats = { load: null, info: null, bots: {} };
function note(role, totalMs) {
  const s = stats.bots[role] || (stats.bots[role] = { calls: 0, total: [] });
  s.calls++;
  if (s.total.length < 20000) s.total.push(totalMs);
}
function summary(a) {
  if (!a.length) return null;
  const b = [...a].sort((x, y) => x - y);
  const q = (p) => +b[Math.min(b.length - 1, Math.floor(p * b.length))].toFixed(1);
  return { n: b.length, mean: +(b.reduce((x, y) => x + y, 0) / b.length).toFixed(1), median: q(0.5), p90: q(0.9), max: q(1) };
}
function statsBody() {
  const bots = {};
  for (const [role, s] of Object.entries(stats.bots)) bots[role] = { calls: s.calls, total_ms: summary(s.total) };
  return { load: stats.load, info: stats.info, bots };
}

function makeHost(miai) {
  const bots = new Map();   // id → role
  const failed = new Map(); // id → 待たずに渡した通知（bot_push）で起きたエラー。次の bot_react で投げる
  return {
    post_msg: (text) => post({ t: "msg", data: String(text) }),
    post_api: (id, status, body) => post({ t: "api", id, status, body: String(body) }),
    post_fatal: (text) => fatal(text),
    // bot: ボット ID（打ち方のモード。mjcoach/play_modes.py）。無ければ mjmiai.js の BOT
    bot_new: (seat, role, bot) => {
      const id = miai.sessionNew(Number(seat), String(role) === "coach",   // 順位の見込みはコーチだけ
        bot === undefined || bot === null ? undefined : String(bot));
      bots.set(id, String(role));
      return id;
    },
    bot_free: (id) => {
      if (!bots.has(id)) return;
      bots.delete(id);
      failed.delete(id);
      miai.sessionFree(id);
    },
    // その席が何もできない通知は、答えを待たずに渡す（Miai の中の局面だけ進める）。
    // 席ごとのワーカーは届いた順に計算するので、次の bot_react の答えはこれを全部読んだ後の物になる
    bot_push: (id, eventJson) => {
      const role = bots.get(id);
      if (role === undefined) return;
      const t0 = performance.now();
      // 順位の見込み（コーチだけ）も要らない。出さなくても局面の進み方（以後の答え）は同じ
      Promise.resolve(miai.feed(id, String(eventJson), false, false)).then(   // 待たれていない（後回しにしてよい）
        () => note(role + "_bg", performance.now() - t0),
        (e) => { if (bots.has(id) && !failed.has(id)) failed.set(id, e); },
      );
    },
    // 席ごとのワーカーで計算する（mjmiai.js）。Python は 4 席ぶんを同時に await する
    bot_react: async (id, eventJson) => {
      const role = bots.get(id);
      if (role === undefined) return "{}";   // 閉じたボット。答えはもう使われない
      if (failed.has(id)) throw failed.get(id);
      const t0 = performance.now();
      try {
        const text = await miai.feed(id, String(eventJson));
        note(role, performance.now() - t0);
        return text;
      } catch (e) {
        if (!bots.has(id)) return "{}";      // 対局をやめた後の失敗は、もう誰も待っていない
        throw e;
      }
    },
    ...store,
  };
}

// ---------------------------------------------------------------- 読み込み
async function fetchBytes(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${url} を読めない: ${res.status}`);
  return res.arrayBuffer();
}

async function startPython() {
  const { loadPyodide } = await import(at(PATHS.pyodideJs));
  const { default: createPyodideModule } = await import(at(PATHS.pyodideAsm));
  return loadPyodide({
    indexURL: at(PATHS.pyodideDir), createPyodideModule,
    stdout: (line) => console.log("[py]", line), stderr: onStderr,
  });
}

function seedFromUrl() {
  const s = new URL(self.location.href).searchParams.get("seed");
  return s !== null && /^\d{1,15}$/.test(s) ? Number(s) : null;
}

let handlers = null;   // { onMsg, onApi }（Python の関数）。準備が済んでから
const queue = [];

async function init() {
  const t0 = performance.now();
  const timings = {};
  const timed = (name, p) => {
    const s = performance.now();
    return p.then((v) => { timings[name] = Math.round(performance.now() - s); return v; });
  };
  // 全部を並べて読む（全部の大きさが最初に分かる）。Miai の重みは読み込んだら Mikiri の中に写して捨てる
  const modelP = timed("model_download_ms", fetchBytes(at(PATHS.model)));
  const engineP = timed("engine_download_ms", fetchBytes(at(PATHS.mikiriWasm)));
  const [py, core, zip, miai] = await Promise.all([
    timed("python_ms", startPython()),
    timed("rules_ms", loadMjCore({ wasmUrl: at(PATHS.mjcore) })),
    timed("app_download_ms", fetchBytes(at(PATHS.app))),
    timed("ai_ms", Promise.all([modelP, engineP]).then(([modelBytes, wasmBinary]) => loadMiai({
      moduleUrl: at(PATHS.mikiriJs), modelBytes, wasmBinary }))),
  ]);
  timings.download_ms = Math.round(performance.now() - t0);
  post({ t: "progress", step: "setup", loaded: 0, total: 0 });

  let t = performance.now();
  py.registerJsModule("mjcore_js", pyBridge(core));
  py.registerJsModule("mjworker_js", makeHost(miai));
  py.unpackArchive(zip, "zip", { extractDir: APP_DIR });
  py.runPython(`import sys\nif ${JSON.stringify(APP_DIR)} not in sys.path: sys.path.insert(0, ${JSON.stringify(APP_DIR)})`);
  timings.unpack_ms = Math.round(performance.now() - t);
  t = performance.now();
  const glue = py.pyimport("mjglue");   // mjcoach.websession・mahjong などをここで読み込む
  timings.import_ms = Math.round(performance.now() - t);
  t = performance.now();
  const seed = seedFromUrl();
  await py.runPythonAsync(`import mjglue\nawait mjglue.start(${seed === null ? "None" : seed})`);
  timings.session_ms = Math.round(performance.now() - t);
  timings.total_ms = Math.round(performance.now() - t0);
  handlers = { onMsg: glue.on_msg, onApi: glue.on_api };

  const info = {
    pyodide: py.version, python: py.runPython("import sys; sys.version.split()[0]"),
    mjcore: core.version, mjcore_init_ms: +core.initMs.toFixed(1), miai: miai.info,
    miai_init_ms: +miai.initMs.toFixed(1), seed,
  };
  stats.load = timings;
  stats.info = info;
  ready = true;
  post({ t: "ready", timings, info });
  while (queue.length) dispatch(queue.shift());
}

function dispatch(m) {
  try {
    if (m.t === "msg") {
      handlers.onMsg(String(m.data));
    } else if (m.t === "api") {
      const path = String(m.path);
      if (path === "/local/stats") post({ t: "api", id: m.id, status: 200, body: JSON.stringify(statsBody()) });
      else handlers.onApi(m.id, path);
    }
  } catch (e) {
    if (m.t === "api") post({ t: "api", id: m.id, status: 500, body: JSON.stringify({ error: "internal error" }) });
    fatal(errText(e));
  }
}

self.onmessage = (e) => {
  const m = e.data || {};
  // 書き出し・読み込みは置き場所だけを使う（Python や Miai の読み込みを待たない。失敗していても使える）
  if (m.t === "export" || m.t === "import") { dataCall(m); return; }
  if (failed && !ready) {
    // 読み込みに失敗した後: 問い合わせには答えだけ返す（ページが待ち続けないように）
    if (m.t === "api") post({ t: "api", id: m.id, status: 503, body: JSON.stringify({ error: "not ready" }) });
    return;
  }
  if (!ready) { queue.push(m); return; }
  dispatch(m);
};

init().catch((e) => {
  fatal("読み込みに失敗しました:\n" + errText(e));
  for (const m of queue.splice(0)) {
    if (m.t === "api") post({ t: "api", id: m.id, status: 503, body: JSON.stringify({ error: "not ready" }) });
  }
});
