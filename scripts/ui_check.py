"""画面の通し確認: 本物のブラウザ（Edge、窓なし）を開いて、実際にクリックして半荘を打つ。

使い方:  先に  python -m mjcoach.server  を動かしておき、
        python scripts\\ui_check.py [最大の局数=2] [乱数の種=1] [打ち方: random / follow]

  random: でたらめ寄りに打つ（指摘がたくさん出る）
  follow: ヒントを出して、8 割は Mortal の推奨どおりに打つ（リーチ・鳴き・和了の操作まで通る）
  call:   follow と同じだが、チー・ポン・カンができる時は必ず鳴く（副露の並びを見る）

要所で画面を撮って _cache\\shots\\ に置く（卓・鳴きの選択・リーチ・指摘・局の終わりの間・局の結果・牌譜の見直し）。
描き直すたびに自分の手の 1 枚目の左端を記録し、ツモ・鳴きで動いたら失敗にする。
"""
from __future__ import annotations

import os
import random
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from _guard import require_test_server

PROJ = Path(__file__).resolve().parents[1]
SHOTS = PROJ / "_cache" / "shots"
# サーバーと同じ環境変数 MJCOACH_PORT を読む（確認用のサーバー scripts\test_server.ps1 は 8771）
URL = f"http://127.0.0.1:{os.environ.get('MJCOACH_PORT') or 8765}/"
HAND = '.seat[data-pos="0"] .hand .tile.can'

# 画面が描き直すたびに、自分の手の 1 枚目の左端を記録する（牌の動きは終わらせてから測る）
HAND_LOG_JS = """() => {
  window.__handLog = [];
  const orig = window.render;
  window.render = function () {
    const ev = animEv;
    orig();
    const s = cur();
    if (!s || viewing) return;
    const me = s.players[s.human];
    const t = document.querySelector('#myseat .hand .tile');
    if (!t || !me || !me.tiles) return;
    document.querySelectorAll('#myseat .tile, #myseat .hand').forEach((n) => n.getAnimations().forEach((a) => {
      const e = a.effect && a.effect.getComputedTiming().endTime; if (isFinite(e)) a.finish(); }));
    window.__handLog.push({k: s.name, ev: ev ? ev.type : null, mine: !!ev && ev.actor === s.human, n: me.tiles.length,
                           tsumo: !!me.tsumo, melds: me.melds.length, left: t.getBoundingClientRect().left});
  };
}"""


def main() -> None:
    require_test_server()   # 設定を書き換え、対局を牌譜に残すので、確認用のサーバーが相手の時だけ動く
    max_kyoku = int(sys.argv[1]) if len(sys.argv) > 1 else 2
    rng = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
    # call: follow と同じだが、チー・ポン・カンができる時は必ず鳴く（副露の並びと手牌の位置を見るため）
    callmode = len(sys.argv) > 3 and sys.argv[3] == "call"
    follow = len(sys.argv) > 3 and sys.argv[3] in ("follow", "call")
    SHOTS.mkdir(parents=True, exist_ok=True)
    for old in SHOTS.glob("[0-9][0-9]*.png"):   # このスクリプトが撮る番号つきの画像だけ消す
        old.unlink()
    taken: set[str] = set()
    errors: list[str] = []
    did: dict[str, int] = {}

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("dialog", lambda d: d.accept())

        def shot(name: str, once: bool = True) -> None:
            if once and name in taken:
                return
            taken.add(name)
            page.screenshot(path=str(SHOTS / f"{name}.png"))

        def count(key: str) -> None:
            did[key] = did.get(key, 0) + 1

        def click_button(label: str) -> bool:
            b = page.locator("#actions button", has_text=label)
            if b.count():
                b.first.click()
                count(label)
                return True
            return False

        page.goto(URL)
        page.wait_for_selector("#btn-start", state="attached")
        page.wait_for_function("document.querySelector('#conn').textContent === '接続済み'")
        # 描くたびに、自分の手の 1 枚目の左端を記録する（ツモ・鳴きで手牌が横に動かないかを、実際の対局で見る）
        page.evaluate(HAND_LOG_JS)
        shot("01_start")

        page.click('#tabs button[data-tab="settings"]')
        page.select_option("#set-speed", "0.15")
        page.check('input[name="mode"][value="instant"]')
        page.check("#set-pause")
        if follow:
            page.check("#set-hint")
        else:
            page.uncheck("#set-hint")
        shot("02_settings")
        page.click('#tabs button[data-tab="coach"]')

        page.evaluate("live.snapshot = null")
        if page.locator("#btn-start").is_visible():
            page.click("#btn-start")
        else:
            page.click("#btn-new")   # 前の対局の結果が出たままの時
        page.wait_for_function("live.phase === 'playing' && live.snapshot !== null", timeout=90000)
        page.wait_for_selector('.seat[data-pos="0"] .hand .tile', timeout=60000)
        page.wait_for_timeout(500)
        shot("03_first_hand")

        kyoku_done = 0
        clicks = 0
        pauses: list[float] = []
        pause_t0 = None
        t0 = time.time()
        while time.time() - t0 < 1500:
            # 局の終わりの間（結果の窓が開く前）: 和了の文字を撮り、窓が開くまでの長さを測る
            # （「次へ」を押した後も次の配牌までは phase が kyoku_end のままなので、waiting も見る）
            if pause_t0 is None and page.evaluate("live.phase === 'kyoku_end' && live.waiting === 'kyoku' && !modalOpen"):
                pause_t0 = time.time()
                page.wait_for_timeout(700)
                if not page.evaluate("modalOpen"):
                    shot(f"07a_kyoku_end_pause_{kyoku_done + 1}", once=False)
                continue
            if pause_t0 is not None and page.evaluate("modalOpen"):
                pauses.append(time.time() - pause_t0)
                pause_t0 = None
            if page.evaluate("live.lastReview && live.lastReview.same && !live.waiting"):
                shot("06b_review_same")
            if page.locator("#btn-next").is_visible():
                page.wait_for_timeout(1300)   # 演出と、結果の表示の出だしが終わるのを待つ
                assert page.evaluate("document.querySelector('#stage').scrollTop") == 0, "卓がスクロールしている"
                shot(f"07_kyoku_end_{kyoku_done + 1}", once=False)
                kyoku_done += 1
                if kyoku_done >= max_kyoku:
                    break
                page.click("#btn-next")
                continue
            if page.locator("#modal").is_visible() and page.locator("#modal-box h2").inner_text() == "半荘の結果":
                shot("08_game_end")
                break
            if page.locator("#btn-review-ok").is_visible():
                shot("06_review_bad")
                page.click("#btn-review-ok")
                continue
            hint = page.evaluate("live.prompt ? (live.prompt.hint ? live.prompt.hint.best : {kind: 'none'}) : null")
            if hint is None:
                page.wait_for_timeout(50)
                continue
            n_btn = page.locator("#actions button").count()
            n_can = page.locator(HAND).count()
            if n_btn and not n_can:
                shot("05_call_prompt")
            elif n_btn:
                shot("05b_turn_with_buttons")
            if hint["kind"] != "none":
                shot("04b_hint")

            obey = follow and hint["kind"] != "none" and rng.random() < 0.8
            try:
                if click_button("ツモ") or click_button("ロン"):
                    pass
                elif callmode and (click_button("カン") or click_button("ポン") or click_button("チー")):
                    shot("05d_after_call_click")
                elif obey and hint["kind"] == "reach":
                    click_button("リーチ")
                    page.wait_for_timeout(120)
                    shot("05c_riichi_select")
                    page.locator(HAND).first.click(timeout=2000)
                elif obey and hint["kind"] in ("chi", "pon", "kan"):
                    click_button({"chi": "チー", "pon": "ポン", "kan": "カン"}[hint["kind"]])
                elif obey and hint["kind"] == "pass":
                    click_button("パス")
                elif obey and hint["kind"] == "ryukyoku":
                    click_button("九種九牌")
                elif obey and hint["kind"] == "dahai":
                    page.locator(f'{HAND}[data-pai="{hint["tiles"][0]}"]').last.click(timeout=2000)
                    count("推奨どおりの打牌")
                elif n_can:
                    # でたらめ寄り。半分はツモ切り（一番右）
                    idx = n_can - 1 if rng.random() < 0.5 else rng.randrange(n_can)
                    page.locator(HAND).nth(idx).click(timeout=2000)
                    count("でたらめの打牌")
                elif n_btn:
                    if rng.random() < 0.34 and not page.locator("#actions button", has_text="パス").count() == n_btn:
                        page.locator("#actions button").first.click()
                        count("でたらめの鳴き")
                    else:
                        click_button("パス")
            except Exception:
                page.wait_for_timeout(50)   # 画面が先に進んでいた。次の周で取り直す
                continue
            clicks += 1
            if clicks == 30:
                shot("04_midgame")
            page.wait_for_function("live.prompt === null", timeout=5000)

        # 実際の対局での手牌の位置（ツモ・鳴きの前後）
        hand_log = page.evaluate("window.__handLog || []")
        shot_melds = max((x["melds"] for x in hand_log), default=0)

        # 牌譜の見直し（保存した牌譜があれば）
        page.click('#tabs button[data-tab="games"]')
        page.wait_for_timeout(600)
        shot("09_games_list")
        items = page.locator(".game-item")
        if items.count():
            items.nth(0).click()
            page.wait_for_selector("#v-kyoku option", state="attached")
            page.wait_for_timeout(400)
            page.click("#v-next-mine")
            page.click("#v-next-mine")
            page.wait_for_timeout(300)
            shot("10_viewer")
            left = page.evaluate("viewing.s.tiles_left")
            kawa = page.evaluate("viewing.s.players.reduce((n, p) => n + p.kawa.length, 0)")
            assert left + kawa <= 70 and kawa <= 8, f"見直しの局面がおかしい（残り {left} 枚なのに河が {kawa} 枚）"
            page.check("#v-reveal")
            page.wait_for_timeout(600)
            for _ in range(25):
                page.click("#v-next")
            page.wait_for_timeout(300)
            shot("11_viewer_reveal")
            page.click("#banner")
        browser.close()

    print(f"クリック {clicks} 回、終わった局 {kyoku_done}、やったこと {did}")
    print(f"撮った画面 {sorted(taken)}")
    if pauses:
        print(f"局の終わりの間（結果の窓が開くまで、おおよそ）: {', '.join(f'{p:.2f}' for p in pauses)} 秒")
    lefts = [x["left"] for x in hand_log]
    if lefts:
        mine = [x for x in hand_log if x["mine"]]
        n_tsumo = sum(1 for x in mine if x["ev"] == "tsumo")
        n_call = sum(1 for x in mine if x["ev"] in ("chi", "pon", "daiminkan", "ankan", "kakan"))
        print(f"自分の手の 1 枚目の左端: {min(lefts):.2f}〜{max(lefts):.2f}px（描き直し {len(lefts)} 回、"
              f"自分のツモ {n_tsumo} 回・自分の鳴き {n_call} 回、副露は最大 {shot_melds} つ）")
        if max(lefts) - min(lefts) > 0.5:
            moved = [x for x in hand_log if abs(x["left"] - lefts[0]) > 0.5][:5]
            errors.append(f"手牌の左端が動いた: {moved}")
    if errors:
        print("ブラウザのエラー:")
        for e in errors[:20]:
            print("  ", e)
        sys.exit(1)
    print("ブラウザのエラーなし")


if __name__ == "__main__":
    main()
