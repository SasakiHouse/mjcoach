"""mjcore（Mortal の libriichi を WebAssembly にした物）の突き合わせを、1 つのコマンドで全部流す。

使い方（プロジェクトのフォルダで、PowerShell なら先に . .\\scripts\\env.ps1）:
  python mobile\\tests\\run_checks.py                     # 3 つ全部（ps・bot・py）、自動対局 20 半荘
  python mobile\\tests\\run_checks.py --suites ps,py --seeds 1000-1004
  python mobile\\tests\\run_checks.py --build             # 先に mjcore.wasm を作り直す（mobile\\mjcore\\build.ps1）
  python mobile\\tests\\run_checks.py --regen             # 本物の答え（_cache\\mjcore-check\\expected）を作り直す
  オプション: --threads 4（bot の onnxruntime-web のスレッド数）--port 8783（8783〜8789）--headed（窓を出す）

やること:
  ps  確かめ 1: PlayerState の全部（ActionCandidate・getter・mask・局面の数字・validate_reaction）を本物と比べる
      （本物の答えは mobile\\tests\\gen_expected.py が作る）
  bot 確かめ 2: ボット＋ONNX が、Mortal 4 体の自動対局の記録（logs\\selfplay）と同じ手・同じ meta を返すか
  py  確かめ 3: Pyodide の中で mjcoach の卓（RandomAgent 4 人）を回し、PC の本物と同じ牌譜になるか・
      API の形が同じか・tests のテスト関数が通るか（本物の答えは mobile\\tests\\py_check.py --gen が作る）
ブラウザは窓なしの Edge（playwright）。サーバーは mobile\\tests\\serve.py（127.0.0.1、読むだけ）。
結果は画面に要約、全部は _cache\\mjcore-check\\results\\<suite>_<時刻>.json。全部通れば終了コード 0。
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJ = HERE.parents[1]
CHECK = PROJ / "_cache" / "mjcore-check"
EXPECTED = CHECK / "expected"
RESULTS = CHECK / "results"


def parse_seeds(s: str) -> list[int]:
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def run(cmd: list[str]) -> None:
    print(">", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=PROJ)
    if r.returncode != 0:
        raise SystemExit(f"failed ({r.returncode}): {' '.join(cmd)}")


def ensure_ps_expected(seeds: list[int], regen: bool) -> None:
    missing = [s for s in seeds if regen or not (EXPECTED / f"ps_{s}.json").exists()]
    if not missing:
        return
    # gen_expected.py は [数] [最初の種] で連続した種を作る
    lo, hi = min(missing), max(missing)
    run([sys.executable, str(HERE / "gen_expected.py"), str(hi - lo + 1), str(lo)])


def ensure_py_expected(regen: bool) -> None:
    if regen or not (EXPECTED / "py_expected.json").exists() or not (CHECK / "pyapp").exists():
        run([sys.executable, str(HERE / "py_check.py"), "--gen"])
    # Pyodide に入れる zip = pyapp（mahjong・mjcoach の写し・tests の写し・牌譜）＋ libriichi の代わり＋ py_check.py
    out = CHECK / "pyapp.zip"
    app = CHECK / "pyapp"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(app.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts and f.name != "py_check.py":
                z.write(f, f.relative_to(app).as_posix())
        for f in sorted((PROJ / "mobile" / "py" / "libriichi").glob("*.py")):
            z.write(f, "libriichi/" + f.name)
        z.write(HERE / "py_check.py", "py_check.py")
    print(f"pyapp.zip {out.stat().st_size // 1024} KB", flush=True)


def wait_port(port: int, timeout: float = 15.0) -> None:
    t = time.time()
    while time.time() - t < timeout:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise SystemExit(f"server did not start on {port}")


def summarize(suite: str, r: dict) -> str:
    if "error" in r:
        return f"[{suite}] ERROR {r['error'][:2000]}"
    if suite == "ps":
        keys = ["games", "records", "act", "kan", "cans_ok", "snap_ok", "mask_ok", "obs_ok", "kmask_ok", "kobs_ok",
                "probe_ok", "probes", "errors"]
        return f"[ps] all_ok={r['all_ok']} " + " ".join(f"{k}={r.get(k)}" for k in keys) + \
            f" mismatches={len(r.get('mismatches', []))} ms={r.get('ms')}"
    if suite == "bot":
        keys = ["games", "events", "bot_calls", "decisions", "same_action", "same_mask", "same_meta", "kan_select",
                "kan_same", "q_max_diff", "q_over_1e3", "missing", "unrecorded_replies", "near_ties"]
        return f"[bot] all_ok={r['all_ok']} " + " ".join(f"{k}={r.get(k)}" for k in keys) + \
            f" mismatches={len(r.get('mismatches', []))}\n  timings={json.dumps(r.get('timings'))}\n  infer={r.get('infer')}"
    if suite == "py":
        rg, ap = r.get("random", {}), r.get("api", {})
        tests = {k: (v["passed"], v["pc_passed"], len(v["failed"]), len(v["skipped"]), bool(v["import_error"]))
                 for k, v in r.get("tests", {}).items()}
        return (f"[py] all_ok={r['all_ok']} random games {rg.get('same')}/{rg.get('games')} same "
                f"(events {rg.get('events')}, seconds {rg.get('seconds')}, ms/event {rg.get('per_event_ms')}) "
                f"mismatches={rg.get('mismatches')}\n  profile={json.dumps(rg.get('profile'))}\n"
                f"  api lines {ap.get('same')}/{ap.get('lines')} same, errors_same={ap.get('errors_same')} "
                f"mismatches={ap.get('mismatches')} {ap.get('errors_diff', '')}\n"
                f"  tests (passed, pc_passed, failed, skipped, import_error)={tests}\n  pyodide={r.get('pyodide')}")
    return json.dumps(r)[:2000]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suites", default="ps,bot,py")
    ap.add_argument("--seeds", default="1000-1019")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--port", type=int, default=8783)
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--regen", action="store_true")
    ap.add_argument("--headed", action="store_true")
    a = ap.parse_args()
    if not 8783 <= a.port <= 8789:
        raise SystemExit("--port は 8783〜8789")

    # 一時ファイル（playwright のブラウザの使い捨てのプロファイルなど）はプロジェクトの _cache の中へ
    tmp = PROJ / "_cache" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ["TEMP"] = os.environ["TMP"] = str(tmp)

    suites = [s for s in a.suites.split(",") if s]
    seeds = parse_seeds(a.seeds)
    if a.build:
        run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PROJ / "mobile" / "mjcore" / "build.ps1")])
    if "ps" in suites:
        ensure_ps_expected(seeds, a.regen)
    if "py" in suites:
        ensure_py_expected(a.regen)

    from playwright.sync_api import sync_playwright

    RESULTS.mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    srv = subprocess.Popen([sys.executable, str(HERE / "serve.py"), str(a.port)], cwd=PROJ, creationflags=flags)
    print(f"server pid {srv.pid}", flush=True)
    ok_all = True
    try:
        wait_port(a.port)
        with sync_playwright() as p:
            b = p.chromium.launch(channel="msedge", headless=not a.headed)
            for suite in suites:
                page = b.new_page()
                page.on("console", lambda m: print("  [page]", m.text, flush=True) if "seed=" in m.text else None)
                t0 = time.time()
                url = f"http://127.0.0.1:{a.port}/mobile/tests/check.html?suite={suite}&seeds={a.seeds}&threads={a.threads}"
                page.goto(url)
                page.wait_for_function("window.result", timeout=3 * 3600 * 1000, polling=2000)
                r = page.evaluate("window.result")
                page.close()
                r["wall_seconds"] = round(time.time() - t0, 1)
                stamp = time.strftime("%Y%m%d_%H%M%S")
                (RESULTS / f"{suite}_{stamp}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1),
                                                               encoding="utf-8")
                print(summarize(suite, r), flush=True)
                print(f"  ({r['wall_seconds']} s, saved results\\{suite}_{stamp}.json)", flush=True)
                ok_all = ok_all and bool(r.get("all_ok"))
            b.close()
    finally:
        srv.kill()
        srv.wait()
    print("ALL OK" if ok_all else "NOT ALL OK", flush=True)
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
