// mjinfer.js — Mortal のモデル（ONNX）を onnxruntime-web で動かす。アプリは Miai（mobile/web/mjmiai.js）に変えたので、
// 今は mobile/tests の確かめ 2（mjcore.wasm のボットが Mortal と同じ手を返すか）だけが使う。
//
//
// 使い方:
//   import { createInfer } from "./mjinfer.js";
//   const infer = await createInfer({ ortBase: "/ort/dist/", modelUrl: "/models/mortal.onnx", threads: 4 });
//   const reply = await core.botReact(bot, eventJson, infer);
//
// モデルは _cache/mobile-spike/export_onnx.py で作った物:
//   入力 obs  float32 [n, 1012, 34] / mask bool [n, 46]、出力 q float32 [n, 46]
//   （DQN の中で合法でない所は -Infinity になっている。PyTorch との差は合法手で 1e-5 程度）
//
// 罠:
// - ortBase（onnxruntime-web の dist フォルダ）は絶対 URL にする。相対だと wasm が読めなかった（ここで絶対にする）。
// - スレッド（threads > 1）を使うには、ページが crossOriginIsolated（COOP/COEP のヘッダー）であること。
//   そうでなければ onnxruntime-web は黙って 1 スレッドになる。スマホでは HTTPS も要る。
// - ort.env.wasm.numThreads などは最初のセッションを作る前にしか効かない。1 ページで createInfer は 1 回にする。
// - infer は中で 1 つずつ順に流す（同時に呼ばれても、前の計算が終わってから次を流す）。

const ROWS = 1012;
const COLS = 34;
const ACTIONS = 46;

const absolute = (u) => new URL(u, globalThis.location ? globalThis.location.href : undefined).href;

/**
 * @param {{ortBase: string, modelUrl: string|URL, modelBytes?: ArrayBuffer, threads?: number,
 *          executionProviders?: string[], ortModule?: string, wasmPaths?: {mjs?: string, wasm?: string}}} opts
 *   ortBase: onnxruntime-web の dist フォルダの URL（末尾の / はあってもなくてもよい）
 *   ortModule: dist の中で読む ES モジュールの名前（既定 ort.wasm.min.mjs。GPU を試すなら ort.webgpu.min.mjs）
 *   wasmPaths: onnxruntime-web が読む 2 つ（ort-wasm-simd-threaded の .mjs と .wasm）の URL を名前まで指定する時
 *              （配る形で .mjs を .js に名前を変えた時。scripts/build_mobile.py）。無ければ ortBase のフォルダの元の名前
 *   wasmBinary: ort-wasm-simd-threaded.wasm の中身（先に落としておいた物）。無ければセッションを作る時に落とす
 *              （モデルを落とし終わってから落とし始めるので、並べて落としたい時に渡す）
 * @returns {Promise<((obs: Float32Array, mask: Uint8Array, n: number) => Promise<Float32Array>) & {session: any, ort: any, info: object}>}
 */
export async function createInfer({ ortBase, modelUrl, modelBytes, threads = 1, executionProviders = ["wasm"],
  ortModule = "ort.wasm.min.mjs", wasmPaths, wasmBinary } = {}) {
  let base = absolute(ortBase);
  if (!base.endsWith("/")) base += "/";
  const ort = await import(base + ortModule);
  ort.env.wasm.wasmPaths = wasmPaths
    ? Object.fromEntries(Object.entries(wasmPaths).map(([k, v]) => [k, absolute(v)]))
    : base;
  if (wasmBinary) ort.env.wasm.wasmBinary = wasmBinary;
  ort.env.wasm.numThreads = threads;

  const model = modelBytes || await (async () => {
    const res = await fetch(absolute(modelUrl));
    if (!res.ok) throw new Error(`モデルを読めない: ${res.status} ${modelUrl}`);
    return res.arrayBuffer();
  })();
  const t0 = performance.now();
  const session = await ort.InferenceSession.create(model, { executionProviders, graphOptimizationLevel: "all" });
  const createMs = performance.now() - t0;
  if (wasmBinary) ort.env.wasm.wasmBinary = undefined;   // もう要らない（スマホのメモリのため、持ち続けない）

  async function run(obs, mask, n) {
    if (obs.length !== n * ROWS * COLS) throw new Error(`obs の長さが ${obs.length}（${n * ROWS * COLS} のはず）`);
    if (mask.length !== n * ACTIONS) throw new Error(`mask の長さが ${mask.length}（${n * ACTIONS} のはず）`);
    const feeds = {
      obs: new ort.Tensor("float32", obs, [n, ROWS, COLS]),
      mask: new ort.Tensor("bool", mask, [n, ACTIONS]),
    };
    const out = await session.run(feeds);
    const q = out.q;
    const data = q.data instanceof Float32Array ? q.data : Float32Array.from(q.data);
    if (typeof q.dispose === "function") {
      const copy = data.slice();
      q.dispose();
      return copy;
    }
    return data;
  }

  // 順に流す（ORT のセッションは同時に run しない方がよい）
  let chain = Promise.resolve();
  const infer = (obs, mask, n) => {
    const p = chain.then(() => run(obs, mask, n));
    chain = p.catch(() => {});
    return p;
  };
  infer.session = session;
  infer.ort = ort;
  infer.info = {
    threads, executionProviders, createMs,
    isolated: !!globalThis.crossOriginIsolated,
    ortVersion: ort.env && ort.env.versions ? ort.env.versions.web || ort.env.versions.common : undefined,
  };
  return infer;
}
