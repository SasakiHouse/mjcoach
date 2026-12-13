"""スマホの画面で、1 回目のタップで選んだ手牌が、相手の打牌や自分のツモで勝手に下がらない事を確かめる。

使い方:  確認用のサーバー（scripts\\test_server.ps1）を動かし、同じ窓で $env:MJCOACH_PORT = '8771' を入れてから
        python scripts\\phone_sel_check.py [通す回数=3]        （PHONE_PORTRAIT=1 で縦持ち）
確かめること（1 回の流れ）:
  1. 自分が切った直後（相手の番の間）に、手牌を 1 回押して選ぶ
  1b. そのまま同じ牌をもう 1 回押すと、選んだのが外れる（自分の番ではないので何も切られない）。もう 1 回押して選び直す
  2. 相手が牌を捨てても（画面が描き直されても）、同じ牌が選ばれたまま。鳴くか聞かれて「パス」を押しても選ばれたまま
  3. 自分の番になっても（ツモしても）選ばれたままで、その牌をもう 1 回押すだけで切れる
  4. 切った後は、何も選ばれていない
  ＋ 2 と 3 の間じゅう、選んだ牌の高さを毎コマ見て、動いていない事（相手が捨てるたびに「下から上がり直す」と揺れて見える）
最後に: 卓（手牌の外）を押すと、選んだのが取り消される
画像は _cache\\shots\\phone\\sel_*.png。最後に SEL CHECK OK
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
PORTRAIT = os.environ.get("PHONE_PORTRAIT") == "1"
W, H = (402, 874) if PORTRAIT else (874, 402)
TAG = "p" if PORTRAIT else "l"

STATE_JS = """() => {
  const q = (s) => document.querySelector(s);
  const hand = [...document.querySelectorAll('#myseat .hand .tile')];
  const sel = hand.findIndex((t) => t.classList.contains('sel'));
  const myRiver = [...document.querySelectorAll('.pseat[data-pos="0"] .river .tile')];
  return {
    hand: hand.map((t) => t.dataset.pai || ''),
    tsumo: hand.findIndex((t) => t.classList.contains('tsumo')),
    can: hand.map((t, i) => t.classList.contains('can') ? i : -1).filter((i) => i >= 0),
    sel, selPai: sel >= 0 ? hand[sel].dataset.pai : null,
    lifted: sel >= 0 ? getComputedStyle(hand[sel]).transform !== 'none' : false,
    same: document.querySelectorAll('#plane .tile.same').length,
    others: document.querySelectorAll('.pseat:not([data-pos="0"]) .river .tile').length,
    mine: myRiver.length, mineLast: myRiver.length ? myRiver[myRiver.length - 1].dataset.pai : null,
    actions: [...document.querySelectorAll('#actions button')].map((b) => b.textContent),
    ok: !!q('#btn-review-ok'), modal: !q('#modal').hidden,
    phase: (typeof live !== 'undefined') ? live.phase : null,
    prompt: (typeof live !== 'undefined') && !!live.prompt,
  };
}"""

# 選んだ牌（手牌の k 番目）の持ち上がり（translateY の px）を、毎コマ記録する。動きの途中の値もそのまま取れる
WATCH_JS = """(k) => {
  const w = { n: 0, min: 1e9, max: -1e9, missing: 0, stop: false };
  const f = () => {
    if (w.stop) return;
    const t = document.querySelectorAll('#myseat .hand .tile')[k];
    if (t) {
      const y = new DOMMatrixReadOnly(getComputedStyle(t).transform).m42;
      w.n++; w.min = Math.min(w.min, y); w.max = Math.max(w.max, y);
      if (!t.classList.contains('sel')) w.missing++;
    }
    requestAnimationFrame(f);
  };
  requestAnimationFrame(f);
  window.__lw = w;
}"""
STOP_JS = "(() => { const w = window.__lw; if (!w) return null; w.stop = true; window.__lw = null; return { n: w.n, min: w.min, max: w.max, missing: w.missing }; })()"


def main() -> int:
    require_test_server()
    want = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    SHOTS.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    problems: list[str] = []
    good = 0
    kept_over = 0       # 選んだまま越えた、相手の打牌の数
    kept_pass = 0       # 選んだまま「パス」を押した数
    retaps = 0          # 相手の番の間に、選んだ牌を押し直して外れた数
    frames = 0          # 選んだ牌の高さを見たコマの数
    worst = 0.0         # その間に高さが動いた幅の最大（px）
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=3, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.goto(URL)
        page.wait_for_function("document.querySelector('#conn').textContent === '接続済み'")
        assert page.evaluate("document.documentElement.classList.contains('phone')"), "phone の印が付いていない"
        # 悪手で止まらないように「対局後にまとめて」、相手の間はふつうの速さ
        page.evaluate("send({ cmd: 'settings', patch: { speed: 0.6, mode: 'after' } })")
        page.wait_for_timeout(300)
        if page.is_visible("#btn-start"):
            page.tap("#btn-start")
        else:
            page.evaluate("send({ cmd: 'new_game' })")
        page.wait_for_timeout(600)
        st_ = lambda: page.evaluate(STATE_JS)   # noqa: E731
        tiles = page.locator("#myseat .hand .tile")

        def settle(st) -> bool:
            """対局を進めるだけの場面（結果の窓・悪手の OK・和了）を片付ける。片付けたら True"""
            if st["modal"]:
                page.wait_for_timeout(400)
                page.locator("#modal-box .foot button").last.tap()
                page.wait_for_timeout(500)
                return True
            if st["ok"]:
                page.evaluate("doContinue()")
                page.wait_for_timeout(300)
                return True
            return False

        def wait_my_discard(limit=600):
            for _ in range(limit):
                page.wait_for_timeout(100)
                st = st_()
                if settle(st):
                    continue
                if st["phase"] == "game_end":
                    return None
                if st["prompt"] and st["actions"] and not st["can"]:
                    page.locator("#actions button").last.tap()     # 鳴くか聞かれた → パス
                    continue
                if st["prompt"] and st["can"]:
                    return st
            return None

        tries = 0
        while good < want and tries < want * 6:
            tries += 1
            st = wait_my_discard()
            if not st:
                problems.append("自分の番が来なかった")
                break
            # 自分の番: 2 回押しで 1 枚切る（選んだ物が残っていない状態から始める）
            i = st["can"][-1]
            n_mine = st["mine"]
            tiles.nth(i).tap(); page.wait_for_timeout(60); tiles.nth(i).tap()
            for _ in range(60):
                page.wait_for_timeout(50)
                st = st_()
                if st["mine"] > n_mine:
                    break
            else:
                continue
            if st["sel"] >= 0:
                problems.append(f"切った後なのに選ばれた牌が残っている: {st['selPai']}")
            # 1. 相手の番の間に、手牌を 1 回押して選ぶ
            if st["modal"] or not st["hand"] or st["prompt"]:
                continue
            k = min(4, len(st["hand"]) - 1)
            tiles.nth(k).tap()
            page.wait_for_timeout(60)
            st = st_()
            if st["sel"] != k or not st["lifted"]:
                if st["modal"] or st["prompt"]:
                    continue
                problems.append(f"相手の番の間の 1 回目のタップで選ばれていない: sel={st['sel']} want={k}")
                continue
            # 1b. 相手の番の間に、選んだ牌をもう 1 回押すと外れる（何も切られない）。そのあと選び直す
            if st["prompt"]:
                continue
            n_mine0 = st["mine"]
            tiles.nth(k).tap(); page.wait_for_timeout(80)
            st2 = st_()
            if st2["modal"] or st2["prompt"] or st2["mine"] != n_mine0:
                continue                      # ちょうど自分の番や鳴きの場面になった（この回は数えない）
            if st2["sel"] != -1 or st2["same"]:
                problems.append(f"相手の番の間に、選んだ牌をもう 1 回押しても外れない: sel={st2['sel']}（{st2['selPai']}）、光ったままの牌 {st2['same']}")
                continue
            retaps += 1
            if retaps == 1:
                page.screenshot(path=str(SHOTS / f"sel_{TAG}_retap_cleared.png"))
            page.wait_for_timeout(250)        # 相手の打牌で描き直されても、外れたまま
            st2 = st_()
            if st2["modal"] or st2["prompt"]:
                continue
            if st2["sel"] != -1:
                problems.append(f"外したのに、描き直しの後でまた選ばれた: sel={st2['sel']}")
                continue
            tiles.nth(k).tap(); page.wait_for_timeout(60)
            st = st_()
            if st["sel"] != k or not st["lifted"]:
                if st["modal"] or st["prompt"]:
                    continue
                problems.append(f"外した後に選び直せていない: sel={st['sel']} want={k}")
                continue
            pai, sig, n_others = st["selPai"], st["hand"], st["others"]
            page.wait_for_timeout(200)            # 選んだ時の「上がる」動きが終わるまで
            page.evaluate(WATCH_JS, k)            # ここから自分の番まで、選んだ牌の高さを毎コマ見る
            # 2. 自分の番が来るまで見張る
            over = 0
            lost = None
            void = False
            mine_turn = None
            for _ in range(500):
                page.wait_for_timeout(40)
                st = st_()
                if st["modal"] or st["phase"] == "game_end":
                    void = True; break
                hand_same = [p for j, p in enumerate(st["hand"]) if j != st["tsumo"]] == sig
                if not hand_same:
                    void = True; break       # 鳴いたなどで手牌が変わった（この回は数えない）
                if st["selPai"] != pai or st["sel"] != k:
                    lost = f"選んだ牌が外れた: 選んだ {pai}（{k} 番目）→ 今 {st['selPai']}（{st['sel']}）、相手の河 {n_others} → {st['others']} 枚"
                    break
                if st["others"] > n_others:
                    over += st["others"] - n_others; n_others = st["others"]
                    if over == 1 and good == 0:
                        page.screenshot(path=str(SHOTS / f"sel_{TAG}_kept_after_opp.png"))
                if st["prompt"] and st["actions"] and not st["can"]:
                    page.locator("#actions button").last.tap()     # パス（押しても選んだまま、を下の周で見る）
                    kept_pass += 1
                    page.wait_for_timeout(120)
                    continue
                if st["prompt"] and st["can"]:
                    mine_turn = st; break
            lw = page.evaluate(STOP_JS)
            if lost:
                problems.append(lost)
                page.screenshot(path=str(SHOTS / f"sel_{TAG}_lost.png"))
                continue
            if void or not mine_turn:
                continue
            if over == 0:
                continue                      # 相手の打牌を 1 回も越えていない（この回は数えない）
            kept_over += over
            if lw and lw["n"]:
                rng = lw["max"] - lw["min"]
                frames += lw["n"]; worst = max(worst, rng)
                if rng > 0.5 or lw["missing"]:
                    problems.append(f"選んだ牌が揺れた: 相手の打牌 {over} 回の間に、高さが {rng:.1f}px 動いた（選んだ印の無いコマ {lw['missing']}／見たコマ {lw['n']}）")
            # 3. 自分の番: 選ばれたまま。もう 1 回押すだけで切れる
            if good == 0:
                page.screenshot(path=str(SHOTS / f"sel_{TAG}_kept_my_turn.png"))
            if k not in mine_turn["can"]:
                continue                      # その牌は切れない（リーチ後など）。この回は数えない
            n_mine = mine_turn["mine"]
            tiles.nth(k).tap()
            cut = None
            for _ in range(60):
                page.wait_for_timeout(50)
                st = st_()
                if st["mine"] > n_mine:
                    cut = st; break
            if not cut:
                problems.append(f"選んだままの牌をもう 1 回押したのに切れていない: {pai}")
                continue
            if cut["mineLast"] != pai:
                problems.append(f"切れた牌が違う: 選んだ {pai} → 河 {cut['mineLast']}")
                continue
            # 4. 切った後は、何も選ばれていない
            page.wait_for_timeout(150)
            st = st_()
            if st["sel"] >= 0 and not st["prompt"]:
                problems.append(f"切った後も選ばれた牌が残っている: {st['selPai']}")
                continue
            good += 1

        # 卓（手牌の外）を押すと取り消される
        cleared = None
        st = wait_my_discard()
        if st:
            k = st["can"][0]
            tiles.nth(k).tap(); page.wait_for_timeout(80)
            a = st_()
            box = page.locator("#console").first
            bb = box.bounding_box() if box.count() else None
            x, y = (bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2) if bb else (W / 2, H * 0.3)
            page.touchscreen.tap(x, y); page.wait_for_timeout(120)
            b_ = st_()
            cleared = (a["sel"] == k, b_["sel"] == -1, b_["prompt"])
            if cleared != (True, True, True):
                problems.append(f"卓を押した時の取り消し: 押す前に選ばれている={cleared[0]}、押した後に外れた={cleared[1]}、自分の番のまま={cleared[2]}")
        print(f"通った流れ {good}/{want} 回（試した {tries} 回）。選んだまま越えた相手の打牌 {kept_over} 回、選んだまま押した「パス」{kept_pass} 回、相手の番の間に押し直して外れた {retaps} 回、卓を押して取り消し {cleared}。選んだ牌の高さを見たコマ {frames}、動いた幅の最大 {worst:.1f}px")
        browser.close()
    if problems:
        print("問題:")
        for p in problems[:20]:
            print("  ", p)
    if errors:
        print("ブラウザのエラー:")
        for e in errors[:10]:
            print("  ", e)
    ok = good >= want and retaps >= 1 and not problems and not errors
    print("SEL CHECK OK" if ok else "SEL CHECK NG")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
