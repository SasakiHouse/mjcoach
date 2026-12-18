// mjmiai_worker.js — Miai（Mikiri）を 1 つ動かすワーカー。mjmiai.js の loadMiai が席の数だけ作る。
//
// 受け取る物（どれも rid 付き。答えは {rid, value} か {rid, error}。届いた順に 1 つずつ処理する）:
//   {t:"init", moduleUrl, modelBytes, wasmBinary, bot, topK}   Mikiri と重みを読む
//   {t:"new", sid, seat, outcome, bot}                         席を作る（sid は呼ぶ側が決めた番号。bot はボット ID）
//   {t:"feed", sid, json, outcome}                             通知 1 つ → Mikiri の答え（JSON の文字列）
//   {t:"free", sid}                                            席を消す

import { loadMiaiLocal } from "./mjmiai.js";

let miai = null;
const ids = new Map();   // 呼ぶ側の sid → loadMiaiLocal の id
let chain = Promise.resolve();

async function handle(m) {
  if (m.t === "init") {
    miai = await loadMiaiLocal({ moduleUrl: m.moduleUrl, modelBytes: m.modelBytes, wasmBinary: m.wasmBinary,
      bot: m.bot, topK: m.topK });
    return miai.initMs;
  }
  if (!miai) throw new Error("Miai のワーカーがまだ読み込んでいない");
  if (m.t === "new") { ids.set(m.sid, miai.sessionNew(m.seat, m.outcome, m.bot)); return m.sid; }
  if (m.t === "feed") {
    const id = ids.get(m.sid);
    if (id === undefined) throw new Error(`Miai の席 ${m.sid} が無い`);
    return miai.feed(id, m.json, m.outcome !== false);
  }
  if (m.t === "free") {
    const id = ids.get(m.sid);
    ids.delete(m.sid);
    if (id !== undefined) miai.sessionFree(id);
    return null;
  }
  throw new Error("知らない命令: " + m.t);
}

self.onmessage = (e) => {
  const m = e.data || {};
  chain = chain.then(() => handle(m)).then(
    (value) => self.postMessage({ rid: m.rid, value }),
    (err) => self.postMessage({ rid: m.rid, error: String((err && err.message) || err) }),
  );
};
