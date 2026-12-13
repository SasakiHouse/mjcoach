"""見た目の確認: 保存した牌譜の局面を開いて、画面を撮る（卓の並び・大きさを直す時に使う）。

使い方:  先に  python -m mjcoach.server  を動かしておき、
        python scripts\\shot_view.py [局の番号=0] [何手目=90] [幅=1600] [高さ=900]
画像は _cache\\shots\\view_*.png。全員の手を見せた版と、演出（鳴き・和了）の途中の版も撮る。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PROJ = Path(__file__).resolve().parents[1]
SHOTS = PROJ / "_cache" / "shots"
URL = f"http://127.0.0.1:{os.environ.get('MJCOACH_PORT') or 8765}/"


def main() -> None:
    kyoku = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    step = int(sys.argv[2]) if len(sys.argv) > 2 else 90
    w = int(sys.argv[3]) if len(sys.argv) > 3 else 1600
    h = int(sys.argv[4]) if len(sys.argv) > 4 else 900
    SHOTS.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": w, "height": h})
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.goto(URL)
        page.wait_for_function("document.querySelector('#conn').textContent === '接続済み'")
        page.screenshot(path=str(SHOTS / "view_0_start.png"))
        page.click('#tabs button[data-tab="games"]')
        page.wait_for_selector(".game-item")
        page.locator(".game-item").first.click()
        page.wait_for_selector("#v-kyoku option", state="attached")
        page.wait_for_timeout(300)
        if kyoku:
            page.select_option("#v-kyoku", str(kyoku))
            page.wait_for_timeout(500)
        page.evaluate(f"viewerGoto({step})")
        page.wait_for_timeout(300)
        page.screenshot(path=str(SHOTS / "view_1_board.png"))
        page.check("#v-reveal")
        page.wait_for_timeout(700)
        page.evaluate(f"viewerGoto({step})")
        page.wait_for_timeout(300)
        page.screenshot(path=str(SHOTS / "view_2_reveal.png"))
        # 演出の途中（鳴きの文字と、和了の文字）
        page.evaluate("callFx(1, 'ポン', 'pon'); callFx(3, 'リーチ', 'reach')")
        page.wait_for_timeout(320)
        page.screenshot(path=str(SHOTS / "view_3_callfx.png"))
        page.wait_for_timeout(900)
        # 和了の文字は和了った人の席の前（ここでは対面のロンと上家のツモを同時に出してみる）
        page.evaluate("winFx('', 'flash', 600); winSeatFx(2, true, 2500); winSeatFx(3, false, 2500)")
        page.wait_for_timeout(700)
        page.screenshot(path=str(SHOTS / "view_4_winfx.png"))
        browser.close()
    print("撮った:", ", ".join(p.name for p in sorted(SHOTS.glob("view_*.png"))))
    if errors:
        print("ブラウザのエラー:")
        for e in errors[:20]:
            print("  ", e)
        sys.exit(1)
    print("ブラウザのエラーなし")


if __name__ == "__main__":
    main()
