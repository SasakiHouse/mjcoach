// mjmiai.js — 麻雀 AI「Miai」（Miai Mahjong by nanomena）の推論エンジン Mikiri の WebAssembly 版を動かす。
//
// 使い方（mjworker.js）:
//   import { loadMiai } from "./mjmiai.js";
//   const miai = await loadMiai({ moduleUrl: "mikiri/mikiri.js", modelBytes, wasmBinary });
//   const id = miai.sessionNew(seat, outcome, bot);    // 席ごとに 1 つ。outcome = 順位の見込みも出すか（コーチだけ）
//                                                      // bot = ボット ID（打ち方のモード。mjcoach/play_modes.py。省くと BOT）
//   const text = await miai.feed(id, eventJson);       // 通知 1 つ → Mikiri の答え（JSON の文字列）
//   miai.feed(id, eventJson, false);                    // 順位の見込みを今回だけ出さない（答えを使わない通知。結果は同じで軽い）
//   miai.sessionFree(id);
//
// 速さのため、席ごとに別のワーカー（mjmiai_worker.js）で計算する（4 席を同時に。SharedArrayBuffer は使わないので
// 特別なヘッダーは要らない）。ワーカーごとに重みを 1 つ持つ（約 50 MB ずつ）。ワーカーを作れない時や
// workers: 0 の時は、このスレッドの中で順に計算する。
// Mikiri は通知ごとに（自分が何もできない通知でも）推論するので、Mortal より計算が多い。
//
// Mikiri の答え（mikiri_session_feed_json）は PC 版（mjcoach/miai.py の MiaiEngine.feed）と同じ。
// Mortal と同じ形の返事に直すのは Python 側（mjcoach/miai.py の MiaiSeat。mobile/py/mjglue.py が使う）。
//
// 中身: mikiri.js・mikiri.wasm・mikiri.json は Mikiri v2612（MIT）の bindings/web を mobile/mikiri/build.sh で
// ビルドした物。mikiri.json（ボットの設定）は mikiri.js が自分の場所から読む。
// 重み riichi-4p-2612.safetensors は Miai Model License 1.0（miai/MODEL-LICENSE.txt）。
//
// 罠:
// - 答えの文字列は Mikiri の中の 1 つの場所に書かれる。次の feed で上書きされるので、すぐ JS の文字列にする。
// - 重みはファイル置き場に置いて mikiri_model_load_file で読む（Mikiri が中に写すので、読んだ後のファイルとバイト列は捨ててよい）。

export const BOT = "B";        // ボット ID の既定（打ち方のモードの「標準」。席ごとに sessionNew の bot で選ぶ）
export const TOP_K = 128;      // 合法手を全部返させる（mjcoach/miai.py の TOP_K と同じ）

/** このスレッドの中で動かす Mikiri（重み 1 つ、席はいくつでも）。feed は同期 */
export async function loadMiaiLocal({ moduleUrl, modelBytes, bot = BOT, topK = TOP_K, wasmBinary } = {}) {
  const { default: createMikiri } = await import(moduleUrl);
  const t0 = performance.now();
  const M = await createMikiri(wasmBinary ? { wasmBinary } : {});
  const lastError = () => M.UTF8ToString(M._mikiri_last_error()) || "不明なエラー";

  const cstr = (s) => {
    const n = M.lengthBytesUTF8(s) + 1;
    const p = M._malloc(n);
    M.stringToUTF8(s, p, n);
    return p;
  };

  const bytes = new Uint8Array(modelBytes);
  const byteLength = bytes.length;
  // 重みは Mikiri の中のファイル置き場（JS 側のメモリ）に置いてから読ませる。WebAssembly のメモリに一度写してから
  // mikiri_model_load_bytes で読むと、中でもう 1 つ写しを作るので、その間 2 つ分（約 100 MB）に広がり、
  // 広がったメモリは後で縮まない（ワーカー 1 つにつき約 50 MB 余分だった）。読み終えたらファイルは消す
  let model;
  if (M.FS && M._mikiri_model_load_file) {
    const path = "/model.safetensors";
    M.FS.writeFile(path, bytes, { canOwn: true });
    const pp = cstr(path);
    try { model = M._mikiri_model_load_file(pp); } finally { M._free(pp); M.FS.unlink(path); }
  } else {
    const mp = M._malloc(bytes.length);
    M.HEAPU8.set(bytes, mp);
    model = M._mikiri_model_load_bytes(mp, bytes.length);
    M._free(mp);
  }
  if (!model) throw new Error("Miai の重みを読めない: " + lastError());
  const initMs = performance.now() - t0;

  const botNames = new Map();  // ボット ID → C の文字列（ずっと使う。セッションを作るたびに渡す）
  const botName = (b) => {
    const k = String(b || bot);
    if (!botNames.has(k)) botNames.set(k, cstr(k));
    return botNames.get(k);
  };
  const sessions = new Map();  // id → { s: Mikiri のセッション, outcome }
  let nextId = 1;

  return {
    initMs,
    info: { engine: "Mikiri v2612 (WebAssembly)", bot, model_bytes: byteLength, workers: 0 },
    sessionNew(seat, outcome = true, b = bot) {
      const s = M._mikiri_session_create_v2(model, Number(seat), 0, botName(b), topK);
      if (!s) throw new Error(`Miai の席を作れない（ボット ${b}）: ` + lastError());
      const id = nextId++;
      sessions.set(id, { s, outcome: outcome ? 1 : 0 });
      return id;
    },
    feed(id, eventJson, outcome = true) {
      const x = sessions.get(id);
      if (!x) throw new Error(`Miai の席 ${id} が無い`);
      const p = cstr(String(eventJson));
      try {
        const r = M._mikiri_session_feed_json(x.s, p, outcome ? x.outcome : 0);
        if (!r) throw new Error("Miai が通知を受け付けない: " + lastError() + "\n通知: " + String(eventJson).slice(0, 300));
        return M.UTF8ToString(r);
      } finally {
        M._free(p);
      }
    },
    sessionFree(id) {
      const x = sessions.get(id);
      if (!x) return;
      sessions.delete(id);
      M._mikiri_session_destroy(x.s);
    },
  };
}

/** 1 つのワーカー（mjmiai_worker.js）とのやり取り。返事は送った順に来る */
function seatWorker(url) {
  const w = new Worker(url, { type: "module" });
  const waiting = new Map();
  let next = 1;
  let broken = null;
  w.onmessage = (e) => {
    const m = e.data || {};
    const p = waiting.get(m.rid);
    if (!p) return;
    waiting.delete(m.rid);
    if (m.error) p.reject(new Error(m.error)); else p.resolve(m.value);
  };
  w.onerror = (e) => {
    broken = new Error("Miai のワーカーが止まった: " + (e.message || "読み込みの失敗"));
    for (const p of waiting.values()) p.reject(broken);
    waiting.clear();
  };
  return {
    call(msg, transfer = []) {
      if (broken) return Promise.reject(broken);
      const rid = next++;
      return new Promise((resolve, reject) => {
        waiting.set(rid, { resolve, reject });
        w.postMessage({ ...msg, rid }, transfer);
      });
    },
    terminate: () => w.terminate(),
  };
}

/**
 * 1 つのワーカーに複数の席を載せた時の順番待ち。ワーカーには 1 つずつ渡し、次に何を渡すかをここで選ぶ。
 * 答えを待たれている席（urgent: その席の手番や鳴きの判断）があれば、その席の通知を先に計算する。
 * 同じ席の通知は必ず届いた順のまま（席ごとの局面の進み方と答えは、順番を入れ替えても変わらない）。
 * 待たれていない席の分は、ほかの人の番の間に追いつく。
 */
function scheduled(sw) {
  const q = [];   // { sid, msg, urgent, resolve, reject }
  let busy = false;
  const pump = () => {
    if (busy || !q.length) return;
    const u = q.findIndex((x) => x.urgent);
    const sid = u < 0 ? q[0].sid : q[u].sid;
    const i = q.findIndex((x) => x.sid === sid);   // その席の一番古い通知から
    const [it] = q.splice(i, 1);
    busy = true;
    sw.call(it.msg).then(it.resolve, it.reject).finally(() => { busy = false; pump(); });
  };
  return {
    call(msg, transfer = [], urgent = false) {
      if (msg.t === "init") return sw.call(msg, transfer);
      return new Promise((resolve, reject) => {
        q.push({ sid: msg.sid, msg, urgent, resolve, reject });
        pump();
      });
    },
    terminate: () => sw.terminate(),
  };
}

/**
 * Miai を用意する。workers 個のワーカーに 1 つずつ重みを持たせ、席を順に割り振る。
 * workers の既定: 4（4 コア未満と答える端末では減らす）。0 ならこのスレッドの中（loadMiaiLocal）。
 */
export async function loadMiai({ moduleUrl, modelBytes, bot = BOT, topK = TOP_K, wasmBinary, workers, workerUrl } = {}) {
  const cores = Number(globalThis.navigator?.hardwareConcurrency) || 2;
  // コーチと相手 3 人で 4 つ。Safari（iPhone）は 6 コアでも 4 と答えるので、4 と答えたら 4 つにする
  // （3 つだと相手 2 人が 1 つを分け合い、その 2 人だけ打つのが遅くなる）。4 未満の端末は 1 つ控える
  const n = workers ?? (cores >= 4 ? 4 : Math.max(1, cores - 1));
  if (n <= 0 || typeof Worker === "undefined") {
    const local = await loadMiaiLocal({ moduleUrl, modelBytes, bot, topK, wasmBinary });
    return { ...local, feed: async (id, json, outcome = true) => local.feed(id, json, outcome) };
  }
  const url = workerUrl || new URL("./mjmiai_worker.js", import.meta.url).href;
  const t0 = performance.now();
  const pool = [];
  // 1 つずつ読む（重みの写しを同時に何個も持たない。スマホのメモリのため）
  for (let i = 0; i < n; i++) {
    const sw = scheduled(seatWorker(url));
    const model = modelBytes.slice(0);
    const wasm = wasmBinary ? wasmBinary.slice(0) : undefined;
    await sw.call({ t: "init", moduleUrl, modelBytes: model, wasmBinary: wasm, bot, topK },
      wasm ? [model, wasm] : [model]);
    pool.push(sw);
  }
  const sessions = new Map();   // id → { w: ワーカー, sid: ワーカーの中の番号 }
  let nextId = 1;
  let turn = 0;
  return {
    initMs: performance.now() - t0,
    info: { engine: "Mikiri v2612 (WebAssembly)", bot, model_bytes: modelBytes.byteLength, workers: n },
    // 作るのは同期（Python の JsBot が作る時に待たないように）。ワーカーの中では届いた順に作る
    sessionNew(seat, outcome = true, b = bot) {
      // コーチ（自分の席。outcome あり）は 1 つのワーカーを独り占めにする。相手の計算の後ろに並ばず、
      // 自分の番のおすすめと採点がすぐ出るように。相手 3 体は残りのワーカーに順に割り振る
      const w = pool.length < 2 ? pool[0] : outcome ? pool[0] : pool[1 + (turn++ % (pool.length - 1))];
      const id = nextId++;
      sessions.set(id, { w, sid: id });
      w.call({ t: "new", sid: id, seat: Number(seat), outcome: !!outcome, bot: String(b || bot) }).catch(() => {});
      return id;
    },
    // urgent: 答えを待っている通知か（既定は待っている。待たずに渡す通知は false）
    feed(id, eventJson, outcome = true, urgent = true) {
      const x = sessions.get(id);
      if (!x) return Promise.reject(new Error(`Miai の席 ${id} が無い`));
      return x.w.call({ t: "feed", sid: x.sid, json: String(eventJson), outcome: !!outcome }, [], !!urgent);
    },
    sessionFree(id) {
      const x = sessions.get(id);
      if (!x) return;
      sessions.delete(id);
      x.w.call({ t: "free", sid: x.sid }).catch(() => {});
    },
  };
}
