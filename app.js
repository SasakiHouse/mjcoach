// 麻雀コーチの画面。サーバーから卓の状態（snapshot）がまるごと届くので、ここは描くことと演出だけ。
// 卓は斜めから見た立体（#plane の中）、自分の手・ボタン・演出は平らに重ねる（#hud）。
"use strict";

// ---------------------------------------------------------------- 小道具
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = text;
  return e;
}
const WIND_JA = { E: "東", S: "南", W: "西", N: "北" };
const JI_FILE = { E: "Ton", S: "Nan", W: "Shaa", N: "Pei", P: "Haku", F: "Hatsu", C: "Chun" };
const SUIT_FILE = { m: "Man", p: "Pin", s: "Sou" };
function tileFile(pai) {
  if (JI_FILE[pai]) return JI_FILE[pai];
  return SUIT_FILE[pai[1]] + pai[0] + (pai.length === 3 ? "-Dora" : "");
}
const tileKey = (pai) => (pai.length === 3 ? pai.slice(0, 2) : pai);   // 赤を区別しない種類
function tileEl(pai, cls) {
  const e = el("div", "tile" + (cls ? " " + cls : ""));
  const f = el("div", "face");
  e.append(f);
  if (!pai || pai === "back" || pai === "?") e.classList.add("back");
  else {
    f.style.setProperty("--face", `url("tiles/${tileFile(pai)}.svg")`);
    e.dataset.pai = pai; e.dataset.k = tileKey(pai);
  }
  return e;
}
function tileOrder(pai) {
  const base = tileKey(pai);
  if (JI_FILE[base]) return 300 + "ESWNPFC".indexOf(base) * 10;
  return "mps".indexOf(base[1]) * 100 + Number(base[0]) * 10 + (pai.length === 3 ? 0 : 1);
}
const fmt = (n) => (n > 0 ? "+" : "") + n;
function shantenText(s) {
  if (s === null || s === undefined) return "—";
  if (s < 0) return "和了形";
  return s === 0 ? "テンパイ" : `${s}シャンテン`;
}

// ---------------------------------------------------------------- 直す入口（間の長さ）
// 局の終わりに、卓を見せたまま結果の窓を開くまでの間（ミリ秒）。
//   hora     = 和了の時。「ロン／ツモ」の文字を和了った人の席の前に出し、この間は卓が見えたまま
//   ryukyoku = 流局の時。真ん中に「流局」などの文字
//   fast     = 相手の速さが 0 の時（確認用のスクリプトが使う。人が打つ設定には 0 は無い）
// 演出を切っている時も、文字を出さずに同じだけ待つ（誰が和了ったかを卓で見る間）。
const KYOKU_END_PAUSE_MS = { hora: 2500, ryukyoku: 1800, fast: 150 };

// ---------------------------------------------------------------- 状態
let ws = null;
let settings = null;
let playModes = [];        // AI の打ち方のモード（hello で届く。mjcoach/play_modes.py の ui_table）
let trendsMode = null;     // 傾向で見るモード（null = まだ選んでいない: 今の設定のモード。その牌譜が無ければすべて）
const live = { snapshot: null, prompt: null, phase: "idle", waiting: null, flagged: [], lastReview: null, gameEnd: null,
  discarding: null };   // 切った牌（届く前から河に置いて見せる）{ pai, tsumogiri, riichi }
let viewing = null;        // 見直し中の局面 { s: snapshot, label }
let riichiMode = false;
let animEv = null;         // 直前に届いた通知（1 回だけ動きを付けるため）
let showDiff = false;      // 中央の箱をクリックした時の点差表示
let startVisible = true;   // 始める前の表示を出すか（見直し中は隠す）
const viewer = { rec: null, steps: [], idx: 0, kyoku: 0, reviews: {} };
const auto = { win: false, nocall: false, tsumogiri: false };   // 便利ボタン
const prefs = { sfx: localStorage.getItem("mj.sfx") !== "0", fx: localStorage.getItem("mj.fx") !== "0",
  peek: localStorage.getItem("mj.peek") === "1" };   // peek: 相手の手牌を表にして見る（「手牌」ボタン）

// 画面からの命令（PC 版はサーバーへ WebSocket で、スマホ単体版はページの中のワーカーへ。下の「通信」）
function send(obj) {
  if (LOCAL) { localSend(obj); return; }
  if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj));
}

// ---------------------------------------------------------------- 効果音（その場で合成する。音の素材は使わない）
const audio = { ctx: null };
function ac() {
  if (!audio.ctx) { try { audio.ctx = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { return null; } }
  if (audio.ctx.state === "suspended") audio.ctx.resume();
  return audio.ctx;
}
function tone(freq, t0, dur, type = "sine", gain = 0.15, slideTo = null, attack = 0.008) {
  const c = audio.ctx, o = c.createOscillator(), g = c.createGain();
  o.type = type; o.frequency.setValueAtTime(freq, t0);
  if (slideTo) o.frequency.exponentialRampToValueAtTime(slideTo, t0 + dur);
  g.gain.setValueAtTime(0.0001, t0);
  g.gain.exponentialRampToValueAtTime(gain, t0 + attack);
  g.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
  o.connect(g).connect(c.destination); o.start(t0); o.stop(t0 + dur + 0.02);
}
function noise(t0, dur, gain = 0.3, freq = 2000) {
  const c = audio.ctx, n = Math.floor(c.sampleRate * dur), buf = c.createBuffer(1, n, c.sampleRate), d = buf.getChannelData(0);
  for (let i = 0; i < n; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / n);
  const src = c.createBufferSource(), f = c.createBiquadFilter(), g = c.createGain();
  src.buffer = buf; f.type = "bandpass"; f.frequency.value = freq; f.Q.value = 0.9; g.gain.value = gain;
  src.connect(f).connect(g).connect(c.destination); src.start(t0);
}
/*SFX_NOTES*/
// 鳴き・リーチ・和了・悪手の音: やわらかい正弦波の音を並べるだけ。1 つ = [高さ Hz, 始まり 秒, 長さ 秒, 大きさ, 立ち上がり 秒]。
// 12-13 までは、鳴き = 角ばった波（square）2 つ＋ノイズ、悪手 = 低いブザー（sawtooth）で、「変えてほしい」「不快すぎる」と言われた（利用者）。
// リーチ = のこぎり波（sawtooth）が上がる音＋高い鈴、和了 = 三角波 5 つ＋ノイズ は「でかすぎてビビる」と言われた（同じ日）。
//   測ると、聞こえる大きさが鳴きの音より リーチ +7dB・和了 +3dB（全体のエネルギーは +6dB・+8dB）だったので、鳴きの音と同じくらいにそろえた。
// 候補と聴き比べのページは _cache\sound\oto3_build.py（大きさは A 特性でそろえてある）。差し替えは oto3_apply.py riichi=番号 win=番号 call=番号 bad=番号
const SFX_NOTES = {
  call: [[587, 0, 0.2, 0.104, 0.004], [1174, 0, 0.06, 0.024, 0.003], [880, 0.08, 0.32, 0.096, 0.004], [1760, 0.08, 0.07, 0.02, 0.003]],   // 候補 1「ポロン」（鳴き（チー・ポン・カン））
  riichi: [[659, 0, 0.16, 0.078, 0.01], [988, 0.12, 0.55, 0.078, 0.012], [1976, 0.12, 0.1, 0.009, 0.008]],   // 候補 1「ポ・ポーン」（リーチ）
  win: [[523, 0, 0.22, 0.067, 0.01], [659, 0.1, 0.22, 0.067, 0.01], [784, 0.2, 0.24, 0.067, 0.01], [1047, 0.3, 0.6, 0.067, 0.012]],   // 候補 1「ポロロン」（和了（ロン・ツモ））
  bad: [[523, 0, 0.3, 0.084, 0.012], [392, 0.17, 0.5, 0.091, 0.012], [784, 0.17, 0.14, 0.014, 0.01]],   // 候補 1「ポーン（下がる）」（悪手）
};
function notes(list, t) { for (const [f, at, dur, g, a] of list) tone(f, t + at, dur, "sine", g, null, a); }
/*/SFX_NOTES*/
function sfx(name) {
  if (!prefs.sfx) return;
  const c = ac(); if (!c) return;
  const t = c.currentTime + 0.005;
  switch (name) {
    // 牌を置く音: 低くて短い「コトッ」。すぐ消える正弦波を重ねるだけで、ノイズは使わない。
    // 12-13 の夜までは 1.7kHz のあたりのノイズを 0.05 秒鳴らしていて、「黒板を引っかく音・発泡スチロールがこすれる音に近い」
    // と言われた（利用者。音の 5 割が 2kHz より上のザラザラした成分だった。測り方は _cache\sound\sfx_measure.py）。
    // 470Hz が本体（スマホのスピーカーでも出る高さ）、170Hz は卓に当たる低い響き、940Hz と 1650Hz は当たった瞬間だけ
    case "dahai":
      tone(470, t, 0.055, "sine", 0.17, 400, 0.003); tone(170, t, 0.07, "sine", 0.16, 120, 0.003);
      tone(940, t, 0.03, "sine", 0.07, null, 0.002); tone(1650, t, 0.012, "sine", 0.03, null, 0.0015); break;
    case "tsumo": tone(620, t, 0.03, "sine", 0.06, 520, 0.003); break;   // 牌を取る音（同じくノイズをやめた）
    case "call": notes(SFX_NOTES.call, t); break;
    case "riichi": notes(SFX_NOTES.riichi, t); break;
    case "win": notes(SFX_NOTES.win, t); break;
    case "draw": tone(330, t, 0.5, "sine", 0.1, 196); break;
    case "dora": tone(1568, t, 0.25, "sine", 0.09); tone(2093, t + 0.1, 0.35, "sine", 0.07); break;
    case "bad": notes(SFX_NOTES.bad, t); break;
    case "click": tone(880, t, 0.035, "square", 0.035); break;
    // 和了の演出の音。大きさは鳴きの音（call）と同じくらいにしてある（大きすぎる音は嫌われた。上の SFX_NOTES の所）
    case "thunder": noise(t, 0.6, 0.1, 160); tone(70, t, 0.4, "sine", 0.1, 45, 0.004); break;
    case "stamp": tone(110, t, 0.2, "sine", 0.12, 70, 0.003); tone(220, t, 0.06, "triangle", 0.03, null, 0.002); break;
    case "start": tone(392, t, 0.14, "triangle", 0.1); tone(587, t + 0.13, 0.25, "triangle", 0.1); break;
  }
}

// ---------------------------------------------------------------- 通信
// PC 版: サーバー（mjcoach\server.py）と WebSocket（/ws）と fetch（/api/...）。
// スマホ単体版（配る形の index.html が window.MJ_LOCAL = true にする）: 同じ JSON を、ページの中のワーカー
//   （mjworker.js。Python・ルール・Miai を全部その中で動かす）と postMessage でやり取りする。
//   違いはこの 3 つ（connect・send・apiGet）と、読み込みの表示（#conn と始める前の表示）だけ。
const LOCAL = window.MJ_LOCAL === true;

function connect() {
  if (LOCAL) { localConnect(); return; }
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => { $("#conn").textContent = "接続済み"; };
  ws.onclose = () => { $("#conn").textContent = "切断（つなぎ直しています…）"; setTimeout(connect, 1500); };
  ws.onmessage = (e) => onMessage(JSON.parse(e.data));
}

// /api/... の JSON（PC 版の fetch(path).json() と同じ。見つからない時も中身の JSON を返す）
async function apiGet(path) {
  if (LOCAL) return localApi(path);
  return (await fetch(path)).json();
}

// ---- スマホ単体版（ワーカー）
const local = { worker: null, ready: false, failed: null, seq: 0, calls: new Map(), loads: {}, setup: false };
const LOAD_NAMES = { python: "Python", stdlib: "Python", engine: "推論エンジン", model: "AI のモデル", rules: "ルール", app: "アプリ" };

function localConnect() {
  const u = new URL("mjworker.js", location.href);
  // 確かめる時だけ: ページの ?seed=N をワーカーに渡す（同じ種なら同じ牌山・同じ席。ふだんは付けない）
  const seed = new URLSearchParams(location.search).get("seed");
  if (seed && /^\d{1,15}$/.test(seed)) u.searchParams.set("seed", seed);
  try {
    local.worker = new Worker(u, { type: "module" });
  } catch (e) {
    localFatal(`読み込みを始められません: ${e}`, true);
    return;
  }
  local.worker.onmessage = (e) => onLocal(e.data);
  local.worker.onerror = (e) => { e.preventDefault(); localFatal(e.message || "読み込みが止まりました", true); };
  localStatus();
}

function onLocal(m) {
  switch (m.t) {
    case "msg": onMessage(JSON.parse(m.data)); break;
    case "api": {
      const done = local.calls.get(m.id);
      if (done) { local.calls.delete(m.id); done(JSON.parse(m.body)); }
      break;
    }
    case "export": case "import": {
      const done = local.calls.get(m.id);
      if (done) { local.calls.delete(m.id); done(m); }
      break;
    }
    case "progress":
      if (LOAD_NAMES[m.step]) local.loads[m.step] = m;   // ファイルごとのバイト数
      else if (m.step === "setup") local.setup = true;   // 落とし終わって準備の段階。表示の文だけ変わる
      localStatus(); break;
    case "ready": local.ready = true; localStatus(); break;
    case "fatal": localFatal(m.text, !local.ready); break;
  }
}

function localSend(obj) {
  if (local.worker && !local.failed) local.worker.postMessage({ t: "msg", data: JSON.stringify(obj) });
}

function localApi(path) {
  return new Promise((resolve, reject) => {
    if (!local.worker || local.failed) { reject(new Error(local.failed || "まだ読み込んでいません")); return; }
    const id = ++local.seq;
    local.calls.set(id, resolve);
    local.worker.postMessage({ t: "api", id, path });
  });
}

// 書き出し・読み込み（ワーカーが置き場所を直接読み書きする）
function localData(msg) {
  return new Promise((resolve, reject) => {
    if (!local.worker) { reject(new Error("まだ読み込んでいません")); return; }
    const id = ++local.seq;
    local.calls.set(id, (m) => (m.ok ? resolve(m.value) : reject(new Error(m.error))));
    local.worker.postMessage({ ...msg, id });
  });
}

function dataStatus(text, ok) {
  const b = $("#data-status");
  b.textContent = text;
  b.style.color = ok ? "var(--good)" : "var(--bad)";
}

async function exportBackup() {
  try {
    const text = await localData({ t: "export" });
    const d = new Date();
    const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
    const name = `mjcoach-backup-${stamp}.json`;
    const file = new File([text], name, { type: "application/json" });
    const n = JSON.parse(text).games.length;
    // iPhone・Android: 共有の画面（「ファイルに保存」など）。使えなければふつうのダウンロード
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      try {
        await navigator.share({ files: [file], title: "麻雀コーチのデータ" });
        dataStatus(`牌譜 ${n} 局分と設定を書き出しました。`, true);
        return;
      } catch (e) {
        if (e && e.name === "AbortError") { dataStatus("書き出しをやめました。", false); return; }
      }
    }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(file); a.download = name;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    dataStatus(`牌譜 ${n} 局分と設定を書き出しました（${name}）。`, true);
  } catch (e) {
    dataStatus(`書き出せませんでした: ${e.message || e}`, false);
  }
}

async function importBackup(file) {
  if (!file) return;
  try {
    const r = await localData({ t: "import", text: await file.text() });
    if (r.settings && settings) {
      // 今の設定にある項目だけ戻す（知らない項目は送らない）
      const patch = {};
      for (const k of Object.keys(settings)) if (k in r.settings) patch[k] = r.settings[k];
      if (Object.keys(patch).length) patchSettings(patch);
    }
    dataStatus(`読み込みました（牌譜 ${r.added} 局分を追加${r.skipped ? `、${r.skipped} 局分はもうあったので飛ばしました` : ""}）。`, true);
    if (typeof loadGames === "function") loadGames();
  } catch (e) {
    dataStatus(`読み込めませんでした: ${e.message || e}`, false);
  }
}

function localStatusText() {
  if (local.failed) return "読み込みに失敗しました";
  if (local.ready) return "準備完了";
  const mb = (n) => (n / 1048576).toFixed(1);
  const files = Object.values(local.loads);
  if (local.setup) return "読み込み中（準備しています…）";
  if (!files.length) return "読み込み中…";
  const going = files.filter((f) => !f.total || f.loaded < f.total);
  const names = [...new Set((going.length ? going : files).map((f) => LOAD_NAMES[f.step]))].join("・");
  const loaded = files.reduce((a, f) => a + f.loaded, 0);
  const total = files.reduce((a, f) => a + (f.total || f.loaded), 0);
  return `読み込み中（${names} ${mb(loaded)} MB / ${mb(total)} MB）`;
}

// 読み込みの表示: 右の欄の #conn と、始める前の表示。準備が済むまで「対局を始める」「新しい対局」は押せない
function localStatus() {
  if (!LOCAL) return;
  const text = localStatusText();
  $("#conn").textContent = text;
  if (local.failed) return;
  $("#btn-start").disabled = !local.ready;
  $("#btn-new").disabled = !local.ready;
  if (startVisible && !$("#btn-start").hidden) $("#start-note").textContent = local.ready ? START_NOTE : text;
}

// ワーカーからの例外。stopped = 続けられない（読み込みの前・ワーカーが止まった）
function localFatal(text, stopped) {
  console.error("mjworker:", text);
  if (!stopped) { $("#conn").textContent = "エラー"; alert(text); return; }
  local.failed = String(text);
  local.ready = false;
  for (const done of local.calls.values()) done({ error: "not ready" });
  local.calls.clear();
  startVisible = true; viewing = null; closeModal();
  $("#start-screen").hidden = false;
  $("#start-screen h1").textContent = "読み込みに失敗しました";
  $("#btn-start").hidden = true;
  const note = $("#start-note");
  note.style.whiteSpace = "pre-wrap";
  note.textContent = `${text}\n\nページを読み込み直してください。`;
  $("#conn").textContent = localStatusText();
}

function onMessage(m) {
  switch (m.t) {
    case "hello":
      send({ cmd: "peek", on: prefs.peek });   // 見ながら打った手に印を付けるため、今の状態を伝えておく
      if (Array.isArray(m.play_modes)) { playModes = m.play_modes; renderPlayModes(); }
      settings = m.settings; applySettingsToForm(); renderToggles(); restore(m.state); break;
    case "settings":
      settings = m.settings; applySettingsToForm(); renderToggles(); render(); renderHint(); break;
    case "starting":
      live.phase = "starting"; live.snapshot = null; live.prompt = null; live.flagged = []; live.lastReview = null; live.gameEnd = null;
      live.discarding = null;
      live.waiting = null; auto.win = auto.nocall = auto.tsumogiri = false; renderToggles();
      clearTimeout(kyokuEndTimer); clearWinFx();
      viewing = null; closeModal(); startVisible = true; $("#start-screen").hidden = false;
      $("#start-screen h1").textContent = "Miai を起動しています…";
      $("#btn-start").hidden = true; $("#start-note").textContent = "数秒かかります";
      render(); renderCoach(); break;
    case "snapshot": {
      // 切った牌は、タップした時にもう河に置いてある（optimisticDiscard）。その打牌（とリーチの宣言）が
      // 届いたら、置いた時に出した動きと音は繰り返さない。ほかの通知が来たら、置いた牌はやめて届いた形に戻す
      let ev = m.ev;
      const d = live.discarding;
      if (d) {
        const mine = ev && ev.actor === m.s.human;
        if (mine && ev.type === "reach" && d.riichi) ev = null;
        else { live.discarding = null; if (mine && ev.type === "dahai" && ev.pai === d.pai) ev = null; }
      }
      live.phase = "playing"; live.snapshot = m.s; live.prompt = null; riichiMode = false;
      startVisible = false;
      // 便利ボタン（自動和了・鳴きなし・ツモ切り）は、局が始まるたびに 3 つとも解除する
      if (m.ev && m.ev.type === "start_kyoku" && (auto.win || auto.nocall || auto.tsumogiri)) {
        auto.win = auto.nocall = auto.tsumogiri = false; renderToggles();
      }
      animEv = ev; fxFor(ev, m.s);
      render(); break;
    }
    case "prompt":
      live.prompt = m; live.discarding = null; riichiMode = false; render(); renderHint(); tryAuto(m); break;
    case "hint":
      // 自分の番の問いは先に届き、Miai のおすすめは計算が済んでから届く（スマホ版）
      if (live.prompt && live.prompt.id === m.id) {
        live.prompt = { ...live.prompt, hint: m.hint, hint_pending: false };
        // 手牌は描き直さない（ツモの動きがもう一度出ないように）。今の手牌に印だけ足す
        const hand = $("#myseat .handrow .hand");
        if (m.hint && assistOn() && hand && !viewing && !hand.querySelector(".assist")) {
          const lg = live.prompt.legal;
          markAssist(hand, m.hint, new Set(riichiMode ? lg.riichi_discards : lg.discards));
        }
        renderHint();
      }
      break;
    case "review":
      live.lastReview = m.review;
      if (m.review.bad) {
        live.flagged.push(m.review);
        if (settings.pause_on_bad) live.waiting = "review";
        sfx("bad");
        if (prefs.fx) restartAnim($("#badfx"), "go");
      }
      showTab("coach", true); renderCoach(); break;
    case "review_llm":
      applyLlm(m.i, m.text); break;
    case "llm_status":
      $("#llm-status").textContent = m.text;
      $("#llm-status").style.color = m.ok ? "var(--good)" : "var(--bad)"; break;
    case "kyoku_end":
      live.discarding = null; onKyokuEnd(m, false); break;
    case "game_end":
      live.phase = "game_end"; live.prompt = null; live.waiting = null; live.gameEnd = m;
      showGameEnd(m); render(); loadGames(); break;
    case "stopped":
      live.phase = "idle"; live.snapshot = null; live.prompt = null; live.waiting = null; live.discarding = null; closeModal();
      clearTimeout(kyokuEndTimer); clearWinFx();
      showStart(); render(); break;
    case "error":
      alert(m.text); break;
    case "notice":
      flashBanner(m.text); break;
  }
}

function restore(state) {
  live.phase = state.phase || "idle";
  if (state.snapshot) live.snapshot = state.snapshot.s;
  if (state.prompt) live.prompt = state.prompt;
  if (state.phase === "kyoku_end" && state.kyoku_end) onKyokuEnd(state.kyoku_end, true);
  if (state.phase === "game_end" && state.game_end) { live.gameEnd = state.game_end; showGameEnd(state.game_end); }
  if (state.waiting === "review" && state.review) { live.lastReview = state.review; live.waiting = "review"; }
  if (live.phase === "idle" || live.phase === "error") showStart(); else startVisible = false;
  render(); renderCoach(); renderHint();
}

const START_NOTE = "ルール: 天鳳の段位戦ルール（四麻・東南戦・喰いタンあり・赤あり）";
function showStart() {
  startVisible = true;
  $("#start-screen").hidden = false;
  $("#start-screen h1").textContent = "麻雀コーチ";
  $("#btn-start").hidden = false;
  $("#start-note").textContent = START_NOTE;
  if (LOCAL) localStatus();   // スマホ単体版: 準備が済むまで押せない・読み込みの表示
}

function applyLlm(i, text) {
  const all = [live.lastReview, ...live.flagged, ...((live.gameEnd && live.gameEnd.reviews) || [])];
  all.forEach((r) => { if (r && r.i === i) { r.llm = text; r.llm_pending = false; } });
  renderCoach();
}

function doContinue() {
  if (!live.waiting) return;
  const w = live.waiting;
  live.waiting = null;
  if (w === "kyoku") closeModal();
  sfx("click");
  send({ cmd: "continue" });
  renderCoach();
}

// ---------------------------------------------------------------- 演出
function restartAnim(node, cls) {
  node.classList.remove(cls);
  void node.offsetWidth;   // 同じ動きをもう一度始めるため、いったん描き直させる
  node.classList.add(cls);
}
// 捨て牌が落ちる動き（style.css の .tile.drop）。CSS の animation ではなく、ここで --q（1 → 0）を毎コマ入れる。
// animation だと牌が別の層で描かれて、河が揺れて見える（利用者の指摘 12-13。理由は style.css の .tile.drop の所）。
// 長さと動き方を変えるならここ: DROP_MS と、q の式（今は「速く近づいて、跳ねずに止まる」）
const DROP_MS = 220;
function dropIn(t) {
  t.classList.add("drop"); t.style.setProperty("--q", "1");
  const t0 = performance.now();
  const step = (now) => {
    if (!t.isConnected) return;   // 次の描き直しで作り直された（もう卓に無い）
    const p = Math.min(1, Math.max(0, (now - t0) / DROP_MS));
    if (p >= 1) { t.classList.remove("drop"); t.style.removeProperty("--q"); return; }
    t.style.setProperty("--q", ((1 - p) ** 3).toFixed(4));
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}
function callFx(pos, text, cls) {
  if (!prefs.fx) return;
  const b = $(`.callfx[data-pos="${pos}"]`);
  b.textContent = text;
  b.className = "callfx " + cls;
  restartAnim(b, "go");
}
// 真ん中の演出（流局の文字と光。和了の時は cls = "flash" で、画面が一瞬光るだけ）
function winFx(text, cls, ms) {
  const box = $("#winfx");
  box.className = cls;
  box.style.setProperty("--dur", ms + "ms");
  $("#winfx-text").textContent = text;
  box.hidden = true; void box.offsetWidth; box.hidden = false;
  clearTimeout(box._t);
  box._t = setTimeout(() => { box.hidden = true; }, ms);
}
// 和了の文字を、和了った人の席の前に出す（pos: 0 = 自分, 1 = 下家, 2 = 対面, 3 = 上家）。ms のあいだ出して消える
function winSeatFx(pos, ron, ms) {
  // 同じ席に鳴きの文字（嶺上ツモの直前の「カン」など）が残っていたら消す。同じ場所に出るので重なる
  $(`.callfx[data-pos="${pos}"]`).classList.remove("go");
  const b = $(`.winseat[data-pos="${pos}"]`);
  b.className = "winseat " + (ron ? "ron" : "tsumo");
  b.style.setProperty("--dur", ms + "ms");
  $(".txt", b).textContent = ron ? "ロン" : "ツモ";
  restartAnim(b, "go");
}
function clearWinFx() {
  $$(".winseat").forEach((b) => b.classList.remove("go"));
  const box = $("#winfx"); clearTimeout(box._t); box.hidden = true;
  agariStop();
}

// ---------------------------------------------------------------- 和了の演出
// 手の高さ（0 = 満貫未満, 1 = 満貫, 2 = 跳満, 3 = 倍満・三倍満, 4 = 役満・数え役満）で、出す案を選ぶ。
// 境目を変える時は AGARI_PLAN だけ直す（12-27 に利用者と決めた: 満貫未満 = A、満貫 = B、跳満から = C）。
// AGARI_MS は、演出のあと結果の窓を出すまでの長さ。安い手は回数が多いので短い（それまでは 2500）。タップで飛ばせる
const AGARI_PLAN = (tier) => (tier < 1 ? "A" : tier < 2 ? "B" : "C");
const AGARI_MS = { A: 1500, B: 2100, C: 2700, yakuman: 3400 };
function agariTier(r) {
  const lv = (r.detail && r.detail.level) || "";
  if ((r.detail && r.detail.yakuman) || lv.includes("役満")) return 4;
  return { 三倍満: 3, 倍満: 3, 跳満: 2, 満貫: 1 }[lv] || 0;
}
const agari = { timers: [], parts: [], raf: 0, skip: null };
function agariAt(ms, f) { agari.timers.push(setTimeout(f, ms)); }
function agariStop() {
  agari.timers.forEach(clearTimeout); agari.timers = []; agari.parts = []; agari.skip = null;
  const box = $("#agari"); if (!box) return;
  box.hidden = true;
  $$("#agari > *").forEach((n) => { n.style.cssText = ""; n.classList.remove("in", "out", "go", "tsumo"); });
  $("#stage").classList.remove("ag-shake");
}
function agariShake() { const s = $("#stage"); s.classList.remove("ag-shake"); void s.offsetWidth; s.classList.add("ag-shake"); }
// 画面（getBoundingClientRect の座標）→ ページの中の座標。スマホを縦に持つと body ごと 90 度回して出す
// （phone.css の html.phone-portrait）ので、画面の座標は回った後の向きになっている。回す前の向きに戻してから
// #agari の中の % にする（12-27 版は戻していなかったので、縦に持つと雷とスポットが当たり牌からずれた）
function screenToPage(x, y) {
  const t = getComputedStyle(document.body).transform;
  const v = /^matrix\(([^)]+)\)$/.exec(t || "");
  if (!v) return [x, y];   // 回していない（横に持った時・PC）
  const [a, b, c, d, e, f] = v[1].split(",").map(Number), det = a * d - b * c;
  if (!det) return [x, y];
  return [(d * (x - e) - c * (y - f)) / det, (-b * (x - e) + a * (y - f)) / det];
}
function pageRect(el) {
  const r = el.getBoundingClientRect();
  const ps = [[r.left, r.top], [r.right, r.top], [r.left, r.bottom], [r.right, r.bottom]].map(([x, y]) => screenToPage(x, y));
  const xs = ps.map((p) => p[0]), ys = ps.map((p) => p[1]);
  return { left: Math.min(...xs), top: Math.min(...ys), width: Math.max(...xs) - Math.min(...xs), height: Math.max(...ys) - Math.min(...ys) };
}
// 当たり牌の場所（#agari の中の %）。ロン = 放銃した人の河の最後の牌（槍槓などで河に無い時は、放銃した人の前）。
// ツモ = 自分ならツモ牌、相手ならその人のツモ牌の場所
function agariTarget(r, human) {
  const ron = r.actor !== r.target;
  const key = (p) => (p ? tileKey(p) : "");
  if (ron) {
    const t = $(`.pseat[data-pos="${relPos(r.target, human)}"] .river .tile:last-child`);
    if (t && key(t.dataset.pai) === key(r.win_tile)) return t;
    return $(`.winseat[data-pos="${relPos(r.target, human)}"]`);
  }
  const t = r.actor === human ? $("#myseat .hand .tile.tsumo") : $(`.pseat[data-pos="${relPos(r.actor, human)}"] .oppline .tile.tsumo`);
  return t || $(`.winseat[data-pos="${relPos(r.actor, human)}"]`);
}
function agariSpot(r, human) {
  const box = pageRect($("#agari")), b = pageRect(agariTarget(r, human));
  return [((b.left + b.width / 2 - box.left) / box.width) * 100, ((b.top + b.height / 2 - box.top) / box.height) * 100];
}
function agariBolt(x, y) {
  let px = x + (Math.random() - 0.5) * 20; const pts = [`${px.toFixed(1)},0`];
  for (let yy = 6; yy < y - 2; yy += Math.max(4, y / 7)) { px += (Math.random() - 0.5) * 12; pts.push(`${px.toFixed(1)},${yy.toFixed(1)}`); }
  pts.push(`${x.toFixed(1)},${y.toFixed(1)}`);
  $("#agari .ag-bolt polyline").setAttribute("points", pts.join(" "));
}
function agariBurst(n, gold) {
  const cv = $("#agari .ag-fx"), r = cv.getBoundingClientRect(), k = window.devicePixelRatio || 1;
  cv.width = r.width * k; cv.height = r.height * k;
  const cols = gold ? ["#ffe27a", "#f5c542", "#fff6d0", "#d99a1a"] : ["#e23b2e", "#f5c542", "#3ab4ff", "#42d17a", "#ffffff", "#c45aff"];
  for (let i = 0; i < n; i++) agari.parts.push({ x: r.width / 2, y: r.height * 0.45, vx: (Math.random() - 0.5) * 11, vy: -Math.random() * 11 - 3,
    s: 4 + Math.random() * 6, a: Math.random() * 6, va: (Math.random() - 0.5) * 0.4, c: cols[i % cols.length], life: 110 + Math.random() * 80 });
  if (!agari.raf) agari.raf = requestAnimationFrame(agariTick);
}
function agariTick() {
  agari.raf = 0;
  const cv = $("#agari .ag-fx"), cx = cv.getContext("2d"); if (!cx) return;
  const k = window.devicePixelRatio || 1; cx.setTransform(k, 0, 0, k, 0, 0); cx.clearRect(0, 0, cv.width, cv.height);
  agari.parts = agari.parts.filter((p) => p.life-- > 0);
  for (const p of agari.parts) {
    p.vy += 0.22; p.vx *= 0.99; p.x += p.vx; p.y += p.vy; p.a += p.va;
    cx.save(); cx.translate(p.x, p.y); cx.rotate(p.a); cx.fillStyle = p.c; cx.globalAlpha = Math.min(1, p.life / 40);
    cx.fillRect(-p.s / 2, -p.s / 4, p.s, p.s / 2); cx.restore();
  }
  if (agari.parts.length) agari.raf = requestAnimationFrame(agariTick);
}
// 和了の演出を始め、結果の窓を出すまでの長さ（ミリ秒）を返す。onSkip: タップされた時（結果の窓をすぐ出す）
function playAgari(m, horas, onSkip) {
  const tier = Math.max(...horas.map(agariTier)), plan = AGARI_PLAN(tier);
  const r = horas[0], ron = r.actor !== r.target, word = ron ? "ロン" : "ツモ";
  const box = $("#agari"), q = (s) => $(`#agari ${s}`);
  agariStop();
  box.hidden = false;
  agari.skip = onSkip;
  if (plan === "A") {
    const [x, y] = agariSpot(r, m.human);
    q(".ag-spot").style.setProperty("--sx", x + "%"); q(".ag-spot").style.setProperty("--sy", y + "%"); q(".ag-spot").style.opacity = 1;
    agariAt(250, () => horas.forEach((h) => winSeatFx(relPos(h.actor, m.human), h.actor !== h.target, AGARI_MS.A - 250)));
    if (!ron) return AGARI_MS.A;   // ツモは引いた牌に光を当てるだけ（雷は出さない。利用者の指定、12-28）
    agariAt(250, () => { agariBolt(x, y); q(".ag-bolt").style.opacity = 1; q(".ag-flash").style.opacity = 0.75; agariShake(); sfx("thunder"); });
    agariAt(320, () => { q(".ag-bolt").style.opacity = 0; q(".ag-flash").style.transition = "opacity .45s"; q(".ag-flash").style.opacity = 0; });
    agariAt(380, () => { agariBolt(x, y); q(".ag-bolt").style.opacity = 1; });
    agariAt(440, () => { q(".ag-bolt").style.opacity = 0; });
    return AGARI_MS.A;
  }
  // B と C: 帯のカットイン
  const band = q(".ag-band");
  $("b", band).textContent = word;
  $("i", band).textContent = seatLabel(r.actor, m.human, m.names);
  band.classList.toggle("tsumo", !ron);
  q(".ag-dim").style.opacity = 0.45;
  const t0 = plan === "C" && tier >= 4 ? 450 : 120;
  if (plan === "C" && tier >= 4) q(".ag-gold").style.opacity = 1;
  agariAt(t0, () => band.classList.add("in"));
  agariAt(t0 + 1250, () => band.classList.add("out"));
  if (plan === "C") {
    agariAt(t0 + 350, () => {
      q(".ag-flash").style.opacity = 0.8;
      agariAt(60, () => { q(".ag-flash").style.transition = "opacity .6s"; q(".ag-flash").style.opacity = 0; });   // 入れ子の時は 60 ミリ秒後（t0 を足さない）
      if (tier >= 2) agariBurst(tier >= 4 ? 260 : 120, false);
      if (tier >= 3) q(".ag-rays").style.opacity = 1;
      if (tier >= 4) { q(".ag-rainbow").classList.add("go"); agariShake(); sfx("thunder"); agariBurst(140, true); }
    });
  }
  agariAt(t0 + 1600, () => sfx("stamp"));
  return plan === "B" ? AGARI_MS.B : tier >= 4 ? AGARI_MS.yakuman : AGARI_MS.C;
}
function fxFor(ev, s) {
  if (viewing || !ev) return;
  const pos = ev.actor === undefined ? 0 : posOf(s, ev.actor);
  switch (ev.type) {
    case "start_kyoku": sfx("start"); break;
    case "tsumo": if (ev.actor === s.human) sfx("tsumo"); break;
    case "dahai": sfx("dahai"); break;
    case "chi": callFx(pos, "チー", "chi"); sfx("call"); break;
    case "pon": callFx(pos, "ポン", "pon"); sfx("call"); break;
    case "daiminkan": case "ankan": case "kakan": callFx(pos, "カン", "kan"); sfx("call"); break;
    case "reach": callFx(pos, "リーチ", "reach"); sfx("riichi"); break;
    case "dora": sfx("dora"); break;
  }
}
function flashBanner(text) {
  const b = $("#banner"); b.hidden = false; b.textContent = text;
  setTimeout(() => { if (!viewing) b.hidden = true; }, 1500);
}

// ---------------------------------------------------------------- 卓を描く
function cur() {
  if (viewing) return viewing.s;
  let s = live.snapshot;
  if (s && prefs.peek) s = withPeek(s);
  return live.discarding && s ? withDiscard(s, live.discarding) : s;
}

/** 「手牌」ボタンが入っている時: 相手の手牌（snapshot の peek）を表にして描く */
function withPeek(s) {
  if (!s.players.some((p) => p.peek && !p.tiles)) return s;
  return { ...s, players: s.players.map((p) => (p.peek && !p.tiles ? { ...p, tiles: p.peek.tiles, tsumo: p.peek.tsumo } : p)) };
}

/** 卓の状態 s に、自分が牌 d.pai を切った後の形を重ねる（届くまでの間だけ。届いたら届いた形で描き直す） */
function withDiscard(s, d) {
  const me = s.human === null || s.human === undefined ? 0 : s.human;
  const players = s.players.map((p) => {
    if (p.seat !== me || !p.tiles) return p;
    let tiles = [...p.tiles];
    let tsumo = p.tsumo || null;
    if (tsumo === d.pai && (d.tsumogiri || !tiles.includes(d.pai))) tsumo = null;
    else {
      const i = tiles.indexOf(d.pai);
      if (i < 0) return p;   // 手に無い牌（起きないはず）: 重ねない
      tiles.splice(i, 1);
    }
    if (tsumo) { tiles.push(tsumo); tsumo = null; }
    tiles.sort((a, b) => tileOrder(a) - tileOrder(b));
    return { ...p, tiles, tsumo, has_tsumo: false, count: Math.max(0, p.count - 1),
      riichi_declared: p.riichi_declared || !!d.riichi,
      kawa: [...p.kawa, { pai: d.pai, tsumogiri: !!d.tsumogiri, riichi: !!d.riichi, called: false }] };
  });
  return { ...s, players, turn: (me + 1) % 4, waits: null, last: { type: "dahai", actor: me, pai: d.pai } };
}

/** 切る牌を選んだ時: 返事を待たずに、その牌をすぐ河に置いて見せる（待つのは河に置いた後） */
function optimisticDiscard(action) {
  const s = live.snapshot;
  if (viewing || !s || (action.kind !== "dahai" && action.kind !== "reach") || !action.pai) return;
  const me = s.human === null || s.human === undefined ? 0 : s.human;
  const p = s.players.find((x) => x.seat === me);
  if (!p || !p.tiles || !(p.tiles.includes(action.pai) || p.tsumo === action.pai)) return;
  live.discarding = { pai: action.pai, tsumogiri: !!action.tsumogiri, riichi: action.kind === "reach" };
  const shown = withDiscard(s, live.discarding);
  if (action.kind === "reach") fxFor({ type: "reach", actor: me }, shown);
  fxFor({ type: "dahai", actor: me, pai: action.pai }, shown);
  animEv = { type: "dahai", actor: me, pai: action.pai, tsumogiri: !!action.tsumogiri };
}
// 自分から見た席: 0 = 自分（下）, 1 = 下家（右）, 2 = 対面（上）, 3 = 上家（左）
function relPos(seat, human) { const h = human === null || human === undefined ? 0 : human; return (seat - h + 4) % 4; }
function posOf(s, seat) { return relPos(seat, s.human); }
const REL_JA = ["あなた", "下家", "対面", "上家"];
// 結果の表示に使う名前: 「あなた」／「対面（Miai B）」。自分の席が無い牌譜は名前だけ
function seatLabel(seat, human, names) {
  if (human === null || human === undefined) return names[seat];
  const rel = relPos(seat, human);
  return rel === 0 ? "あなた" : `${REL_JA[rel]}（${names[seat]}）`;
}
function isDora(pai, s) { return pai.length === 3 || (s.doras || []).includes(tileKey(pai)); }

function render() {
  const s = cur();
  $("#banner").hidden = !viewing;
  if (viewing) $("#banner").textContent = `${viewing.label}（クリックで対局に戻る）`;
  $("#modal").hidden = !modalOpen || !!viewing;   // 見直し中は、局の結果の表示を隠す
  $("#start-screen").hidden = !startVisible || !!viewing;
  const ev = viewing ? null : animEv;
  animEv = null;
  if (!s) { clearTable(); renderActions(); renderWaits(null); return; }

  // 左上: 局とドラ表示牌
  $("#info-round").textContent = s.name;
  $("#info-sub").textContent = `供託 ${s.kyotaku} 本`;
  const dr = $("#dora-row"); dr.replaceChildren();
  for (let i = 0; i < 5; i++) {
    const t = tileEl(i < s.dora_markers.length ? s.dora_markers[i] : "back");
    if (ev && ev.type === "dora" && i === s.dora_markers.length - 1) t.classList.add("flip");
    dr.append(t);
  }

  // 中央の箱
  $("#round-name").textContent = s.name.split(" ")[0];
  const wl = $("#wall-left"); wl.replaceChildren(String(s.tiles_left), el("small", "", "枚"));
  const me = s.human === null || s.human === undefined ? 0 : s.human;
  const myScore = s.players[me].score;
  for (const p of s.players) {
    const pos = posOf(s, p.seat);
    const lab = $(`.cscore[data-pos="${pos}"]`);
    lab.replaceChildren();
    lab.classList.toggle("me", p.seat === me);
    lab.append(el("span", "wind" + (p.seat === s.oya ? " oya" : ""), WIND_JA[p.wind]));
    if (showDiff && p.seat !== me) {
      const d = p.score - myScore;
      lab.append(el("span", "pts " + (d > 0 ? "plus" : d < 0 ? "minus" : ""), fmt(d)));
    } else lab.append(el("span", "pts", String(p.score)));
    $(`.turn[data-pos="${pos}"]`).classList.toggle("on", s.turn === p.seat);
    const stick = $(`.stick[data-pos="${pos}"]`);
    stick.classList.toggle("on", !!p.riichi);
    stick.classList.remove("pop");
    if (ev && ev.type === "reach_accepted" && ev.actor === p.seat) restartAnim(stick, "pop");
    if (pos !== 0) {
      const np = $(`.nameplate[data-pos="${pos}"]`);
      np.textContent = p.name + (p.riichi ? "（リーチ）" : "");
      np.classList.toggle("riichi", !!p.riichi);
    }
    renderPlaneSeat(s, p, pos, ev);
    if (pos === 0) renderMySeat(s, p, ev);
  }
  renderActions();
  renderWaits(null);
}

// 対局が無い時: 卓の上と手牌を空にする（前の対局の牌が残って見えないように）
function clearTable() {
  $$("#plane .river, #plane .oppline, #myseat .handrow, #dora-row, .cscore").forEach((n) => n.replaceChildren());
  $$(".stick").forEach((n) => n.classList.remove("on", "pop"));
  $$(".turn").forEach((n) => n.classList.remove("on"));
  $$(".nameplate").forEach((n) => { n.textContent = ""; n.classList.remove("riichi"); });
  $("#info-round").textContent = "—"; $("#info-sub").textContent = "";
  $("#round-name").textContent = "—"; $("#wall-left").replaceChildren();
}

function isCall(ev) { return ev && ["chi", "pon", "daiminkan", "ankan", "kakan"].includes(ev.type); }

// 卓の上: 河と、相手の手・副露
function renderPlaneSeat(s, p, pos, ev) {
  const seat = $(`.pseat[data-pos="${pos}"]`);
  const river = $(".river", seat); river.replaceChildren();
  p.kawa.forEach((k, i) => {
    const t = tileEl(k.pai, k.riichi ? "side" : "");
    const isLast = i === p.kawa.length - 1;
    if (k.called) t.classList.add("called");
    if (k.tsumogiri) t.classList.add("tsumogiri");
    if (isLast && s.last && s.last.type === "dahai" && s.last.actor === p.seat) t.classList.add("last");
    if (isLast && ev && ev.type === "dahai" && ev.actor === p.seat) dropIn(t);
    river.append(t);
  });
  const line = $(".oppline", seat); line.replaceChildren();
  if (pos === 0) return;   // 自分の手と副露は、平らな方（#myseat）に描く
  // ツモ牌の場所は、ツモしていない時も見えない牌（slot）で空けておく（ツモ・打牌で列が動かないように）
  if (p.tiles) {
    // 見えている手（見直しで「全員の手を見る」の時）は、表にして卓に寝かせる
    const flat = el("div", "flat");
    p.tiles.forEach((pai) => flat.append(tileEl(pai)));
    flat.append(p.tsumo ? tileEl(p.tsumo, "tsumo") : tileEl("back", "tsumo slot"));
    line.append(flat);
  } else {
    // 3 枚組＋2 枚の時（ツモの後・鳴いた後で、これから切る）は最後の 1 枚をツモ牌の場所に置く
    const st = el("div", "standing");
    const holding = p.has_tsumo || p.count % 3 === 2;
    const n = p.count - (holding ? 1 : 0);
    for (let i = 0; i < n; i++) st.append(tileEl("back"));
    st.append(tileEl("back", "tsumo" + (holding ? "" : " slot")));
    st.append(svgEl("svg", { "aria-hidden": "true" }));
    line.append(st);
  }
  if (p.melds.length) line.append(meldsEl(p, ev));
  const st = $(".standing", line);
  if (st) drawStanding(st);   // 副露を置いた後で描く（手の場所が決まってから）
}

// ---------------------------------------------------------------- 相手の手（卓に立っている牌）の絵
// 立体の変形で 1 枚ずつ立てるのをやめて、卓に平らな多角形で描く（理由は style.css の .standing の所）。
// やり方: 箱の角が「視点から見て、卓のどこに重なって見えるか」を計算して、その場所に描く。
//         卓ごと傾けて遠近が付くので、本当に立てた箱と同じ場所に同じ形で見える。
//         高さ z の点は、視点の真下の点 F から見て H / (H - z) 倍だけ遠くに見える（H = 視点の高さ）。
const SVG_NS = "http://www.w3.org/2000/svg";
function svgEl(tag, attrs) {
  const e = document.createElementNS(SVG_NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  return e;
}
const cssMatrix = (t) => new DOMMatrixReadOnly(!t || t === "none" ? "" : t);
// 視点の真下の点（卓 #plane の左上からの px）と、卓からの高さ。#scene の perspective と #plane の傾きから求める
function eyeOnPlane() {
  const cs = getComputedStyle($("#scene")), cp = getComputedStyle($("#plane"));
  let d = parseFloat(cs.perspective);
  if (!(d > 0)) d = 1e7;   // 遠近なし
  const [ox, oy] = cs.perspectiveOrigin.split(" ").map(parseFloat);
  const m = cssMatrix(cp.transform);
  const cos = m.m22, sin = m.m23;   // rotateX(傾き)
  const w = parseFloat(cp.width), h = parseFloat(cp.height);
  const cx = parseFloat(cp.left) + parseFloat(cp.marginLeft) + w / 2;   // 卓の中心（傾ける時の軸）
  const cy = parseFloat(cp.top) + parseFloat(cp.marginTop) + h / 2;
  const ry = oy - cy;
  return { x: w / 2 + (ox - cx), y: h / 2 + ry * cos + d * sin, h: d * cos - ry * sin };
}
function ensureHandDefs() {
  if ($("#hb-defs")) return;
  const svg = svgEl("svg", { id: "hb-defs", width: 0, height: 0, "aria-hidden": "true" });
  svg.style.position = "absolute";
  const defs = svgEl("defs", {});
  // 裏の面: 上が明るく、卓に近い方が暗い（この絵の中では、上の端の方が y が大きい）
  const g = svgEl("linearGradient", { id: "hb-back", x1: 0, y1: 1, x2: 0, y2: 0 });
  [["0", "#ffcf6e"], ["0.45", "#f3a62f"], ["1", "#d98314"]].forEach(([o, c]) => g.append(svgEl("stop", { offset: o, "stop-color": c })));
  defs.append(g); svg.append(defs);
  document.body.append(svg);
}
function drawStanding(st) {
  const svg = $("svg", st), seat = st.closest(".pseat");
  if (!svg || !seat) return;
  svg.replaceChildren();
  const tiles = $$(".tile", st);
  if (!tiles.length) return;
  const ct = getComputedStyle(tiles[0]);
  const tw = parseFloat(ct.width), th = parseFloat(ct.height);
  if (!(tw > 0) || !(th > 0)) return;   // まだ並んでいない（隠れている）時は描かない。大きさが決まったら描き直す
  ensureHandDefs();
  const cst = getComputedStyle(st);
  const gap = parseFloat(cst.columnGap) || 0;
  const bd = (parseFloat(cst.getPropertyValue("--bd")) || 0.64) * tw;   // 牌の厚み
  // 視点を、この手（.standing）の中の座標に直す: 卓 → 席（回して置いてある）→ 手
  const eye = eyeOnPlane();
  const cseat = getComputedStyle(seat);
  const M = cssMatrix(cseat.transform);
  const q = M.inverse().transformPoint(new DOMPoint(eye.x - parseFloat(cseat.left), eye.y - parseFloat(cseat.top)));
  let sx = 0, sy = 0;
  for (let n = st; n && n !== seat; n = n.offsetParent) { sx += n.offsetLeft; sy += n.offsetTop; }
  const F = { x: q.x - sx, y: q.y - sy }, H = eye.h / (Math.hypot(M.a, M.b) || 1);
  const pr = (x, y, z) => { const k = H / (H - z); return [F.x + (x - F.x) * k, F.y + (y - F.y) * k]; };
  // 箱: 足元は 横 x0〜x1・奥行き yb（裏。卓の中央の側）〜yg（表。持ち主の側）、高さ th。ys は象牙と橙の境目
  const yg = th, yb = yg - bd, ys = yg - bd * 0.54;
  const boxes = [];
  let x = 0;
  for (const t of tiles) {
    if (t.classList.contains("tsumo")) x += parseFloat(getComputedStyle(t).marginLeft) || 0;
    if (!t.classList.contains("slot")) boxes.push({ x0: x, x1: x + tw });
    x += tw + gap;
  }
  // 視点から遠い箱から描く（近い箱が上に重なる）
  const far = (b) => Math.abs((b.x0 + b.x1) / 2 - F.x);
  boxes.sort((a, b) => far(b) - far(a));
  for (const b of boxes) {
    const g = svgEl("g", { class: "hb" });
    const quad = (cls, pts) => g.append(svgEl("polygon", { class: cls, points: pts.map((p) => p[0].toFixed(2) + "," + p[1].toFixed(2)).join(" ") }));
    const { x0, x1 } = b;
    if (F.y < yb) quad("b", [pr(x0, yb, 0), pr(x1, yb, 0), pr(x1, yb, th), pr(x0, yb, th)]);
    else if (F.y > yg) quad("f", [pr(x0, yg, 0), pr(x1, yg, 0), pr(x1, yg, th), pr(x0, yg, th)]);
    const xe = F.x < x0 ? x0 : F.x > x1 ? x1 : null;   // 視点の側の横の面
    if (xe !== null) {
      quad("e2", [pr(xe, yb, 0), pr(xe, ys, 0), pr(xe, ys, th), pr(xe, yb, th)]);
      quad("e1", [pr(xe, ys, 0), pr(xe, yg, 0), pr(xe, yg, th), pr(xe, ys, th)]);
    }
    quad("t2", [pr(x0, yb, th), pr(x1, yb, th), pr(x1, ys, th), pr(x0, ys, th)]);
    quad("t1", [pr(x0, ys, th), pr(x1, ys, th), pr(x1, yg, th), pr(x0, yg, th)]);
    svg.append(g);
  }
}
// 画面の大きさ・向き・並び（スマホの印）が変わったら、視点が変わるので描き直す
function redrawStanding() { $$("#plane .standing").forEach(drawStanding); }
window.addEventListener("resize", redrawStanding);
if (window.ResizeObserver) {
  const ro = new ResizeObserver(redrawStanding);
  ["#scene", "#plane"].forEach((s) => { const n = $(s); if (n) ro.observe(n); });
}
new MutationObserver(redrawStanding).observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });

function meldsEl(p, ev) {
  const melds = el("div", "melds");
  // 1 つ目の副露がいちばん右、新しい副露ほど左に置く（実物の卓と同じ並び。右端に詰めるのは CSS の margin-left: auto）
  [...p.melds].reverse().forEach((m, i) => {
    const me = meldEl(m, p.seat);
    if (i === 0 && isCall(ev) && ev.actor === p.seat) me.classList.add("new");
    melds.append(me);
  });
  return melds;
}

function meldEl(m, owner) {
  const box = el("div", "meld");
  if (m.type === "ankan") {
    const t = [...m.tiles].sort((a, b) => tileOrder(a) - tileOrder(b));
    box.append(tileEl("back"), tileEl(t[0]), tileEl(t[1]), tileEl("back"));
    return box;
  }
  const rel = (m.target - owner + 4) % 4;   // 3 = 上家, 2 = 対面, 1 = 下家
  const isKakan = m.type === "kakan";
  const called = m.pai;
  const added = isKakan ? m.tiles[m.tiles.length - 1] : null;
  const rest = isKakan ? m.tiles.slice(0, m.tiles.length - 1) : [...m.tiles];
  rest.splice(rest.lastIndexOf(called), 1);
  rest.sort((a, b) => tileOrder(a) - tileOrder(b));
  const at = rel === 3 ? 0 : rel === 2 ? 1 : rest.length;
  const seq = rest.map((p) => tileEl(p));
  // 加槓: 足した牌は、横にした鳴いた牌の上（卓の奥側）に重ねる。横に 2 枚並べない
  let side = tileEl(called, "side");
  if (added) {
    const stack = el("div", "kstack");
    stack.append(tileEl(added, "side"), side);
    side = stack;
  }
  seq.splice(at, 0, side);
  seq.forEach((t) => box.append(t));
  return box;
}

// 自分の手（平らな方）
function renderMySeat(s, p, ev) {
  const row = $("#myseat .handrow"); row.replaceChildren();
  const hand = el("div", "hand");
  if (ev && ev.type === "start_kyoku") hand.classList.add("deal");
  const prompt = viewing ? null : live.prompt;
  if (p.tiles) {
    const allowed = prompt ? new Set(riichiMode ? prompt.legal.riichi_discards : prompt.legal.discards) : null;
    let i = 0;
    const add = (pai, isTsumo) => {
      const t = tileEl(pai, isTsumo ? "tsumo" : "");
      t.style.setProperty("--i", i++);
      if (isDora(pai, s)) t.classList.add("dora");
      if (isTsumo && ev && ev.type === "tsumo" && ev.actor === p.seat) t.classList.add("draw");
      if (allowed) {
        if (allowed.has(pai)) { t.classList.add("can"); t.addEventListener("click", () => onTileClick(pai, isTsumo)); }
        else if (allowed.size) t.classList.add("cannot");
      }
      t.addEventListener("mouseenter", () => onTileHover(pai, true));
      t.addEventListener("mouseleave", () => onTileHover(pai, false));
      hand.append(t);
    };
    p.tiles.forEach((pai) => add(pai, false));
    if (p.tsumo) add(p.tsumo, true);
    if (assistOn() && prompt && prompt.hint) markAssist(hand, prompt.hint, allowed);
  } else {
    for (let i = 0; i < p.count; i++) hand.append(tileEl("back"));
  }
  row.append(hand);
  if (p.melds.length) row.append(meldsEl(p, ev));
}

// アシスト（左下のボタン = 設定の「ヒント」）: 切る牌のおすすめを手牌の上に出す。
// 第一候補は 🔻 と光、第二・第三候補は控えめな ▼。切れない牌（リーチの宣言牌に選べない牌など）は飛ばす
const assistOn = () => !!(settings && settings.hint);
function markAssist(hand, hint, allowed) {
  const ranked = (hint.discards || []).map((c) => c.tiles[0]).filter((pai) => !allowed || allowed.has(pai)).slice(0, 3);
  const tiles = [...hand.querySelectorAll(".tile[data-pai]")];
  const used = new Set();
  ranked.forEach((pai, r) => {
    // 同じ牌が何枚かある時は、ツモ牌を優先し、無ければ右端の 1 枚に付ける
    const same = tiles.filter((t) => t.dataset.pai === pai && !used.has(t));
    const t = same.find((x) => x.classList.contains("tsumo")) || same[same.length - 1];
    if (!t) return;
    used.add(t);
    if (r === 0) t.classList.add("hint");
    t.append(el("span", r === 0 ? "assist first" : "assist", r === 0 ? "🔻" : "▼"));
  });
}

// 手牌にマウスを乗せた時: 卓の同じ牌を光らせ、切るとテンパイなら待ちを出す
function onTileHover(pai, on) {
  const k = tileKey(pai);
  $$(`#plane .tile[data-k="${k}"], #dora-row .tile[data-k="${k}"]`).forEach((t) => t.classList.toggle("same", on));
  const p = viewing ? null : live.prompt;
  const info = on && p && p.legal.tenpai ? p.legal.tenpai[pai] : null;
  renderWaits(info ? { ...info, label: "切ると 待ち" } : null);
}

// 待ちの表示。hover があればそれ、無ければ今の手の待ち（打った後にテンパイしている時）
function renderWaits(hover) {
  const box = $("#waits-box");
  const s = cur();
  const w = hover || (s && s.waits ? { ...s.waits, label: "待ち" } : null);
  if (!w) { box.hidden = true; return; }
  box.hidden = false; box.replaceChildren();
  box.append(el("span", "", w.label));
  const ts = el("div", "tiles");
  w.tiles.forEach(([pai, left]) => {
    const c = el("div", "w"); c.append(tileEl(pai), el("span", "", `${left}枚`)); ts.append(c);
  });
  box.append(ts);
  box.append(el("span", "total", `計 ${w.total} 枚`));
  if (w.furiten) box.append(el("span", "furiten", "フリテン"));
}

// ---------------------------------------------------------------- 操作
function actionButton(label, cls, tiles, onClick) {
  const b = el("button", cls, label);
  (tiles || []).forEach((p) => b.append(tileEl(p)));
  b.addEventListener("click", onClick);
  return b;
}

function sendAction(action) {
  if (!live.prompt) return;
  send({ cmd: "act", id: live.prompt.id, action });
  optimisticDiscard(action);
  live.prompt = null; riichiMode = false;
  render(); renderHint();
}

function renderActions() {
  const box = $("#actions"); box.replaceChildren();
  if (viewing || !live.prompt) return;
  const lg = live.prompt.legal;
  const act = (action) => () => { sfx("click"); sendAction(action); };
  if (lg.hora) box.append(actionButton(lg.hora === "tsumo" ? "ツモ" : "ロン", "win", null, act({ kind: "hora" })));
  if (lg.reach) {
    box.append(actionButton(riichiMode ? "リーチをやめる" : "リーチ", "go", null, () => { sfx("click"); riichiMode = !riichiMode; render(); }));
  }
  lg.chi.forEach((c, i) => box.append(actionButton("チー", "chi", c.consumed, act({ kind: "chi", index: i }))));
  lg.pon.forEach((c, i) => box.append(actionButton("ポン", "", lg.pon.length > 1 ? c.consumed : null, act({ kind: "pon", index: i }))));
  lg.kan.forEach((c, i) => box.append(actionButton("カン", "kan", [c.type === "ankan" ? c.consumed[0] : c.pai], act({ kind: "kan", index: i }))));
  if (lg.ryukyoku) box.append(actionButton("九種九牌", "", null, act({ kind: "ryukyoku" })));
  if (lg.pass) box.append(actionButton("パス", "pass", null, act({ kind: "pass" })));
  if (riichiMode) box.append(el("div", "note", "切る牌を選んでください（牌に乗せると待ちが出ます）"));
}

function onTileClick(pai, isTsumo) {
  if (viewing || !live.prompt) return;
  sendAction(riichiMode ? { kind: "reach", pai, tsumogiri: isTsumo } : { kind: "dahai", pai, tsumogiri: isTsumo });
}

// 便利ボタン: 自動和了・鳴きなし・ツモ切り
function autoAction(p) {
  const lg = p.legal;
  if (auto.win && lg.hora) return { kind: "hora" };
  if (lg.discards.length === 0) return auto.nocall && !lg.hora && lg.pass ? { kind: "pass" } : null;
  if (auto.tsumogiri && lg.tsumo_pai && lg.discards.includes(lg.tsumo_pai) && !lg.hora) {
    return { kind: "dahai", pai: lg.tsumo_pai, tsumogiri: true };
  }
  return null;
}
function tryAuto(p) {
  if (viewing || !p || !autoAction(p)) return;
  setTimeout(() => {
    if (!live.prompt || live.prompt.id !== p.id) return;
    const a = autoAction(p);
    if (a) sendAction(a);
  }, 320);
}
function renderToggles() {
  $$("#toggles button[data-auto]").forEach((b) => b.classList.toggle("on", !!auto[b.dataset.auto]));
  $("#btn-assist").classList.toggle("on", assistOn());
  $("#btn-peek").classList.toggle("on", prefs.peek);
}

// ---------------------------------------------------------------- コーチの欄
function actEl(c, withQ = true) {
  const a = el("span", "act");
  if (c.tiles && c.tiles.length && c.kind !== "pass") {
    const ts = el("span", "tiles");
    const show = c.kind === "pon" || c.kind === "kan" ? c.tiles.slice(0, 1) : c.tiles;
    show.forEach((p) => ts.append(tileEl(p)));
    a.append(ts);
  }
  a.append(el("span", "", c.text));
  if (withQ) a.append(el("span", "q", `評価値 ${c.q.toFixed(2)}`));
  return a;
}

function factsTable(r) {
  const f = r.facts || {};
  const a = f.actual, b = f.best;
  if (!a || !b) return null;
  const rows = [];
  if (a.shanten !== null && a.shanten !== undefined) rows.push(["シャンテン数", shantenText(a.shanten), shantenText(b.shanten)]);
  if (a.ukeire !== null && a.ukeire !== undefined && (a.kind !== "hora" && b.kind !== "hora")) {
    const word = (x) => (x.shanten === 0 ? "待ち " : "") + `${x.ukeire} 枚`;
    rows.push(["受け入れ", word(a), word(b)]);
  }
  if (a.tenpai_wait_avg !== undefined && a.tenpai_wait_avg !== null && b.tenpai_wait_avg !== undefined && b.tenpai_wait_avg !== null) {
    rows.push(["テンパイ時の待ち（平均）", `${a.tenpai_wait_avg} 枚`, `${b.tenpai_wait_avg} 枚`]);
  }
  const seats = new Map();
  (a.danger || []).forEach((d) => seats.set(d.seat, [d.label, d.cls, "—"]));
  (b.danger || []).forEach((d) => { const x = seats.get(d.seat) || [d.label, "—", "—"]; x[2] = d.cls; seats.set(d.seat, x); });
  seats.forEach((x) => rows.push([`危険度（${x[0]}）`, x[1], x[2]]));
  const val = (x) => {
    if (x.kind === "hora" && x.points) return `${x.points} 点`;
    const v = x.value_riichi && x.kind === "reach" ? x.value_riichi : x.value_dama;
    if (!v) return null;
    if (!v.max) return "役なし";
    return v.min === v.max ? `${v.max} 点` : `${v.min}〜${v.max} 点`;
  };
  if (val(a) || val(b)) rows.push(["打点（ロン）", val(a) || "—", val(b) || "—"]);
  if (a.dora_after !== undefined && b.dora_after !== undefined) rows.push(["手のドラ", `${a.dora_after} 枚`, `${b.dora_after} 枚`]);
  if (!rows.length) return null;
  const t = el("table", "facts");
  const head = el("tr"); ["", "自分の手", "推奨"].forEach((h) => head.append(el("th", "", h))); t.append(head);
  rows.forEach((r3) => { const tr = el("tr"); r3.forEach((c, i) => tr.append(el(i ? "td" : "th", "", c))); t.append(tr); });
  return t;
}

function reviewCard(r, opts = {}) {
  const card = el("div", "card " + (r.bad ? "bad" : r.same ? "ok" : ""));
  const v = el("div", "verdict");
  if (r.same) v.append(el("span", "tag ok", "一致"), el("span", "", "Miai と同じ手"));
  else if (r.bad) v.append(el("span", "tag bad", "悪手"), el("span", "", `評価値の差 ${r.diff.toFixed(2)}`));
  else v.append(el("span", "tag minor", "微差"), el("span", "", `評価値の差 ${r.diff.toFixed(2)}（指摘なし）`));
  card.append(v);
  if (r.kyoku) card.append(el("div", "muted small", `${r.kyoku} ${r.junme} 巡目`));
  const kv = el("div", "kv");
  kv.append(el("div", "k", "自分の手")); kv.append(actEl(r.actual));
  if (!r.same) { kv.append(el("div", "k", "推奨の手")); kv.append(actEl(r.best)); }
  card.append(kv);
  // 評価値の上位 3 候補は、一致・微差・悪手のどれでも出す（自分の手に印を付ける）
  if (r.top && r.top.length) {
    card.append(el("h3", "", r.top.length >= 3 ? "評価値の上位 3 候補" : `評価値の候補（全 ${r.top.length} つ）`));
    const ol = el("ol", "cands");
    r.top.forEach((c) => {
      const mine = c.mine !== undefined ? c.mine : c.text === r.actual.text;
      const li = el("li", mine ? "mine" : "");
      const a = actEl(c);
      if (mine) a.append(el("span", "me-tag", "自分の手"));
      li.append(a); ol.append(li);
    });
    card.append(ol);
    if (r.rank && r.rank > 3) card.append(el("div", "muted small", `自分の手は ${r.n_candidates} 候補のうち ${r.rank} 番目`));
  }
  if (!r.same && r.reasons && r.reasons.length) {
    card.append(el("h3", "", "理由"));
    const ul = el("ul", "reasons");
    r.reasons.forEach((x) => ul.append(el("li", "", x)));
    card.append(ul);
  }
  if (r.llm) { card.append(el("h3", "", "解説（ローカル LLM）")); card.append(el("div", "llm", r.llm)); }
  else if (r.llm_pending) card.append(el("div", "llm muted", "解説を作っています…"));
  if (!r.same || opts.full) { const ft = factsTable(r); if (ft) { card.append(el("h3", "", "事実")); card.append(ft); } }
  if (opts.withOk) {
    const foot = el("div", "row okrow");   // カードが長くても、欄の下に見えたまま（style.css の .okrow）
    const ok = el("button", "primary", "OK（続ける）"); ok.id = "btn-review-ok";
    ok.addEventListener("click", doContinue);
    foot.append(ok, el("span", "muted small", "Enter / スペースでも進みます"));
    card.append(foot);
  }
  return card;
}

function renderCoach() {
  const box = $("#review-box"); box.replaceChildren();
  if (settings && settings.mode === "after" && live.phase !== "game_end") {
    box.append(el("p", "muted", "「対局後にまとめて振り返る」設定です。評価は半荘が終わってから出ます。"));
  } else if (live.lastReview) {
    box.append(reviewCard(live.lastReview, { withOk: live.waiting === "review" }));
  } else {
    box.append(el("p", "muted", "自分が打つと、ここに Miai の評価が出ます。"));
  }
  const list = $("#flag-list"); list.replaceChildren();
  $("#flag-title").hidden = live.flagged.length === 0;
  [...live.flagged].reverse().forEach((r) => list.append(flagItem(r, () => { live.lastReview = r; renderCoach(); })));
}

function flagItem(r, onClick) {
  const it = el("div", "flag-item");
  it.append(el("span", "tag " + (r.bad ? "bad" : r.same ? "ok" : "minor"), r.bad ? "悪手" : r.same ? "一致" : "微差"));
  it.append(el("span", "small", `${r.kyoku || ""} ${r.junme || ""}巡`));
  it.append(actEl(r.actual, false));
  if (!r.same) { it.append(el("span", "muted", "→")); it.append(actEl(r.best, false)); }
  it.addEventListener("click", onClick);
  return it;
}

function renderHint() {
  const box = $("#hint-box");
  const p = live.prompt;
  if (!p || !p.hint || viewing || !assistOn()) { box.hidden = true; return; }
  box.hidden = false; box.replaceChildren();
  box.append(el("div", "small muted", "ヒント（Miai の推奨）"));
  box.append(actEl(p.hint.best));
}

// ---------------------------------------------------------------- 局の結果・半荘の結果
let modalOpen = false;
function openModal(node) { const b = $("#modal-box"); b.replaceChildren(node); modalOpen = true; $("#modal").hidden = !!viewing; }
function closeModal() { modalOpen = false; $("#modal").hidden = true; }

function countUp(node, to, suffix, ms = 650) {
  const t0 = performance.now();
  const step = (now) => {
    const k = Math.min(1, (now - t0) / ms);
    node.textContent = Math.round(to * (1 - Math.pow(1 - k, 3))) + suffix;
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function tilesRow(hand, melds, winTile, small) {
  const row = el("div", "tiles" + (small ? " small" : ""));
  const g = el("div", "grp");
  [...hand].sort((a, b) => tileOrder(a) - tileOrder(b)).forEach((p) => g.append(tileEl(p)));
  row.append(g);
  if (winTile) { const w = el("div", "grp"); w.append(tileEl(winTile, "last")); row.append(w); }
  (melds || []).forEach((m) => {
    const mg = el("div", "grp");
    if (m.type === "ankan") { mg.append(tileEl("back"), tileEl(m.tiles[0]), tileEl(m.tiles[1]), tileEl("back")); }
    else m.tiles.forEach((p) => mg.append(tileEl(p)));
    row.append(mg);
  });
  return row;
}

function resultBlock(r, names, human) {
  const d = el("div", "result");
  const nm = (s) => seatLabel(s, human, names);
  if (r.type === "hora") {
    const ron = r.actor !== r.target;
    // 1 行目: 誰の和了か（ロンなら誰から）
    const who = el("div", "who" + (r.actor === human ? " me" : ""));
    who.append(el("span", "nm", nm(r.actor)), el("span", "", " の "), el("span", "kind " + (ron ? "ron" : "tsumo"), ron ? "ロン" : "ツモ"));
    if (ron) who.append(el("span", "from" + (r.target === human ? " me" : ""), `放銃: ${nm(r.target)}`));
    d.append(who);
    const hand = [...r.hand];
    if (!ron && r.win_tile) { const i = hand.lastIndexOf(r.win_tile); if (i >= 0) hand.splice(i, 1); }
    d.append(tilesRow(hand, r.melds, r.win_tile));
    const dr = el("div", "tiles small");
    const g1 = el("div", "grp"); g1.append(el("span", "small muted", "ドラ表示")); r.dora_markers.forEach((p) => g1.append(tileEl(p))); dr.append(g1);
    if (r.ura_markers && r.ura_markers.length) { const g2 = el("div", "grp"); g2.append(el("span", "small muted", "裏")); r.ura_markers.forEach((p) => g2.append(tileEl(p))); dr.append(g2); }
    d.append(dr);
    const y = el("div", "yaku");
    r.detail.yaku.forEach(([name, han], i) => {
      const sp = el("span", "", r.detail.yakuman ? name : `${name} ${han}翻`);
      sp.style.setProperty("--i", i); y.append(sp);
    });
    d.append(y);
    const pts = el("div", "points");
    const head = r.detail.yakuman ? "" : `${r.detail.fu}符 ${r.detail.han}翻 `;
    pts.append(el("span", "", head));
    if (r.detail.level) pts.append(el("span", "lvl", r.detail.level));
    const num = el("span", "", "");
    pts.append(num);
    if (ron) countUp(num, r.detail.ron, " 点");
    else if (r.detail.is_oya) countUp(num, r.detail.tsumo_ko, " 点オール");
    else num.textContent = `${r.detail.tsumo_ko}・${r.detail.tsumo_oya} 点`;
    d.append(pts);
    if (r.pao !== null && r.pao !== undefined) d.append(el("div", "small", `包（責任払い）: ${nm(r.pao)}`));
  } else {
    d.append(el("div", "points", r.reason));
    if (r.tenpai) {
      r.tenpai.forEach((tp, s) => {
        if (tp && r.hands && r.hands[s]) { d.append(el("div", "small", `${nm(s)}: テンパイ`)); d.append(tilesRow(r.hands[s], [], null, true)); }
      });
      const noten = r.tenpai.map((tp, s) => (tp ? null : nm(s))).filter(Boolean);
      if (noten.length) d.append(el("div", "small muted", `ノーテン: ${noten.join("、")}`));
    }
  }
  return d;
}

function scoresTable(names, human, before, after) {
  const t = el("table", "scores");
  const head = el("tr"); ["", "前", "増減", "後"].forEach((h) => head.append(el("th", "", h))); t.append(head);
  names.forEach((n, s) => {
    const tr = el("tr", s === human ? "me" : "");
    tr.append(el("td", "", (s === human ? "あなた" : n)));
    tr.append(el("td", "", String(before[s])));
    const diff = after[s] - before[s];
    tr.append(el("td", diff > 0 ? "plus" : diff < 0 ? "minus" : "", diff ? fmt(diff) : "0"));
    tr.append(el("td", "", String(after[s])));
    t.append(tr);
  });
  return t;
}

// 局の終わり: 卓を見せたまま間を置き（和了は和了った人の席の前に「ロン／ツモ」）、そのあと結果の窓。
// 間の長さは先頭の KYOKU_END_PAUSE_MS。
let kyokuEndTimer = null;
function onKyokuEnd(m, immediate) {
  live.phase = "kyoku_end"; live.prompt = null; live.waiting = "kyoku";
  clearTimeout(kyokuEndTimer);
  const show = () => {
    if (live.waiting === "kyoku" && live.phase === "kyoku_end") { clearWinFx(); showKyokuEnd(m); render(); }
  };
  render();
  if (immediate || viewing) { show(); return; }
  const horas = m.results.filter((r) => r.type === "hora");
  const fast = !!settings && Number(settings.speed) === 0;
  const ms = fast ? KYOKU_END_PAUSE_MS.fast : horas.length ? KYOKU_END_PAUSE_MS.hora : KYOKU_END_PAUSE_MS.ryukyoku;
  const fx = prefs.fx && !fast;
  if (horas.length) {
    sfx("win");
    if (fx) {
      // 手の高さで演出を選ぶ（上の「和了の演出」）。タップしたら、すぐ結果の窓を出す
      const wait = playAgari(m, horas, () => { clearTimeout(kyokuEndTimer); show(); });
      kyokuEndTimer = setTimeout(show, wait);
      return;
    }
  } else {
    sfx("draw");
    if (fx) winFx(m.results[0] ? m.results[0].reason : "流局", "draw", ms);
  }
  kyokuEndTimer = setTimeout(show, ms);
}

function showKyokuEnd(m) {
  const box = el("div");
  box.append(el("h2", "", `${m.name} の結果`));
  m.results.forEach((r) => box.append(resultBlock(r, m.names, m.human)));
  box.append(scoresTable(m.names, m.human, m.scores_before, m.scores_after));
  const foot = el("div", "foot");
  foot.append(el("span", "muted small", "Enter / スペースでも進みます"));
  const ok = el("button", "primary", "次へ"); ok.id = "btn-next";
  ok.addEventListener("click", doContinue);
  foot.append(ok); box.append(foot);
  openModal(box);
}

function showGameEnd(m) {
  const box = el("div");
  box.append(el("h2", "", "半荘の結果"));
  const order = [0, 1, 2, 3].sort((a, b) => m.ranks[a] - m.ranks[b]);
  order.forEach((s, i) => {
    const row = el("div", `rank-row r${m.ranks[s]}` + (s === m.human ? " me" : ""));
    row.style.setProperty("--i", i);
    row.append(el("span", "rk", `${m.ranks[s]}位`), el("span", "nm", s === m.human ? "あなた" : m.names[s]), el("span", "sc", String(m.final_scores[s])));
    box.append(row);
  });
  const rv = m.reviews || [];
  const bad = rv.filter((r) => r.bad);
  const same = rv.filter((r) => r.same).length;
  box.append(el("p", "", `自分の判断 ${rv.length} 回のうち、Miai と一致 ${same} 回（${rv.length ? Math.round(same * 100 / rv.length) : 0}%）、悪手の指摘 ${bad.length} 回。`));
  if (bad.length) {
    box.append(el("h3", "", "指摘された手（評価値の差が大きい順）"));
    [...bad].sort((a, b) => b.diff - a.diff).forEach((r) => box.append(reviewCard(r, {})));
  }
  const foot = el("div", "foot");
  const view = el("button", "", "牌譜で見直す");
  view.addEventListener("click", () => { closeModal(); showTab("games"); openGame(m.id); });
  const again = el("button", "primary", "新しい対局");
  again.addEventListener("click", () => send({ cmd: "new_game" }));
  foot.append(view, again); box.append(foot);
  live.flagged = bad;
  openModal(box);
  renderCoach();
}

// ---------------------------------------------------------------- 牌譜の見直し
async function loadGames() {
  const list = $("#games-list");
  let games = [];
  try { games = await apiGet("/api/games"); } catch (e) { return; }
  list.replaceChildren();
  if (!games.length) { list.append(el("p", "muted", "まだ牌譜がありません。半荘を 1 回打つと、ここに並びます。")); return; }
  games.forEach((g) => {
    const it = el("div", "game-item");
    const h = g.human_seat;
    const when = g.started_at.replace("T", " ").slice(0, 16);
    it.append(el("span", "", when));
    if (h !== null && h !== undefined) {
      it.append(el("span", "tag " + (g.ranks[h] === 1 ? "ok" : g.ranks[h] === 4 ? "bad" : "minor"), `${g.ranks[h]} 位`));
      it.append(el("span", "small", `${g.final_scores[h]} 点`));
      it.append(el("span", "small muted", `悪手 ${g.bad}／判断 ${g.decisions}`));
    } else it.append(el("span", "small muted", `${g.kyokus} 局`));
    it.addEventListener("click", () => openGame(g.id));
    list.append(it);
  });
}

// ---------------------------------------------------------------- 傾向（たまった牌譜から、Miai とずれやすい場面）
const pct = (x) => `${Math.round(x * 100)}%`;
const ptx = (x) => x.toFixed(2);

const modeLabel = (key) => (playModes.find((m) => m.key === key) || {}).label || key;

async function loadTrends() {
  const box = $("#trends-box");
  const auto = trendsMode === null;
  const mode = auto ? (settings && settings.play_mode) || "all" : trendsMode;
  let t;
  try {
    t = await apiGet("/api/trends?mode=" + encodeURIComponent(mode));
    // まだ選んでいない時: 今のモードの牌譜が無く、ほかのモードにはあるなら、すべてを見せる
    const others = t && t.mode_games ? Object.values(t.mode_games).reduce((a, b) => a + b, 0) : 0;
    if (auto && mode !== "all" && t && !t.error && !t.games && others) t = await apiGet("/api/trends?mode=all");
  } catch (e) { box.replaceChildren(el("p", "muted", "読み込めませんでした。")); return; }
  renderTrends(t);
}

/** 傾向の上の「AI の打ち方」の選び方（すべて / モードごと。かっこの中は半荘の数） */
function trendsModePicker(t) {
  const row = el("div", "trends-mode");
  row.append(el("span", "small", "AI の打ち方:"));
  const sel = el("select");
  const games = t.mode_games || {};
  const total = Object.values(games).reduce((a, b) => a + b, 0);
  const add = (value, text) => { const o = el("option", "", text); o.value = value; sel.append(o); };
  add("all", "すべて（" + total + "）");
  playModes.forEach((m) => add(m.key, m.label + "（" + (games[m.key] || 0) + "）"));
  sel.value = t.play_mode || "all";
  sel.addEventListener("change", () => { trendsMode = sel.value; loadTrends(); });
  row.append(sel);
  return row;
}

function renderTrends(t) {
  const box = $("#trends-box");
  box.replaceChildren();
  if (!t || t.error) { box.append(el("p", "muted", "読み込めませんでした。")); return; }
  if (t.mode_games && playModes.length) box.append(trendsModePicker(t));
  const filtered = !!t.play_mode && t.play_mode !== "all";
  if (!t.decisions) {
    if (filtered) {
      box.append(el("p", "muted", "「" + modeLabel(t.play_mode) + "」で打った牌譜は、まだありません。上で「すべて」かほかの打ち方を選ぶと、その牌譜の傾向を見られます。"));
      return;
    }
    box.append(el("p", "muted", "まだ数えられる牌譜がありません。半荘を打つと、自分の判断が Miai とずれやすい場面をここにまとめます。"));
    if (t.skipped_old) box.append(el("p", "muted small", `Mortal の頃の牌譜 ${t.skipped_old} 件は、評価の目盛りが違うので数えていません。`));
    if (t.skipped_peeked) box.append(el("p", "muted small", `相手の手牌を見ながら打った ${t.skipped_peeked} 手は数えていません。`));
    return;
  }
  box.append(el("p", "", `新しい方から ${t.games} 半荘、自分の判断 ${t.decisions} 回のうち、Miai と同じ手は ${pct(t.same_rate)}。1 回あたりの損は平均 ${ptx(t.avg_loss)} pt です。`));
  if (t.games < 3) box.append(el("p", "muted small", "まだ牌譜が少ないので、たまたまの結果かもしれません。半荘を重ねるほど確かになります。"));

  const byKey = Object.fromEntries(t.categories.map((c) => [c.key, c]));
  if (t.weak.length) {
    box.append(el("h3", "", "弱いところ（1 回あたりの損が大きい場面）"));
    t.weak.forEach((k) => box.append(weakCard(byKey[k])));
  } else {
    box.append(el("p", "muted", `どの場面も判断が ${t.min_decisions} 回に届いていないか、損がほとんどありません。もう少し打つと弱いところが分かります。`));
  }

  box.append(el("h3", "", "場面ごとの成績"));
  const tbl = el("table", "facts trends");
  const head = el("tr");
  ["場面", "判断", "一致", "損/回", "悪手"].forEach((h) => head.append(el("th", "", h)));
  tbl.append(head);
  t.categories.forEach((c) => {
    const tr = el("tr", t.weak.includes(c.key) ? "weak" : "");
    [c.name, String(c.n), pct(c.same_rate), ptx(c.avg_loss), String(c.bad)].forEach((v) => tr.append(el("td", "", v)));
    tbl.append(tr);
  });
  box.append(tbl);
  box.append(el("p", "muted small", "損は、Miai の推奨と自分の手の評価値の差（順位点込みの pt）。おすすめは Miai の判断の傾向で、いつも正しいとは限りません。"));
  const used = Object.values(t.mode_games || {}).filter((n) => n > 0).length;
  if (!filtered && used > 1) box.append(el("p", "muted small", "打ち方によって Miai の推奨と pt の目盛りが違います。打ち方ごとに見ると、より正確です。"));
  if (playModes.length) box.append(el("p", "muted small", "打ち方を選べるようになる前の牌譜は「ラス回避」で数えています。"));
  if (t.skipped_old) box.append(el("p", "muted small", `Mortal の頃の牌譜 ${t.skipped_old} 件は、評価の目盛りが違うので数えていません。`));
  if (t.skipped_peeked) box.append(el("p", "muted small", `相手の手牌を見ながら打った ${t.skipped_peeked} 手は数えていません。`));
}

function weakCard(c) {
  const card = el("div", "card trend");
  card.append(el("div", "verdict", `${c.name}`));
  card.append(el("p", "small muted", `判断 ${c.n} 回・Miai と一致 ${pct(c.same_rate)}・1 回あたりの損 ${ptx(c.avg_loss)} pt`));
  const p = c.patterns[0];
  if (p) {
    card.append(el("p", "", `よくあるずれ: ${p.label}（${p.n} 回）`));
    card.append(el("p", "advice", p.advice));
  }
  if (c.examples.length) {
    card.append(el("div", "small muted", "損の大きかった局面（押すと牌譜のその場面を開きます）"));
    c.examples.forEach((x) => {
      const it = el("div", "flag-item");
      const when = (x.started_at || "").replace("T", " ").slice(5, 16);
      it.append(el("span", "small muted", when), el("span", "", `${x.kyoku || ""} ${x.junme ? x.junme + " 巡目" : ""}`.trim()));
      it.append(el("span", "", `あなた: ${x.actual}`), el("span", "", `Miai: ${x.best}`), el("span", "tag bad", `-${ptx(x.diff)}`));
      it.addEventListener("click", () => { showTab("games"); openGame(x.game, x.kyoku_n, x.i); });
      card.append(it);
    });
  }
  return card;
}

async function openGame(id, kyokuN, gotoI) {
  const rec = await apiGet(`/api/games/${id}`);
  if (rec.error) return;
  viewer.rec = rec;
  $("#games-list").hidden = true; $("#viewer").hidden = false;
  const sel = $("#v-kyoku"); sel.replaceChildren();
  rec.kyokus.forEach((k) => { const o = el("option", "", k.name); o.value = k.n; sel.append(o); });
  await openKyoku(kyokuN || 0, gotoI);
}

async function openKyoku(n, gotoI) {
  const rec = viewer.rec;
  const reveal = $("#v-reveal").checked ? 1 : 0;
  const data = await apiGet(`/api/games/${rec.id}/kyoku/${n}?reveal=${reveal}`);
  viewer.kyoku = n; viewer.steps = data.steps; viewer.results = data.results;
  $("#v-kyoku").value = n;
  const first = data.steps.length ? data.steps[0].i : 0;
  const last = data.steps.length ? data.steps[data.steps.length - 1].i : 0;
  viewer.reviews = {};
  rec.reviews.filter((r) => r.i >= first && r.i <= last).forEach((r) => { viewer.reviews[r.i] = r; });
  let idx = 0;
  if (gotoI !== undefined) { const f = data.steps.findIndex((s) => s.i === gotoI); if (f >= 0) idx = f; }
  const vr = $("#v-result"); vr.replaceChildren();
  const k = rec.kyokus[n];
  k.results.forEach((r) => {
    const names = rec.names, h = rec.human_seat;
    const nm = (s) => seatLabel(s, h, names);
    let text;
    if (r.type === "hora") text = (r.actor !== r.target ? `${nm(r.actor)} のロン・放銃 ${nm(r.target)}` : `${nm(r.actor)} のツモ`) + `・${r.detail.total} 点`;
    else text = r.reason;
    vr.append(el("div", "small", "結果: " + text));
  });
  const vl = $("#v-list"); vl.replaceChildren();
  Object.values(viewer.reviews).sort((a, b) => a.i - b.i).forEach((r) => {
    const it = flagItem(r, () => { const f = viewer.steps.findIndex((s) => s.i === r.i); if (f >= 0) viewerGoto(f); });
    it.classList.add("v-item"); it.dataset.i = r.i;
    vl.append(it);
  });
  if (!Object.keys(viewer.reviews).length) vl.append(el("p", "muted small", "この局には自分の判断の記録がありません。"));
  viewerGoto(idx);
}

function viewerGoto(idx) {
  if (!viewer.steps.length) return;
  viewer.idx = Math.max(0, Math.min(viewer.steps.length - 1, idx));
  const st = viewer.steps[viewer.idx];
  const k = viewer.rec.kyokus[viewer.kyoku];
  viewing = { s: st.s, label: `牌譜の見直し中: ${k.name}` };
  $("#v-pos").textContent = `${viewer.idx + 1} / ${viewer.steps.length}`;
  const box = $("#v-review"); box.replaceChildren();
  const r = viewer.reviews[st.i];
  if (r) box.append(reviewCard(r, { full: true }));
  $$("#v-list .v-item").forEach((e) => e.classList.toggle("cur", Number(e.dataset.i) === st.i));
  render();
}

function viewerJumpMine(dir) {
  const keys = Object.keys(viewer.reviews).map(Number).sort((a, b) => a - b);
  const curI = viewer.steps[viewer.idx] ? viewer.steps[viewer.idx].i : -1;
  const target = dir > 0 ? keys.find((k) => k > curI) : [...keys].reverse().find((k) => k < curI);
  if (target === undefined) return;
  const f = viewer.steps.findIndex((s) => s.i === target);
  if (f >= 0) viewerGoto(f);
}

// ---------------------------------------------------------------- 設定とタブ
/** 設定の「AI の打ち方」（モードごとに、名前・短い説明・順位ボーナス） */
function renderPlayModes() {
  const sel = $("#set-play-mode");
  sel.replaceChildren();
  playModes.forEach((m) => {
    const o = el("option", null, m.label);
    o.value = m.key;
    sel.append(o);
  });
  if (!sel.dataset.bound) {
    sel.dataset.bound = "1";
    sel.addEventListener("change", () => { showPlayModeDesc(sel.value); patchSettings({ play_mode: sel.value }); });
  }
  if (settings) applySettingsToForm();
}

/** 選んでいる打ち方の説明と順位ボーナス（プルダウンの下に出す） */
function showPlayModeDesc(key) {
  const box = $("#set-play-mode-desc");
  const m = playModes.find((x) => x.key === key);
  box.replaceChildren();
  if (!m) return;
  box.append(el("span", "pm-desc small", m.desc));
  if (m.bonus) box.append(el("br"), el("span", "muted small", m.bonus));
}

function applySettingsToForm() {
  if (!settings) return;
  $$('input[name="mode"]').forEach((r) => { r.checked = r.value === settings.mode; });
  if (playModes.length) { $("#set-play-mode").value = settings.play_mode; showPlayModeDesc(settings.play_mode); }
  $("#set-pause").checked = !!settings.pause_on_bad;
  $("#set-hint").checked = !!settings.hint;
  $("#set-threshold").value = settings.threshold;
  $("#set-speed").value = String(settings.speed);
  if ($("#set-speed").value !== String(settings.speed)) $("#set-speed").value = "1";
  $("#set-seat").value = String(settings.seat);
  $("#set-llm").checked = !!settings.llm.enabled;
  $("#set-llm-model").value = settings.llm.model || "";
  $("#set-llm-url").value = settings.llm.url || "";
  $("#set-sfx").checked = prefs.sfx;
  $("#set-fx").checked = prefs.fx;
  renderCoach();
}
function patchSettings(patch) { send({ cmd: "settings", patch }); }

function showTab(name, keepView) {
  $$("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
  $$(".tab").forEach((t) => t.classList.toggle("on", t.id === "tab-" + name));
  if (name === "games" && !viewer.rec) loadGames();
  if (name === "trends") loadTrends();
  if (name === "settings" && settings && settings.llm.enabled) send({ cmd: "llm_status" });
  if (name !== "games" && !keepView && viewing && viewing.label.startsWith("牌譜")) { viewing = null; render(); }
}

function bind() {
  $("#btn-start").addEventListener("click", () => { sfx("click"); send({ cmd: "new_game" }); });
  $("#btn-new").addEventListener("click", () => {
    if (live.phase === "playing" || live.phase === "kyoku_end") { if (!confirm("今の対局をやめて、新しい対局を始めますか？")) return; }
    send({ cmd: "new_game" });
  });
  $("#btn-stop").addEventListener("click", () => { if (confirm("対局をやめますか？（牌譜は保存されません）")) send({ cmd: "stop" }); });
  $$("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  $("#banner").addEventListener("click", () => { if (viewing) { viewing = null; render(); renderHint(); } });
  $("#console").addEventListener("click", () => {
    showDiff = !showDiff; render();
    clearTimeout($("#console")._t);
    if (showDiff) $("#console")._t = setTimeout(() => { showDiff = false; render(); }, 3500);
  });
  $("#agari").addEventListener("click", () => { const f = agari.skip; if (f) f(); });   // 和了の演出はタップで飛ばす
  $("#btn-peek").addEventListener("click", () => {
    prefs.peek = !prefs.peek;
    localStorage.setItem("mj.peek", prefs.peek ? "1" : "0");
    send({ cmd: "peek", on: prefs.peek });
    sfx("click"); renderToggles(); render();
  });
  $("#btn-assist").addEventListener("click", () => {
    if (!settings) return;
    // すぐ出し入れする（設定は裏で保存。返ってきた settings でもう一度描く）
    settings = { ...settings, hint: !settings.hint };
    patchSettings({ hint: settings.hint });
    sfx("click"); applySettingsToForm(); renderToggles(); render(); renderHint();
  });
  $$("#toggles button[data-auto]").forEach((b) => b.addEventListener("click", () => {
    auto[b.dataset.auto] = !auto[b.dataset.auto];
    sfx("click"); renderToggles();
    if (live.prompt) tryAuto(live.prompt);
  }));
  $$('input[name="mode"]').forEach((r) => r.addEventListener("change", () => patchSettings({ mode: r.value })));
  $("#set-pause").addEventListener("change", (e) => patchSettings({ pause_on_bad: e.target.checked }));
  $("#set-hint").addEventListener("change", (e) => patchSettings({ hint: e.target.checked }));
  $("#set-threshold").addEventListener("change", (e) => patchSettings({ threshold: Number(e.target.value) }));
  if (LOCAL) {
    $("#data-move").hidden = false;
    $("#btn-export").addEventListener("click", () => { sfx("click"); exportBackup(); });
    $("#btn-import").addEventListener("click", () => { sfx("click"); $("#import-file").value = ""; $("#import-file").click(); });
    $("#import-file").addEventListener("change", (e) => importBackup(e.target.files && e.target.files[0]));
  }
  $("#set-speed").addEventListener("change", (e) => patchSettings({ speed: Number(e.target.value) }));
  $("#set-seat").addEventListener("change", (e) => patchSettings({ seat: e.target.value === "random" ? "random" : Number(e.target.value) }));
  $("#set-sfx").addEventListener("change", (e) => { prefs.sfx = e.target.checked; localStorage.setItem("mj.sfx", prefs.sfx ? "1" : "0"); sfx("click"); });
  $("#set-fx").addEventListener("change", (e) => { prefs.fx = e.target.checked; localStorage.setItem("mj.fx", prefs.fx ? "1" : "0"); });
  const llm = () => patchSettings({ llm: { enabled: $("#set-llm").checked, model: $("#set-llm-model").value, url: $("#set-llm-url").value } });
  ["#set-llm", "#set-llm-model", "#set-llm-url"].forEach((s) => $(s).addEventListener("change", llm));
  $("#v-back").addEventListener("click", () => { viewer.rec = null; $("#viewer").hidden = true; $("#games-list").hidden = false; viewing = null; render(); loadGames(); });
  $("#v-kyoku").addEventListener("change", (e) => openKyoku(Number(e.target.value)));
  $("#v-reveal").addEventListener("change", () => openKyoku(viewer.kyoku, viewer.steps[viewer.idx] ? viewer.steps[viewer.idx].i : undefined));
  $("#v-first").addEventListener("click", () => viewerGoto(0));
  $("#v-prev").addEventListener("click", () => viewerGoto(viewer.idx - 1));
  $("#v-next").addEventListener("click", () => viewerGoto(viewer.idx + 1));
  $("#v-last").addEventListener("click", () => viewerGoto(viewer.steps.length - 1));
  $("#v-prev-mine").addEventListener("click", () => viewerJumpMine(-1));
  $("#v-next-mine").addEventListener("click", () => viewerJumpMine(1));
  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT" || e.target.tagName === "SELECT") return;
    if ((e.key === "Enter" || e.key === " ") && live.waiting) { e.preventDefault(); if (live.waiting !== "kyoku" || modalOpen) doContinue(); }
    else if (viewing && viewer.rec && e.key === "ArrowRight") viewerGoto(viewer.idx + 1);
    else if (viewing && viewer.rec && e.key === "ArrowLeft") viewerGoto(viewer.idx - 1);
  });
}

bind();
renderToggles();
connect();
