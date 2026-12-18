// check.html の本体。?suite=ps|bot|py で 1 つの確かめを動かし、結果を window.result に置く。
//   ps : 確かめ 1（PlayerState。check_ps.js）
//   bot: 確かめ 2（ボット＋ONNX。check_bot.js）。threads で onnxruntime-web のスレッド数
//   py : 確かめ 3（Pyodide の中で mjcoach の卓を動かす。py_check.py）
// ページはプロジェクトのフォルダの根から配る（mobile/tests/serve.py）。

import { loadMjCore, pyBridge } from "../web/mjcore.js";
import { createInfer } from "./mjinfer.js";   // Mortal のモデルの推論（アプリでは使わなくなった。この確かめだけ）
import { runPsCheck } from "./check_ps.js";
import { runBotCheck } from "./check_bot.js";

const ROOT = new URL("../../", location.href).href;
const q = new URLSearchParams(location.search);
const suite = q.get("suite") || "ps";
const threads = +(q.get("threads") || 4);
const logEl = document.getElementById("log");
logEl.textContent = "";
const log = (s) => { logEl.textContent += s + "\n"; console.log(s); };

function parseSeeds(s, dflt) {
  if (!s) return dflt;
  const out = [];
  for (const part of s.split(",")) {
    const [a, b] = part.split("-").map(Number);
    for (let x = a; x <= (b ?? a); x++) out.push(x);
  }
  return out;
}
const seeds = parseSeeds(q.get("seeds"), Array.from({ length: 20 }, (_, k) => 1000 + k));
const getJson = async (p) => {
  const r = await fetch(ROOT + p);
  if (!r.ok) throw new Error(`${r.status} ${p}`);
  return r.json();
};

const env = () => ({ ua: navigator.userAgent, isolated: self.crossOriginIsolated, cores: navigator.hardwareConcurrency });

async function main() {
  const t0 = performance.now();
  const core = await loadMjCore({ wasmUrl: ROOT + "mobile/web/mjcore.wasm" });
  const base = { suite, env: env(), mjcore: core.version, init_ms: +core.initMs.toFixed(1),
    selftest_exp: core.ex.mj_selftest_exp() };
  log(`mjcore ${JSON.stringify(core.version)} init ${core.initMs.toFixed(1)} ms, exp selftest ${base.selftest_exp}`);

  if (suite === "ps") {
    const r = await runPsCheck(core, getJson, { seeds, log });
    return { ...base, seeds, ...r, all_ok: r.all_ok && base.selftest_exp === 0, seconds: (performance.now() - t0) / 1000 };
  }

  if (suite === "bot") {
    const infer = await createInfer({ ortBase: ROOT + "_cache/mobile-spike/web/package/dist/",
      modelUrl: ROOT + "_cache/mobile-spike/web/mortal.onnx", threads });
    log(`onnxruntime-web ${JSON.stringify(infer.info)}`);
    const r = await runBotCheck(core, infer, getJson, { seeds, log });
    return { ...base, seeds, infer: infer.info, ...r, all_ok: r.all_ok && base.selftest_exp === 0,
      seconds: (performance.now() - t0) / 1000 };
  }

  if (suite === "py") {
    const { loadPyodide } = await import(ROOT + "_cache/mobile-spike/web/pyodide/pyodide.mjs");
    const t1 = performance.now();
    const py = await loadPyodide({ indexURL: ROOT + "_cache/mobile-spike/web/pyodide/" });
    const t2 = performance.now();
    py.registerJsModule("mjcore_js", pyBridge(core));
    const zip = await (await fetch(ROOT + "_cache/mjcore-check/pyapp.zip")).arrayBuffer();
    // 深めの所に置く（mjcoach/llm.py が PROJ.parents[1] を読むので、/app だと浅すぎて IndexError）
    const APP = "/srv/mj/app";
    py.unpackArchive(zip, "zip", { extractDir: APP });
    const exp = await (await fetch(ROOT + "_cache/mjcore-check/expected/py_expected.json")).text();
    py.FS.mkdirTree("/expected");
    py.FS.writeFile("/expected/py_expected.json", exp);
    py.runPython(`import sys; sys.path.insert(0, '${APP}')`);
    const t3 = performance.now();
    log("Pyodide ready; running py_check (this blocks the page for a few minutes)");
    const r = JSON.parse(py.runPython("import py_check; py_check.run_in_browser('/expected/py_expected.json')"));
    return { ...base, ...r, all_ok: r.all_ok && base.selftest_exp === 0,
      pyodide: { version: py.version, boot_ms: Math.round(t2 - t1), setup_ms: Math.round(t3 - t2) },
      seconds: (performance.now() - t0) / 1000 };
  }
  throw new Error("unknown suite " + suite);
}

main().then((r) => {
  window.result = r;
  log(JSON.stringify(r, null, 1));
}).catch((e) => {
  window.result = { suite, error: String((e && e.stack) || e) };
  log(window.result.error);
});
