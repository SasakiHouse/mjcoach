// mjcore.js — Mortal のルールと打ち手（mjcore.wasm）を JavaScript から使う ES モジュール。
//
// 中身は Mortal の libriichi（コミット 0cff2b52982be5b1163aa9a62fb01f03ce91e0d2、AGPL-3.0-or-later）を
// pyo3 なしで写した Rust の箱（mobile/mjcore）。判定・数え方・局面の数字は元と同じ。
//
// 使い方:
//   import { loadMjCore } from "./mjcore.js";
//   const core = await loadMjCore({ wasmUrl: "mjcore.wasm" });
//   // PlayerState（libriichi.state.PlayerState と同じ中身）
//   const id = core.psNew(seat);
//   const cans = core.psUpdate(id, eventJson);     // ActionCandidate の全部の項目（can_act なども）
//   const mask = core.psMask(id);                  // Uint8Array(46)。encode_obs(4, false) の mask
//   const v = core.psCall(id, "waits");            // getter・メソッドを名前で（一覧は PS_NAMES）
//   core.psFree(id);
//   // ボット（mortal.py を MORTAL_REVIEW_MODE=1 で起こした時と同じ返事）
//   const bot = core.botNew(seat);
//   const reply = await core.botReact(bot, eventJson, infer);   // いつも JSON 文字列を 1 つ返す
//   core.botFree(bot);
//
//   // Pyodide の中の Python から使う（mobile/py/libriichi が中で呼ぶ）
//   pyodide.registerJsModule("mjcore_js", pyBridge(core));
//
// 罠:
// - Rust の panic（元のコードの assert。ふつうの牌譜では起きない。元の Python では PanicException）は wasm の trap に
//   なり、ここでは MjCorePanic を投げる（文言は元と同じ）。trap で戻らない影のスタックの位置はここで書き戻す。
//   その後もほかの PlayerState・ボットは使えるが、panic した物の中身は途中までしか進んでいない。作り直すこと。
// - ルール違反の通知・できない手は MjCoreError（文言は元の RuntimeError と同じ）。
// - botReact は 1 つのボットについて順番に呼ぶ（前の返事を待ってから次の通知）。別のボットどうしは並べてよいが、
//   infer が同時に呼ばれる。mjinfer.js の infer は中で 1 つずつ順に流す。
// - psMask は encode_obs を丸ごと作る（局面の数字も作る）ので 1 回 1〜3 ms かかる。合法手だけ欲しい時も同じ。

const OBS_COLS = 34;
const ACTIONS = 46;

/** PlayerState の getter とメソッド（Python の libriichi.state.PlayerState と同じ名前） */
export const PS_NAMES = [
  "player_id", "kyoku", "honba", "kyotaku", "is_oya", "tehai", "akas_in_hand", "chis", "pons", "minkans", "ankans",
  "at_turn", "shanten", "waits", "last_cans", "can_w_riichi", "self_riichi_declared", "self_riichi_accepted",
  "at_furiten", "last_self_tsumo", "last_kawa_tile", "ankan_candidates", "kakan_candidates",
  // ↓ 値を返すほかの問い合わせ
  "snapshot", "validate_reaction", "brief_info", "real_time_shanten", "self_riichi",
];

/** mortal.py のレビュー用モードが、何もできない通知に返す 1 行 */
export const NONE_REPLY = '{"type":"none","meta":{"mask_bits":0}}';

export class MjCoreError extends Error {
  constructor(message) { super(message); this.name = "MjCoreError"; }
}
export class MjCorePanic extends Error {
  constructor(message) { super(message); this.name = "MjCorePanic"; }
}

const now = () => (globalThis.performance ? performance.now() : Date.now());

/**
 * Pyodide の中の Python（mobile/py/libriichi）に渡す物。pyodide.registerJsModule("mjcore_js", pyBridge(core)) で渡す。
 * 例外を Python に渡さず、先頭の 1 文字で結果を返す: "0" 成功（続きが値）/ "1" 失敗（RuntimeError の文言）/
 * "2" panic（PanicException の文言）。局面の数字は ps_encode のあと obs_bytes / mask_bytes で取る。
 */
export function pyBridge(core) {
  const wrap = (fn) => (...a) => {
    try {
      return "0" + fn(...a);
    } catch (e) {
      if (e instanceof MjCorePanic) return "2" + e.message;
      if (e instanceof MjCoreError) return "1" + e.message;
      throw e;
    }
  };
  let last = null;
  return {
    ps_new: wrap((seat) => {
      try {
        return String(core.psNew(seat));
      } catch (e) {
        // 元の PlayerState(seat) は範囲外の席で panic する（PanicException）
        if (e instanceof MjCoreError) throw new MjCorePanic(e.message);
        throw e;
      }
    }),
    ps_free: (id) => core.psFree(id),
    ps_update: wrap((id, line) => core.psUpdateRaw(id, line)),
    ps_query: wrap((id, name, argsJson) => core.psCallRaw(id, name, ...(argsJson ? JSON.parse(argsJson) : []))),
    ps_encode: wrap((id, version, atKan) => {
      last = core.psEncode(id, version, !!atKan);
      return "";
    }),
    obs_bytes: () => new Uint8Array(last.obs.buffer, last.obs.byteOffset, last.obs.byteLength),
    mask_bytes: () => last.mask,
  };
}

/**
 * wasm を読み込む。表（シャンテン数・和了の形）の準備もここで済ませる。
 * @param {{wasmUrl?: string|URL, wasmBytes?: ArrayBuffer|Uint8Array, module?: WebAssembly.Module}} opts
 */
export async function loadMjCore({ wasmUrl, wasmBytes, module } = {}) {
  let instance;
  if (module) {
    instance = await WebAssembly.instantiate(module, {});
  } else {
    let bytes = wasmBytes;
    if (!bytes) {
      const res = await fetch(wasmUrl);
      if (!res.ok) throw new MjCoreError(`mjcore.wasm を読めない: ${res.status} ${wasmUrl}`);
      bytes = await res.arrayBuffer();
    }
    ({ instance } = await WebAssembly.instantiate(bytes, {}));
  }
  const core = new MjCore(instance);
  const t0 = now();
  core._guard(() => core.ex.mj_init());
  core.initMs = now() - t0;
  return core;
}

class MjCore {
  constructor(instance) {
    this.instance = instance;
    this.ex = instance.exports;
    this.enc = new TextEncoder();
    this.dec = new TextDecoder();
    this.scratchPtr = 0;
    this.scratchCap = 0;
    this.obsRows = this.ex.mj_obs_rows();      // 1012
    this.obsSize = this.obsRows * OBS_COLS;    // 1 局面の数字の個数
    this.lastTimings = null;                   // 直前の botReact の内訳（ミリ秒）
    this.version = JSON.parse(this._call(() => this.ex.mj_version()));
  }

  get memory() { return this.ex.memory; }

  // ------------------------------------------------------------ 受け渡しの道具
  _panicMessage() {
    const len = this.ex.mj_panic_len();
    if (!len) return "";
    return this.dec.decode(new Uint8Array(this.memory.buffer, this.ex.mj_panic_ptr(), len).slice());
  }

  /** wasm を呼ぶ。trap（Rust の panic）を MjCorePanic にする */
  _guard(fn) {
    const sp = this.ex.__stack_pointer;
    const spBefore = sp ? sp.value : 0;
    try {
      return fn();
    } catch (e) {
      if (e instanceof WebAssembly.RuntimeError) {
        // trap は Rust の影のスタックの位置を戻さない。戻しておかないと panic のたびにスタックが減っていく
        if (sp) sp.value = spBefore;
        throw new MjCorePanic(this._panicMessage() || String(e));
      }
      throw e;
    }
  }

  _out() {
    const len = this.ex.mj_out_len();
    if (!len) return "";
    return this.dec.decode(new Uint8Array(this.memory.buffer, this.ex.mj_out_ptr(), len).slice());
  }

  /** 戻り値 0 なら出口の文字列、それ以外なら MjCoreError */
  _call(fn) {
    const rc = this._guard(fn);
    const s = this._out();
    if (rc !== 0) throw new MjCoreError(s);
    return s;
  }

  /** 文字列を wasm の作業場所に書き、[場所, 長さ] を返す（次の _put まで有効） */
  _put(str) {
    if (typeof str !== "string") str = JSON.stringify(str);
    const need = str.length * 3 + 1;
    if (need > this.scratchCap) {
      if (this.scratchPtr) this.ex.mj_free(this.scratchPtr, this.scratchCap);
      this.scratchCap = Math.max(need, 4096);
      this.scratchPtr = this.ex.mj_alloc(this.scratchCap);
    }
    const view = new Uint8Array(this.memory.buffer, this.scratchPtr, this.scratchCap);
    const { written } = this.enc.encodeInto(str, view);
    return [this.scratchPtr, written];
  }

  // ------------------------------------------------------------ PlayerState
  /** libriichi.state.PlayerState(seat)。番号を返す */
  psNew(seat) {
    const id = this._guard(() => this.ex.mj_ps_new(seat >>> 0));
    if (id < 0) throw new MjCoreError(this._out());
    return id;
  }

  psFree(id) { this._guard(() => this.ex.mj_ps_free(id)); }

  /** update(通知) の答え（ActionCandidate の全部の項目）を JSON の文字列で */
  psUpdateRaw(id, eventJson) {
    const [p, n] = this._put(eventJson);
    return this._call(() => this.ex.mj_ps_update(id, p, n));
  }

  /** update(通知) → ActionCandidate の全部の項目（can_discard … target_actor と can_chi・can_kan・can_agari・can_pass・can_act） */
  psUpdate(id, eventJson) { return JSON.parse(this.psUpdateRaw(id, eventJson)); }

  /** getter・メソッドを名前で呼んだ答えの JSON 文字列（名前は PS_NAMES） */
  psCallRaw(id, name, ...args) {
    const [p, n] = this._put(JSON.stringify({ name, args }));
    return this._call(() => this.ex.mj_ps_query(id, p, n));
  }

  /** getter・メソッドを名前で呼ぶ。validate_reaction は通らなければ MjCoreError を投げる */
  psCall(id, name, ...args) { return JSON.parse(this.psCallRaw(id, name, ...args)); }

  /** encode_obs(version, atKanSelect) → { obs: Float32Array(1012*34), mask: Uint8Array(46) }（写し） */
  psEncode(id, version = 4, atKanSelect = false) {
    this._call(() => this.ex.mj_ps_encode(id, version, atKanSelect ? 1 : 0));
    const len = this.ex.mj_ps_obs_len(id);
    const obs = new Float32Array(this.memory.buffer, this.ex.mj_ps_obs_ptr(id), len).slice();
    const mask = new Uint8Array(this.memory.buffer, this.ex.mj_ps_mask_ptr(id), ACTIONS).slice();
    return { obs, mask };
  }

  /** encode_obs(4, false) の合法手。Uint8Array(46) */
  psMask(id) { return this.psEncode(id, 4, false).mask; }

  // ------------------------------------------------------------ ボット
  /**
   * libriichi.mjai.Bot と同じボット。既定は mortal.py の MORTAL_REVIEW_MODE=1 と同じ（quick eval なし）。
   * @param {number} seat 0〜3
   * @param {{reviewMode?: boolean}} opts reviewMode=false で mortal.py のふつうのモード（候補が 1 つの打牌は推論しない）
   */
  botNew(seat, { reviewMode = true } = {}) {
    const id = this._guard(() => this.ex.mj_bot_new(seat >>> 0, reviewMode ? 1 : 0));
    if (id < 0) throw new MjCoreError(this._out());
    this._botMode = this._botMode || new Map();
    this._botMode.set(id, reviewMode);
    return id;
  }

  botFree(id) {
    this._guard(() => this.ex.mj_bot_free(id));
    if (this._botMode) this._botMode.delete(id);
  }

  /** ボットが持っている PlayerState に問い合わせる（psCall と同じ名前） */
  botCall(id, name, ...args) {
    const [p, n] = this._put(JSON.stringify({ name, args }));
    return JSON.parse(this._call(() => this.ex.mj_bot_query(id, p, n)));
  }

  /**
   * 通知を 1 つ渡して返事をもらう（mortal.py の 1 行の入出力と同じ）。
   * 中は 3 段: 通知を当てて局面の数字を作る（同期）→ infer（非同期）→ 評価値から手を作る（同期）。
   * @param {number} id botNew の番号
   * @param {string|object} eventJson Mjai の通知（席から見える形。他人の牌は "?"）
   * @param {(obs: Float32Array, mask: Uint8Array, n: number) => Promise<Float32Array>} infer
   *        obs は n×1012×34、mask は n×46（0/1）。返すのは n×46 の評価値（合法でない所は -Infinity）
   * @returns {Promise<string>} 返事の JSON（何もできなければ NONE_REPLY）
   */
  async botReact(id, eventJson, infer) {
    const t0 = now();
    // mortal.py は 1 行の前後の空白を落とし、空の行は読み飛ばす（返事も出さない）。ここでは空なら MjCoreError
    if (typeof eventJson === "string") {
      eventJson = eventJson.trim();
      if (!eventJson) throw new MjCoreError("空の通知");
    }
    const [p, n0] = this._put(eventJson);
    const rc = this._guard(() => this.ex.mj_bot_begin(id, p, n0));
    if (rc === -1) throw new MjCoreError(this._out());
    if (rc === 0) {
      this.lastTimings = { encode_ms: now() - t0, infer_ms: 0, finish_ms: 0, n: 0 };
      // mortal.py: レビュー用モードは何もできない時も 1 行返す。ふつうのモードは何も出さない（ここでは null）
      const review = this._botMode ? this._botMode.get(id) !== false : true;
      return review ? NONE_REPLY : null;
    }
    if (rc === -2) {
      const s = this._out();
      this.lastTimings = { encode_ms: now() - t0, infer_ms: 0, finish_ms: 0, n: 0 };
      return s;
    }
    const n = rc;
    const obs = new Float32Array(n * this.obsSize);
    const mask = new Uint8Array(n * ACTIONS);
    for (let k = 0; k < n; k++) {
      obs.set(new Float32Array(this.memory.buffer, this.ex.mj_bot_obs_ptr(id, k), this.obsSize), k * this.obsSize);
      mask.set(new Uint8Array(this.memory.buffer, this.ex.mj_bot_mask_ptr(id, k), ACTIONS), k * ACTIONS);
    }
    const t1 = now();
    let q;
    try {
      q = await infer(obs, mask, n);
    } catch (e) {
      this._guard(() => this.ex.mj_bot_cancel(id));
      throw e;
    }
    const t2 = now();
    if (!q || q.length !== n * ACTIONS) {
      this._guard(() => this.ex.mj_bot_cancel(id));
      throw new MjCoreError(`infer が ${n * ACTIONS} 個ではなく ${q ? q.length : 0} 個を返した`);
    }
    const qp = this._guard(() => this.ex.mj_bot_q_ptr(id, n));
    new Float32Array(this.memory.buffer, qp, n * ACTIONS).set(q);
    const evalNs = Math.round((t2 - t1) * 1e6);
    const s = this._call(() => this.ex.mj_bot_finish(id, evalNs));
    this.lastTimings = { encode_ms: t1 - t0, infer_ms: t2 - t1, finish_ms: now() - t2, n };
    return s;
  }
}
