"""便利ボタンの確認: 「ツモ切り」「鳴きなし」「自動和了」を入れると、牌をクリックしなくても局が終わること。

使い方:  先に  python -m mjcoach.server  を動かしておき、  python scripts\\ui_auto_check.py
本物のブラウザ（Edge、窓なし）で、ボタンだけ押して 1 局の終わりまで待つ。待ちの表示が出たかも見る。
"""
from __future__ import annotations

import os
import sys
import time

from playwright.sync_api import sync_playwright

from _guard import require_test_server

URL = f"http://127.0.0.1:{os.environ.get('MJCOACH_PORT') or 8765}/"


def main() -> None:
    require_test_server()   # 設定を書き換え、対局を牌譜に残すので、確認用のサーバーが相手の時だけ動く
    errors: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("dialog", lambda d: d.accept())
        page.goto(URL)
        page.wait_for_function("document.querySelector('#conn').textContent === '接続済み'")
        page.click('#tabs button[data-tab="settings"]')
        page.select_option("#set-speed", "0.15")
        page.click('#tabs button[data-tab="coach"]')
        page.evaluate("live.snapshot = null")
        if page.locator("#btn-start").is_visible():
            page.click("#btn-start")
        else:
            page.click("#btn-new")
        # 新しい対局の最初の局面が届くまで待つ（前の対局の表示が残っているうちに押さない）
        page.wait_for_function("live.phase === 'playing' && live.snapshot !== null && live.prompt !== null", timeout=90000)
        for name in ("tsumogiri", "nocall", "win"):
            page.click(f'#toggles button[data-auto="{name}"]')
        on = page.evaluate("Array.from(document.querySelectorAll('#toggles button.on')).length")
        assert on == 3, f"ボタンが入っていない（{on}）"

        t0 = time.time()
        manual = 0
        while time.time() - t0 < 240:
            if page.locator("#btn-next").is_visible():
                break
            if page.locator("#btn-review-ok").is_visible():
                page.click("#btn-review-ok")
                continue
            # 自動で返せない場面（リーチ後の暗槓の選択など）だけは、ここで手で進める
            stuck = page.evaluate("live.prompt && !autoAction(live.prompt) ? live.prompt.id : null")
            if stuck is not None:
                page.wait_for_timeout(700)
                if page.evaluate("live.prompt ? live.prompt.id : null") == stuck:
                    manual += 1
                    lg = page.evaluate("live.prompt.legal")
                    print("  手で進める場面:", {k: v for k, v in lg.items() if k not in ("tenpai", "riichi_discards") and v})
                    b = page.locator("#actions button", has_text="パス")
                    if b.count():
                        b.first.click()
                    else:
                        page.locator("#myseat .hand .tile.can").last.click()
            page.wait_for_timeout(100)
        else:
            print("時間切れ: 局が終わらなかった")
            sys.exit(1)
        kawa = page.evaluate("live.snapshot.players[live.snapshot.human].kawa.length")
        tg = page.evaluate("live.snapshot.players[live.snapshot.human].kawa.filter(k => k.tsumogiri).length")
        print(f"1 局が終わった（{time.time() - t0:.0f} 秒）。自分の打牌 {kawa} 回のうちツモ切り {tg} 回、手で進めた回数 {manual}")
        assert kawa == 0 or tg >= kawa - manual, "ツモ切りになっていない打牌がある"

        # 次の局が始まったら、3 つのボタンは全部解除されていること（局ごとに入れ直す）
        still = page.evaluate("Array.from(document.querySelectorAll('#toggles button.on')).length")
        assert still == 3, f"局が終わる前にボタンが外れている（{still}）"
        first = page.evaluate("live.snapshot.name")
        page.click("#btn-next")
        page.wait_for_function("(name) => live.phase === 'game_end' || "
                               "(live.phase === 'playing' && live.snapshot && live.snapshot.name !== name)",
                               arg=first, timeout=90000)
        if page.evaluate("live.phase") == "game_end":
            print("半荘が 1 局で終わったので、次の局での解除は確かめていない")
        else:
            left =page.evaluate("[auto.win, auto.nocall, auto.tsumogiri, document.querySelectorAll('#toggles button.on').length]")
            print(f"次の局（{page.evaluate('live.snapshot.name')}）が始まった時のボタン: 自動和了 {left[0]}、鳴きなし {left[1]}、ツモ切り {left[2]}、点いているボタン {left[3]}")
            assert left == [False, False, False, 0], "局が変わってもボタンが解除されていない"
        browser.close()
    if errors:
        print("ブラウザのエラー:", errors[:5])
        sys.exit(1)
    print("便利ボタンの確認は通りました。")


if __name__ == "__main__":
    main()
