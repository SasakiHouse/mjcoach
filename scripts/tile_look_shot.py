"""牌の見た目の案を撮る（見た目だけを差し替える CSS を入れて、PC とスマホの大きさで撮る）。

使い方:  確認用のサーバーを動かし、同じ窓で $env:MJCOACH_PORT を入れてから
        python scripts\\tile_look_shot.py <名前> [CSS のファイル ...] [--kyoku 1] [--step 95]
        CSS を付けなければ今の見た目のまま撮る。画像は _cache\\shots\\tile-look\\<名前>_*.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _guard import require_test_server  # noqa: E402

PROJ = Path(__file__).resolve().parents[1]
SHOTS = PROJ / "_cache" / "shots" / "tile-look"
URL = f"http://127.0.0.1:{os.environ.get('MJCOACH_PORT') or 8765}/"
SAFE_CSS = "html.phone { --sal: 59px !important; --sar: 59px !important; --sab: 21px !important; }"


def open_position(page, kyoku: int, step: int) -> None:
    page.goto(URL)
    page.wait_for_function("document.querySelector('#conn').textContent === '接続済み'")
    page.wait_for_timeout(300)
    page.evaluate("document.querySelector('#tabs button[data-tab=\"games\"]').click()")
    page.wait_for_selector(".game-item", state="attached")
    page.evaluate("document.querySelector('.game-item').click()")
    page.wait_for_selector("#v-kyoku option", state="attached")
    page.wait_for_timeout(300)
    if kyoku:
        page.select_option("#v-kyoku", str(kyoku))
        page.wait_for_timeout(500)
    page.evaluate(f"viewerGoto({step})")
    page.wait_for_timeout(400)


def main() -> None:
    require_test_server()
    args = sys.argv[1:]
    kyoku, step = 1, 95
    for key in ("--kyoku", "--step"):
        if key in args:
            i = args.index(key)
            val = int(args[i + 1])
            del args[i:i + 2]
            if key == "--kyoku":
                kyoku = val
            else:
                step = val
    name = args[0]
    css = "\n".join(Path(f).read_text(encoding="utf-8") for f in args[1:])
    SHOTS.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        # ---- PC
        ctx = browser.new_context(viewport={"width": 1600, "height": 900}, device_scale_factor=2)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        open_position(page, kyoku, step)
        if css:
            page.add_style_tag(content=css)
        page.wait_for_timeout(500)
        page.screenshot(path=str(SHOTS / f"{name}_pc_full.png"), clip={"x": 0, "y": 0, "width": 1200, "height": 900})
        page.screenshot(path=str(SHOTS / f"{name}_pc_hand.png"), clip={"x": 150, "y": 640, "width": 900, "height": 260})
        page.screenshot(path=str(SHOTS / f"{name}_pc_table.png"), clip={"x": 230, "y": 60, "width": 740, "height": 560})
        ctx.close()
        # ---- スマホ（横向き、iPhone 17 の大きさ）
        ctx = browser.new_context(viewport={"width": 874, "height": 402}, device_scale_factor=3, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        open_position(page, kyoku, step)
        page.add_style_tag(content=SAFE_CSS)
        if css:
            page.add_style_tag(content=css)
        page.evaluate("document.documentElement.classList.remove('side-open')")
        page.wait_for_timeout(600)
        page.screenshot(path=str(SHOTS / f"{name}_phone.png"))
        ctx.close()
        browser.close()
    if errors:
        print("ブラウザのエラー:")
        for e in errors[:20]:
            print("  ", e)
        sys.exit(1)
    print("撮った:", name)


if __name__ == "__main__":
    main()
