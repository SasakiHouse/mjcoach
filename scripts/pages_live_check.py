"""GitHub Pages に置いたスマホ版が、手元で作って確かめた物と同じで、ちゃんと動くかを確かめる。

使い方: python scripts\\pages_live_check.py [--url https://…/] [--skip-game] [--webkit] [--headed]

やること（読むだけ。置いてある物は変えない）:
  (1) 置いてある sw.js の版が、手元の dist\\mobile\\sw.js と同じか
  (2) 一覧（FILES）の全部のファイルを落として、中身の印（SHA-256 の先頭）が手元の一覧と同じか（1 バイトも違わないか）
  (3) 窓なしの Edge（スマホの横向きの大きさ）で開く → 準備完了 → オフラインの準備ができる → しまった数が合う
  (4) 電波を切って開き直す → 指のタップだけで半荘 1 回（--skip-game で省く）
  (5) --webkit: iPhone と同じ描き方のブラウザ（WebKit）でも開いて、準備完了になるか（半荘は打たない）
全部通れば「LIVE CHECK PASSED」。
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mobile_check as mc  # noqa: E402
import mobile_offline_check as moc  # noqa: E402
import publish_pages  # noqa: E402


class LiveBrowser(mc.Browser):
    def __init__(self, pw, url: str, headed: bool) -> None:
        super().__init__(pw, 0, headed)
        self.base = url


def get(url: str) -> tuple[bytes, dict]:
    req = urllib.request.Request(url, headers={"User-Agent": "pages-live-check", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read(), dict(r.headers)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=publish_pages.PAGE_URL)
    ap.add_argument("--skip-game", action="store_true")
    ap.add_argument("--webkit", action="store_true")
    ap.add_argument("--headed", action="store_true")
    a = ap.parse_args()
    url = a.url if a.url.endswith("/") else a.url + "/"
    problems: list[str] = []
    version, files = moc.sw_files(mc.DIST)

    # ---------------------------------------------------------------- (1) 版
    sw, head = get(url + "sw.js")
    live_version = sw.decode("utf-8").split('const VERSION = "', 1)[1].split('"', 1)[0]
    print(f"(1) 置いてある版 {live_version}／手元の版 {version}（サーバー: {head.get('Server')}、Cache-Control: {head.get('Cache-Control')}）", flush=True)
    if live_version != version:
        problems.append(f"(1) 版が違う: 置いてあるのは {live_version}、手元は {version}")
    if sw != (mc.DIST / "sw.js").read_bytes():
        problems.append("(1) sw.js の中身が手元と違う")

    # ---------------------------------------------------------------- (2) 全部のファイルの中身
    t0 = time.time()

    def one(name: str) -> tuple[str, str, int, str]:
        data, h = get(url + urllib.parse.quote(name))
        return name, hashlib.sha256(data).hexdigest()[:16], len(data), h.get("Content-Type", "")

    with ThreadPoolExecutor(6) as ex:
        got = list(ex.map(one, sorted(files)))
    diff = [n for n, mark, _, _ in got if mark != files[n]]
    total = sum(size for _, _, size, _ in got)
    types = {n: ct for n, _, _, ct in got if n.endswith((".wasm", ".js", ".webmanifest", ".onnx"))}
    wasm_bad = [n for n, ct in types.items() if n.endswith(".wasm") and "application/wasm" not in ct]
    js_bad = [n for n, ct in types.items() if n.endswith(".js") and "javascript" not in ct]
    print(f"(2) {len(got)} 個・{total / 1048576:.1f} MB を落として比べた（{time.time() - t0:.0f} 秒）: 違う物 {diff or 'なし'}、"
          f"wasm の種類が違う物 {wasm_bad or 'なし'}、js の種類が違う物 {js_bad or 'なし'}", flush=True)
    if diff:
        problems.append(f"(2) 中身が手元と違う: {diff}")
    if wasm_bad or js_bad:
        problems.append(f"(2) 返ってくる種類（Content-Type）が合わない: {wasm_bad + js_bad}")

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        br = LiveBrowser(pw, url, a.headed)
        try:
            # ------------------------------------------------------------ (3) 開く
            page = br.new_page("3:first")
            t0 = time.time()
            page.goto(url)
            br.wait_ready(page, 600)
            ready_s = round(time.time() - t0, 1)
            st = moc.wait_offline_state(page, ("ready",), 600)
            info = page.evaluate(moc.SW_INFO_JS)
            n_cached = info["caches"].get("mjcoach-" + version)
            print(f"(3) 開く: 準備完了まで {ready_s} 秒、オフラインの準備まで {round(time.time() - t0, 1)} 秒、しまった数 {n_cached}"
                  f"（一覧 {len(files)}＋1）、表示「{info['note']}」、URL {page.url}", flush=True)
            if n_cached != len(files) + 1:
                problems.append(f"(3) しまった数が合わない: {n_cached}")
            if st.get("version") != version:
                problems.append(f"(3) 動いている版が違う: {st}")
            page.screenshot(path=str(mc.SHOTS / "live_3_first.png"))
            page.close()
            # ------------------------------------------------------------ (4) 電波を切って半荘
            br.ctx.set_offline(True)
            page = br.new_page("4:offline")
            t0 = time.time()
            page.goto(url)
            br.wait_ready(page)
            info2 = page.evaluate(moc.SW_INFO_JS)
            print(f"(4) 電波を切って開き直す: 準備完了まで {round(time.time() - t0, 1)} 秒、サービスワーカーが受け持っている = {info2['controller']}", flush=True)
            if not info2["controller"]:
                problems.append("(4) オフラインで開いたページをサービスワーカーが受け持っていない")
            if not a.skip_game:
                tap_problems: list[str] = []
                seen = mc.tap_game(br, page, tap_problems)
                print(f"    オフラインで半荘 1 回: {seen.get('seconds')} 秒、自分の番 {seen.get('turns')} 回、"
                      f"最後の結果の窓 {seen.get('final_result', 0)} 回、問題 {len(tap_problems)} 件", flush=True)
                problems += [f"(4) {p}" for p in tap_problems]
                if not seen.get("final_result"):
                    problems.append("(4) オフラインの半荘が最後まで行かなかった")
                page.screenshot(path=str(mc.SHOTS / "live_4_game_end.png"))
            page.close()
            errs = [e for e in br.errors if "net::ERR_INTERNET_DISCONNECTED" not in e]
            if errs:
                problems.append(f"ブラウザのエラー {len(errs)} 件: {errs[:5]}")
        finally:
            br.close()

        # ---------------------------------------------------------------- (5) WebKit
        if a.webkit:
            errs: list[str] = []
            b = pw.webkit.launch(headless=not a.headed)
            try:
                ctx = b.new_context(viewport={"width": mc.W, "height": mc.H}, device_scale_factor=3, is_mobile=True, has_touch=True)
                page = ctx.new_page()
                page.on("pageerror", lambda e: errs.append(f"pageerror: {e}"))
                page.on("console", lambda m: errs.append(f"console.error: {m.text}") if m.type == "error" else None)
                t0 = time.time()
                page.goto(url)
                state = "?"
                while time.time() - t0 < 600:
                    state = page.evaluate("document.querySelector('#conn').textContent")
                    if state == "準備完了" or "失敗" in state:
                        break
                    page.wait_for_timeout(200)
                note = page.evaluate("(document.querySelector('#start-note') || {}).textContent || ''")
                print(f"(5) WebKit: {round(time.time() - t0, 1)} 秒で「{state}」 {note[:80]}／エラー {errs[:3] or 'なし'}", flush=True)
                page.screenshot(path=str(mc.SHOTS / "live_5_webkit.png"))
                if state != "準備完了":
                    problems.append(f"(5) WebKit で準備完了にならない: {state} {note[:120]} {errs[:3]}")
            finally:
                b.close()

    if problems:
        print("だめだった所:")
        for p in problems:
            print("  ", p)
        return 1
    print("LIVE CHECK PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
