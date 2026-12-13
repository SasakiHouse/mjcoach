"""スマホの右上のカード（#mini-coach）の操作を、指のタップで確かめる（確認用のサーバーだけを相手にする）。

決まり（利用者の指定、2026-12-13）:
  ・候補の所を押す → 2・3 番目の候補を出す／隠す（引き出しは開かない）。隠したかどうかは開き直しても覚えている
  ・▸（とその周り）を押す → 大きい欄（引き出し）を開く
  ・候補が出ていない時は、どこを押しても引き出しを開く

使い方:  確認用のサーバーを動かし、MJCOACH_PORT を入れてから  python scripts\\phone_mini_check.py
        横向き（874x402）と縦に持った時（402x874）の両方を見る。画像は _cache\\shots\\phone\\mini_*.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _guard import require_test_server  # noqa: E402

PROJ = Path(__file__).resolve().parents[1]
SHOTS = PROJ / "_cache" / "shots" / "phone"
URL = f"http://127.0.0.1:{os.environ.get('MJCOACH_PORT') or 8765}/"

STATE = """() => ({
  shown: [...document.querySelectorAll('#mini-coach ol.cands li')].filter(li => li.getClientRects().length).length,
  all: document.querySelectorAll('#mini-coach ol.cands li').length,
  open: document.documentElement.classList.contains('side-open'),
  fold: document.querySelector('#mini-coach').classList.contains('fold'),
  saved: localStorage.getItem('mj.miniFold'),
})"""


def open_view(page) -> None:
    page.evaluate("document.querySelector('#tabs button[data-tab=\"games\"]').click()")
    page.wait_for_selector(".game-item", state="attached")
    page.evaluate("document.querySelector('.game-item').click()")
    page.wait_for_selector("#v-kyoku option", state="attached")
    page.wait_for_timeout(300)
    page.select_option("#v-kyoku", "1")
    page.wait_for_timeout(400)
    page.evaluate("viewerGoto(95)")
    page.wait_for_timeout(400)
    page.evaluate("document.documentElement.classList.remove('side-open')")
    page.wait_for_timeout(300)


def run(browser, name: str, w: int, h: int, problems: list[str]) -> None:
    ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=2, is_mobile=True, has_touch=True)
    page = ctx.new_page()
    errors: list[str] = []
    page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.goto(URL)
    page.wait_for_function("document.querySelector('#conn').textContent === '接続済み'")
    page.wait_for_timeout(400)

    def want(label: str, **kw) -> None:
        st = page.evaluate(STATE)
        bad = {k: (st[k], v) for k, v in kw.items() if st[k] != v}
        if bad:
            problems.append(f"[{name}] {label}: {bad}（今の状態 {st}）")

    # 1. 候補が出ていない時（見直しの最初の局面。まだ誰も打っていない）は、どこを押しても引き出しが開く
    open_view(page)
    page.evaluate("viewerGoto(0)")
    page.wait_for_timeout(400)
    want("最初の局面", all=0, open=False)
    page.tap("#mini-coach .body")
    page.wait_for_timeout(350)
    want("候補なしでカードを押す", open=True)
    page.tap("#side-close")
    page.wait_for_timeout(350)

    # 2. 候補が出ている時
    page.evaluate("viewerGoto(95)")
    page.wait_for_timeout(400)
    want("見直しを開いた", shown=3, all=3, open=False, fold=False)
    page.screenshot(path=str(SHOTS / f"mini_{name}_1_all.png"))
    page.tap("#mini-coach ol.cands li:nth-child(2)")
    page.wait_for_timeout(250)
    want("2 番目の候補を押す（隠れる）", shown=1, open=False, fold=True, saved="1")
    page.screenshot(path=str(SHOTS / f"mini_{name}_2_fold.png"))
    page.tap("#mini-coach ol.cands li:nth-child(1)")
    page.wait_for_timeout(250)
    want("1 番目の候補を押す（出る）", shown=3, open=False, fold=False, saved="0")
    page.tap("#mini-coach .verdict .tag")
    page.wait_for_timeout(250)
    want("上の行（評価の札）を押す（隠れる）", shown=1, open=False, fold=True)

    # 3. ▸ とその周り
    page.tap("#mini-coach .more")
    page.wait_for_timeout(350)
    want("▸ を押す", open=True, fold=True)
    page.screenshot(path=str(SHOTS / f"mini_{name}_3_open.png"))
    page.tap("#side-close")
    page.wait_for_timeout(350)
    r = page.evaluate("(() => { const r = document.querySelector('#mini-coach .more').getBoundingClientRect();"
                      " return [r.left, r.top, r.width, r.height]; })()")
    # ▸ の少し外（画面の向きに関係なく、▸ の箱の角から 6px 外）
    page.touchscreen.tap(r[0] - 6, r[1] + r[3] + 6) if w > h else page.touchscreen.tap(r[0] - 6, r[1] - 6)
    page.wait_for_timeout(350)
    want("▸ の 6px 外を押す", open=True)
    page.tap("#side-close")
    page.wait_for_timeout(350)

    # 4. 開き直しても覚えている
    page.reload()
    page.wait_for_function("document.querySelector('#conn').textContent === '接続済み'")
    page.wait_for_timeout(400)
    open_view(page)
    want("開き直した後", shown=1, all=3, fold=True)
    page.tap("#mini-coach ol.cands li:nth-child(1)")
    page.wait_for_timeout(250)
    want("もう一度押す（出る）", shown=3, fold=False)

    if errors:
        problems.append(f"[{name}] ブラウザのエラー: {errors[:5]}")
    ctx.close()


def main() -> None:
    require_test_server()
    SHOTS.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        run(browser, "land", 874, 402, problems)
        run(browser, "port", 402, 874, problems)
        browser.close()
    if problems:
        print("問題:")
        for p in problems:
            print("  " + p)
        sys.exit(1)
    print("MINI CHECK OK（横向き・縦持ちとも: 候補で出す／隠す、▸ で引き出し、候補なしは引き出し、開き直しても覚えている）")


if __name__ == "__main__":
    main()
