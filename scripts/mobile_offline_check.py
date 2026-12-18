"""スマホ単体版（dist\\mobile）が「一度開けば、あとは電波が無くても使える」かを、本物のブラウザで確かめる。

使い方（プロジェクトのフォルダで。PowerShell なら先に . .\\scripts\\env.ps1）:
  python scripts\\build_mobile.py
  python scripts\\mobile_offline_check.py          # 約 4〜8 分
  オプション: --port 8790（8790〜8799。既定は空いている所）--headed（窓を出す）--skip-game（半荘を打たない）

やること（配るのは 127.0.0.1 だけ。窓なしの Edge、スマホの横向きの大きさ）:
  (1) 初めて開く: 読み込みが済み、サービスワーカーが全部のファイルを端末にしまい終わる（window.MJ_OFFLINE.state = ready）。
      しまった数 = sw.js の一覧の数。マニフェストとアイコンが読める。ホーム画面用のタグがある
  (2) 配るサーバーを止め、ブラウザも「オフライン」にしてから開き直す: 読み込みが済む。
      そのまま指のタップだけで半荘 1 回を最後まで打つ（scripts\\mobile_check.py の tap_game）。ブラウザのエラー 0
  (3) オフラインのまま開き直しても、牌譜が残っている
  (4) 新しい版が出た時: 中身を 1 つだけ変えた写し（_cache\\mobile-offline\\v2）を同じ場所で配り直す。
      変わったファイルだけ落とし直し、モデル（riichi-4p-2612.safetensors）などは前の版から写す。「新しい版があります」と出る。
      ページを全部閉じて開き直すと、新しい版に切り替わる
全部通れば終了コード 0。結果は _cache\\mobile-offline\\result.json。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mobile_check as mc  # noqa: E402  （TEMP と PC 側のデータの置き場所を _cache の中へ向ける）
import mobile_pwa  # noqa: E402

PROJ = mc.PROJ
WORK = PROJ / "_cache" / "mobile-offline"

SW_INFO_JS = """async () => {
  const keys = (await caches.keys()).filter(k => k.startsWith('mjcoach-'));
  const out = { caches: {}, controller: !!navigator.serviceWorker.controller, offline: window.MJ_OFFLINE || null,
                note: (document.querySelector('#offline-note') || {}).textContent || null,
                persisted: navigator.storage && navigator.storage.persisted ? await navigator.storage.persisted() : null };
  for (const k of keys) out.caches[k] = (await (await caches.open(k)).keys()).length;
  const est = navigator.storage && navigator.storage.estimate ? await navigator.storage.estimate() : null;
  out.usageMB = est ? Math.round(est.usage / 1048576 * 10) / 10 : null;
  return out;
}"""

HEAD_JS = """() => ({
  manifest: (document.querySelector('link[rel="manifest"]') || {}).href || null,
  touchIcon: (document.querySelector('link[rel="apple-touch-icon"]') || {}).href || null,
  capable: (document.querySelector('meta[name="apple-mobile-web-app-capable"]') || {}).content || null,
  viewport: (document.querySelector('meta[name="viewport"]') || {}).content || null,
})"""


def wait_offline_state(page, want: tuple[str, ...], timeout: float = 240.0) -> dict:
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        st = page.evaluate("window.MJ_OFFLINE || null")
        last = st
        if st and st.get("state") in want:
            st["seconds"] = round(time.time() - t0, 1)
            return st
        if st and st.get("state") in ("failed", "unsupported"):
            raise RuntimeError(f"オフラインの準備ができない: {st}")
        page.wait_for_timeout(100)
    raise RuntimeError(f"{timeout} 秒たっても {want} にならない（最後 {last}）")


def sw_files(dist: Path) -> tuple[str, dict]:
    text = (dist / "sw.js").read_text(encoding="utf-8")
    version = text.split('const VERSION = "', 1)[1].split('"', 1)[0]
    body = text.split("const FILES = ", 1)[1]
    files = json.loads(body[: body.index("};") + 1])
    return version, files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--skip-game", action="store_true")
    a = ap.parse_args()
    if a.port is not None and not 8790 <= a.port <= 8799:
        raise SystemExit("--port は 8790〜8799")
    dist = mc.DIST
    if not (dist / "sw.js").exists():
        raise SystemExit("dist\\mobile\\sw.js がありません。先に python scripts\\build_mobile.py")
    WORK.mkdir(parents=True, exist_ok=True)
    mc.SHOTS.mkdir(parents=True, exist_ok=True)
    version, files = sw_files(dist)
    problems: list[str] = []
    result: dict = {"version": version, "files": len(files)}

    from playwright.sync_api import sync_playwright

    srv = mc.Server(a.port)
    port = srv.port
    print(f"配るサーバー: http://127.0.0.1:{port}/（dist\\mobile、版 {version}、しまうファイル {len(files)} 個）", flush=True)
    with sync_playwright() as pw:
        br = mc.Browser(pw, port, a.headed)
        try:
            # ---------------------------------------------------------------- (1) 初めて開く
            page = br.new_page("1:first")
            t0 = time.time()
            page.goto(br.base)
            br.wait_ready(page)
            ready_s = round(time.time() - t0, 1)
            st = wait_offline_state(page, ("ready",))
            info = page.evaluate(SW_INFO_JS)
            head = page.evaluate(HEAD_JS)
            man = page.evaluate("async () => { const r = await fetch('manifest.webmanifest'); return r.ok ? await r.json() : null; }")
            icons_ok = page.evaluate("""async (names) => { const out = {}; for (const n of names) { const r = await fetch(n);
              out[n] = r.ok && (r.headers.get('content-type') || '').includes('png'); } return out; }""",
                                    ["icon-180.png", "icon-192.png", "icon-512.png", "icon-maskable-512.png"])
            cache_name = "mjcoach-" + version
            n_cached = info["caches"].get(cache_name)
            result["first"] = {"seconds_to_ready": ready_s, "seconds_to_offline_ready": round(time.time() - t0, 1),
                               "offline": st, "sw": info, "head": head, "manifest_name": man and man.get("name"),
                               "icons": icons_ok, "server_requests": len(srv.requests)}
            print(f"(1) 初めて開く: 読み込み {ready_s} 秒、オフラインの準備まで {result['first']['seconds_to_offline_ready']} 秒、"
                  f"しまった数 {n_cached}（一覧 {len(files)}＋1）、使っている容量 {info['usageMB']} MB、表示「{info['note']}」", flush=True)
            if n_cached != len(files) + 1:
                problems.append(f"(1) しまった数が合わない: {n_cached}（一覧は {len(files)}＋1）")
            if not (head["manifest"] and head["touchIcon"] and head["capable"] == "yes" and "viewport-fit=cover" in (head["viewport"] or "")):
                problems.append(f"(1) ホーム画面用のタグが足りない: {head}")
            if not man or man.get("orientation") != "landscape" or len(man.get("icons", [])) < 3:
                problems.append(f"(1) マニフェストが読めない／中身が足りない: {man}")
            if not all(icons_ok.values()):
                problems.append(f"(1) アイコンが読めない: {icons_ok}")
            page.screenshot(path=str(mc.SHOTS / "offline_1_first.png"))
            page.close()

            # ---------------------------------------------------------------- (2) サーバーを止めて、オフラインで開く
            srv.stop()
            br.ctx.set_offline(True)
            n_req = len(srv.requests)
            page = br.new_page("2:offline")
            t0 = time.time()
            page.goto(br.base)
            br.wait_ready(page)
            info2 = page.evaluate(SW_INFO_JS)
            result["offline"] = {"seconds_to_ready": round(time.time() - t0, 1), "controller": info2["controller"]}
            print(f"(2) サーバーを止めてオフラインで開き直す: 読み込み {result['offline']['seconds_to_ready']} 秒、"
                  f"サービスワーカーが受け持っている = {info2['controller']}", flush=True)
            if not info2["controller"]:
                problems.append("(2) オフラインで開いたページをサービスワーカーが受け持っていない")
            page.screenshot(path=str(mc.SHOTS / "offline_2_start.png"))
            if not a.skip_game:
                tap_problems: list[str] = []
                seen = mc.tap_game(br, page, tap_problems)
                result["offline"]["game"] = {k: v for k, v in seen.items() if not k.startswith("shot:")}
                print(f"    オフラインで半荘 1 回: {seen.get('seconds')} 秒、自分の番 {seen.get('turns')} 回、"
                      f"最後の結果の窓 {seen.get('final_result', 0)} 回、問題 {len(tap_problems)} 件", flush=True)
                problems += [f"(2) {p}" for p in tap_problems]
                if not seen.get("final_result"):
                    problems.append("(2) オフラインの半荘が最後まで行かなかった")
                page.screenshot(path=str(mc.SHOTS / "offline_2_game_end.png"))
                # ---------------------------------------------------------- (3) 開き直しても牌譜が残る
                page.reload()
                br.wait_ready(page)
                games = page.evaluate("apiGet('/api/games')")
                n_games = len(games.get("games", games) if isinstance(games, dict) else games)
                result["offline"]["games_after_reload"] = n_games
                print(f"(3) オフラインのまま開き直した後の牌譜の数: {n_games}", flush=True)
                if n_games < 1:
                    problems.append("(3) 開き直したら牌譜が無い")
            page.close()
            if len(srv.requests) != n_req:
                problems.append("(2) サーバーを止めた後に、サーバーへの読み込みがあった")

            # ---------------------------------------------------------------- (4) 新しい版
            v2 = WORK / "v2"
            if v2.exists():
                assert v2.resolve().parent == WORK.resolve(), v2
                shutil.rmtree(v2)
            shutil.copytree(dist, v2)
            with (v2 / "phone.css").open("a", encoding="utf-8", newline="\n") as f:
                f.write("\n/* mobile_offline_check: 新しい版の印 */\n")
            new_version, n_new = mobile_pwa.write_sw(v2)
            mc.DIST = v2
            srv2 = mc.Server(port)
            mc.DIST = dist
            br.ctx.set_offline(False)
            try:
                page = br.new_page("4:update")
                page.goto(br.base)
                br.wait_ready(page)
                st4 = wait_offline_state(page, ("update-ready",))
                info4 = page.evaluate(SW_INFO_JS)
                paths = [p for p, _ in srv2.requests]
                big = [p for p in paths if p.endswith((".onnx", ".safetensors", ".wasm", ".zip"))]
                result["update"] = {"new_version": new_version, "state": st4, "note": info4["note"], "requests": paths}
                print(f"(4) 新しい版 {new_version}: 落とし直した {st4.get('fetched')} 個・前の版から写した {st4.get('copied')} 個、"
                      f"サーバーへの読み込み {paths}、表示「{info4['note']}」", flush=True)
                if st4.get("fetched") != 1 or st4.get("copied") != n_new - 1:
                    problems.append(f"(4) 落とし直しの数が違う: {st4}（変えたのは 1 個、全部で {n_new} 個）")
                if big:
                    problems.append(f"(4) 大きいファイルを落とし直した: {big}")
                still_old = page.evaluate("async () => (await (await fetch('phone.css')).text()).includes('mobile_offline_check')")
                if still_old:
                    problems.append("(4) 開いているページの中身が、途中で新しい版に入れ替わった")
                page.close()
                page = br.new_page("4:switched")
                page.goto(br.base)
                br.wait_ready(page)
                st5 = wait_offline_state(page, ("ready",), 60)
                switched = page.evaluate("async () => (await (await fetch('phone.css')).text()).includes('mobile_offline_check')")
                info5 = page.evaluate(SW_INFO_JS)
                result["update"]["after_reopen"] = {"version": st5.get("version"), "new_content": switched, "caches": info5["caches"]}
                print(f"    閉じて開き直した後: 版 {st5.get('version')}、新しい中身 = {switched}、しまい場所 {info5['caches']}", flush=True)
                if st5.get("version") != new_version or not switched:
                    problems.append(f"(4) 開き直しても新しい版に切り替わらない: {st5}")
                if list(info5["caches"]) != ["mjcoach-" + new_version]:
                    problems.append(f"(4) 前の版のしまい場所が残っている: {info5['caches']}")
                page.close()
            finally:
                srv2.stop()
            errs = [e for e in br.errors if "net::ERR_INTERNET_DISCONNECTED" not in e]
            result["browser_errors"] = errs
            if errs:
                problems.append(f"ブラウザのエラー {len(errs)} 件: {errs[:5]}")
        finally:
            br.close()
            try:
                srv.stop()
            except Exception:  # noqa: BLE001  （(2) で止めてある）
                pass
    result["problems"] = problems
    (WORK / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    if problems:
        print("だめだった所:")
        for p in problems:
            print("  ", p)
        return 1
    print("OFFLINE CHECK PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
