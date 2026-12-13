"""スマホの横向きの画面で、指のタップだけで対局が進むかを確かめる。

使い方:  確認用のサーバー（scripts\\test_server.ps1）を動かし、同じ窓で $env:MJCOACH_PORT = '8771' を入れてから
        python scripts\\phone_play_check.py [自分の番の回数=40]
確かめること:
  - 1 回目のタップで牌が選ばれる（切られない）、2 回目のタップで切られる
  - 選んだ牌を変えられる（別の牌を押すと選び直し）
  - 鳴き・和了のボタンが指で押せる大きさで出て、押せる
  - 評価が右上の小さいカードに出る。悪手で止まると引き出しが開き、OK で閉じる
  - 悪手の時に引き出しを自分で閉じても開き直さず、右上のカードの OK で続けられる
  - 局の結果の「次へ」が、動かさなくても画面の中にある
画像は _cache\\shots\\phone\\play_*.png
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
# PHONE_PORTRAIT=1 で、縦に持った時（画面ごと 90 度回して出す）を確かめる
PORTRAIT = os.environ.get("PHONE_PORTRAIT") == "1"
W, H = (402, 874) if PORTRAIT else (874, 402)
SAFE_CSS = ("html.phone { --pst: 59px !important; --sar: 34px !important; --sab: 0px !important; }" if PORTRAIT
            else "html.phone { --sal: 59px !important; --sar: 59px !important; --sab: 21px !important; }")

STATE_JS = """() => {
  const q = s => document.querySelector(s);
  const hand = [...document.querySelectorAll('#myseat .hand .tile')];
  const r = e => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; };
  return {
    can: hand.map((t, i) => t.classList.contains('can') ? i : -1).filter(i => i >= 0),
    sel: hand.findIndex(t => t.classList.contains('sel')),
    n: hand.length,
    tile: hand.length ? r(hand[0]) : null,
    actions: [...document.querySelectorAll('#actions button')].map(b => ({ text: b.textContent, rect: r(b) })),
    ok: !!q('#btn-review-ok'),
    sideOpen: document.documentElement.classList.contains('side-open'),
    modal: !q('#modal').hidden,
    mini: q('#mini-coach .body') ? q('#mini-coach .body').innerText.replace(/\\n/g, ' / ') : null,
    waits: !q('#waits-box').hidden,
    phase: (typeof live !== 'undefined') ? live.phase : null,
    prompt: (typeof live !== 'undefined') && !!live.prompt,
  };
}"""


def main() -> None:
    require_test_server()
    turns = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    SHOTS.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    seen: dict[str, int] = {}
    problems: list[str] = []
    min_btn = [999.0, 999.0]

    def shot(page, key: str) -> None:
        seen[key] = seen.get(key, 0) + 1
        if seen[key] <= 2:
            page.screenshot(path=str(SHOTS / f"play_{key}_{seen[key]}.png"))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=3, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.goto(URL)
        page.wait_for_function("document.querySelector('#conn').textContent === '接続済み'")
        page.add_style_tag(content=SAFE_CSS)
        if PORTRAIT:
            assert page.evaluate("document.documentElement.classList.contains('phone-portrait')"), "phone-portrait の印が付いていない"
        assert page.evaluate("document.documentElement.classList.contains('phone')"), "phone の印が付いていない"
        page.evaluate("send({ cmd: 'settings', patch: { speed: 0.15 } })")
        page.wait_for_timeout(300)
        shot(page, "start")
        if page.is_visible("#btn-start"):
            page.tap("#btn-start")
        else:   # 前の確認の対局がサーバーに残っている時は、始めの画面が出ない
            page.evaluate("send({ cmd: 'new_game' })")
        page.wait_for_timeout(500)

        done = 0
        idle = 0
        while done < turns and idle < 400:
            page.wait_for_timeout(150)
            st = page.evaluate(STATE_JS)
            if st["modal"]:
                page.wait_for_timeout(500)
                shot(page, "modal")
                btn = page.locator("#modal-box .foot button").last
                # 「次へ」が、動かさなくても画面の中に見えているか
                bb = btn.bounding_box()
                if not bb or bb["y"] < 0 or bb["y"] + bb["height"] > H or bb["x"] + bb["width"] > W - 59:
                    problems.append(f"結果の窓の「次へ」が画面の外: {bb}")
                if st["phase"] == "game_end":
                    break
                btn.tap()
                idle = 0
                continue
            if st["ok"]:
                # 悪手で止まっている: 引き出しが自動で開いているはず
                page.wait_for_timeout(350)
                st = page.evaluate(STATE_JS)
                if not st["sideOpen"]:
                    problems.append("悪手で止まったのに引き出しが開いていない")
                shot(page, "bad_open")
                if st["sideOpen"] and seen.get("bad_ok", 0) % 2 == 1:
                    # 引き出しを自分で閉じて、右上のカードの OK で続ける（閉じたのに開き直さないことも見る）
                    page.tap("#side-close")
                    page.wait_for_timeout(500)
                    s = page.evaluate(STATE_JS)
                    if s["sideOpen"] or not s["ok"]:
                        problems.append(f"閉じた引き出しが開き直した／OK 待ちが消えた: {s['sideOpen']}, {s['ok']}")
                    shot(page, "bad_closed")
                    page.tap("#mini-ok")
                    seen["mini_ok"] = seen.get("mini_ok", 0) + 1
                elif st["sideOpen"]:
                    page.tap("#btn-review-ok")
                else:
                    page.evaluate("doContinue()")
                page.wait_for_timeout(450)
                st2 = page.evaluate(STATE_JS)
                if st2["sideOpen"]:
                    problems.append("OK の後も引き出しが開いたまま")
                seen["bad_ok"] = seen.get("bad_ok", 0) + 1
                idle = 0
                continue
            if not st["prompt"]:
                idle += 1
                continue
            idle = 0
            for a in st["actions"]:
                min_btn[0] = min(min_btn[0], a["rect"][2]); min_btn[1] = min(min_btn[1], a["rect"][3])
            texts = [a["text"] for a in st["actions"]]
            if st["actions"] and not st["can"]:
                # 鳴くか聞かれている: 1 回目は鳴く、その後は見送りと交互
                shot(page, "call")
                k = seen.get("call_n", 0); seen["call_n"] = k + 1
                pick = 0 if k % 2 == 0 else len(st["actions"]) - 1
                page.locator("#actions button").nth(pick).tap()
                seen["act:" + texts[pick][:3]] = seen.get("act:" + texts[pick][:3], 0) + 1
                continue
            if st["actions"] and any(t.startswith(("ツモ", "ロン")) for t in texts):
                shot(page, "win")
                page.locator("#actions button").first.tap()
                seen["act:win"] = seen.get("act:win", 0) + 1
                continue
            if not st["can"]:
                continue
            if st["actions"]:
                shot(page, "turn_with_buttons")
            tiles = page.locator("#myseat .hand .tile")
            # 1 回目: 選ぶだけ。わざと 2 番目に切れる牌を先に選んでから、切る牌に選び直す
            target = st["can"][done % len(st["can"])]
            other = st["can"][(done + 1) % len(st["can"])]
            if other != target and done % 3 == 0:
                tiles.nth(other).tap()
                page.wait_for_timeout(80)
                s1 = page.evaluate(STATE_JS)
                if s1["sel"] != other or not s1["prompt"]:
                    problems.append(f"{done}: 1 回目のタップで選ばれていない／切られた (sel={s1['sel']}, prompt={s1['prompt']})")
            tiles.nth(target).tap()
            page.wait_for_timeout(80)
            s2 = page.evaluate(STATE_JS)
            if s2["sel"] != target or not s2["prompt"]:
                problems.append(f"{done}: 選び直しができていない／切られた (sel={s2['sel']}, want={target}, prompt={s2['prompt']})")
                continue
            if done < 2 or s2["waits"]:
                shot(page, "selected_waits" if s2["waits"] else "selected")
            tiles.nth(target).tap()
            page.wait_for_timeout(120)
            s3 = page.evaluate(STATE_JS)
            if s3["prompt"] and s3["can"] == st["can"] and s3["n"] == st["n"]:
                problems.append(f"{done}: 2 回目のタップで切られていない")
                continue
            done += 1
            if done in (3, 12):
                page.wait_for_timeout(500)
                shot(page, "after_discard")
        st = page.evaluate(STATE_JS)
        shot(page, "end")
        print(f"自分の番 {done} 回を指のタップで進めた。最後の小さいカード: {st['mini']}")
        print("手牌の牌の大きさ（px）:", [round(x, 1) for x in (st["tile"] or [])][2:])
        print("ボタンのいちばん小さい大きさ（px）:", [round(x, 1) for x in min_btn])
        print("出た場面:", {k: v for k, v in sorted(seen.items())})
        browser.close()
    if problems:
        print("問題:")
        for p in problems[:20]:
            print("  ", p)
    if errors:
        print("ブラウザのエラー:")
        for e in errors[:20]:
            print("  ", e)
    if problems or errors or done < turns:
        sys.exit(1)
    print("問題なし・ブラウザのエラーなし")


if __name__ == "__main__":
    main()
