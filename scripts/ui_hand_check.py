"""画面の確認（手牌の位置・和了の文字・コーチのカード）: 牌山を仕込んだ局を作り、その局面を本物のブラウザ
（Edge、窓なし）の画面にそのまま流し込んで、位置を数値で測り、画面を撮る。

使い方:  先にサーバーを動かしておき（対局はしない。画面のファイルを配るのとつなぐのに使うだけ）、
        python scripts\\ui_hand_check.py

確かめること:
  - 自分の手: 1 枚目の左端（getBoundingClientRect().left）が、ツモ・ポン・チー・暗槓・大明槓・加槓の前後で変わらない。
    1600×900 と 1280×720
  - 相手 3 人の立てた手（同じ局を別の席から見る）: 副露が変わらない間（ツモ・打牌）は 1 枚目が動かない。
    副露が画面の中にあり、便利ボタン・自分の手・左上の箱・名札に重ならない
  - 副露は右端に詰まり、1 つ目がいちばん右。手牌・ツモ牌・副露・左下の便利ボタン・右下の操作ボタンが重ならない
  - 局の終わり: 和了った人の席の前に「ロン／ツモ」が出る。結果の窓が開くまでの間（app.js の KYOKU_END_PAUSE_MS）。
    演出を切った時・速さ 0 の時も止まらない
  - コーチのカード: 一致・微差の時も上位 3 候補が出る。長い理由が折り返される
画像は _cache\\shots\\hand_*.png / win_*.png / coach_*.png（同じ名前は上書き）。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PROJ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJ))
sys.path.insert(0, str(PROJ / "tests"))

from helpers import Script, rigged_wall  # noqa: E402

from mjcoach.game import kyoku_name  # noqa: E402
from mjcoach.server import slim_review  # noqa: E402
from mjcoach.table import IN_GAME, TableState, mask_event  # noqa: E402
from mjcoach.view import snapshot  # noqa: E402

SHOTS = PROJ / "_cache" / "shots"
URL = f"http://127.0.0.1:{os.environ.get('MJCOACH_PORT') or 8765}/"
SIZES = [(1600, 900), (1280, 720)]
TOL = 0.5   # 位置の差の許し（px）

# 0 番（親）が 暗槓 → ポン → チー → 大明槓 → 加槓 と鳴いて副露 4 つ、最後は 3s 単騎をツモ（またはロン）
MELD_HANDS = ["111m EE 23p 999s 5m 8p 3s", "E 9s 11p 567p 22s 45s PP", "234m 66m 11s 5s 88s FF C",
              "445p 67p 99p 234m CC S"]


def meld_kyoku(end: str) -> tuple[Script, list[tuple[int, dict, str]]]:
    """副露 4 つまでの局。戻り値: 進めた Script と、0 番が選んだ場面（通知の番号, できる手, 名前）。"""
    last = "3s" if end == "tsumo" else "S"
    draws = f"1m 6s 7m 7m 8m 8m 6s 7s 7s E {'3s' if end == 'ron' else 'S'} S 6s {last}"
    s = Script(rigged_wall(MELD_HANDS, draws=draws, rinshan="N N W"))
    picks: list[tuple[int, dict, str]] = []

    def pick(kind: str, typ: str | None = None) -> dict:
        lg = s.legal(0)
        picks.append((len(s.k.log) - 1, lg, kind if typ is None else typ))
        if kind == "hora":
            return lg["hora"]
        opts = [c for c in lg[kind] if typ is None or c["type"] == typ]
        assert opts, (kind, typ, lg)
        return opts[0]

    s.act(s0=pick("kan", "ankan"))
    s.discard(0)                      # 嶺上牌をツモ切り
    s.discard(1, "E")
    s.act(s0=pick("pon"))
    s.discard(0, "5m")
    s.discard(1); s.discard(2)
    s.discard(3, "4p")
    s.act(s0=pick("chi"))
    s.discard(0, "8p")
    s.discard(1, "9s")
    s.act(s0=pick("kan", "daiminkan"))
    s.discard(0)
    s.discard(1); s.discard(2); s.discard(3)
    s.act(s0=pick("kan", "kakan"))
    s.discard(0)
    if end == "ron":
        s.discard(1, "3s")
        s.act(s0=pick("hora"))
    else:
        s.discard(1); s.discard(2); s.discard(3)
        s.act(s0=pick("hora"))
    assert s.ended and s.k.results and s.k.results[0]["type"] == "hora", s.k.results
    return s, picks


def double_ron_kyoku() -> Script:
    """親（0 番）の 5s に 1 番と 2 番がロン（tests の test_double_ron と同じ牌山）。"""
    hands = ["19m 19p 19s ESWN P 55s", "234m 567m 234p 88p 46s", "345m 678m 567p 22s 34s", "111p 999p 777s WW N F"]
    s = Script(rigged_wall(hands, draws="C", dora="C"))
    s.discard(0, "5s")
    s.act(s1={"type": "hora", "actor": 1, "target": 0}, s2={"type": "hora", "actor": 2, "target": 0})
    assert s.ended and len(s.k.results) == 2
    return s


def draw_kyoku() -> Script:
    """全員ツモ切りで流局。"""
    hands = ["123m 456m 789p 258s E", "1379m 1379p 137s ES", "1379m 2468p 137s WN", "2468m 2468s 99p EW N"]
    s = Script(rigged_wall(hands, draws="C"))
    s.play_out()
    assert s.k.results and s.k.results[0]["type"] != "hora", s.k.results
    return s


def names_for(human: int) -> list[str]:
    out, n = [], 0
    for seat in range(4):
        if seat == human:
            out.append("あなた")
        else:
            out.append(f"Mortal {'ABC'[n]}")
            n += 1
    return out


def steps_of(s: Script, human: int) -> list[dict]:
    """局の通知を 1 つずつ当てはめた、画面に送る形（サーバーの on_event と同じ）。"""
    table = TableState()
    names = names_for(human)
    out = []
    for i, ev in enumerate(s.k.log):
        if ev["type"] in IN_GAME:
            table.apply(ev)
            out.append({"i": i, "type": ev["type"], "actor": ev.get("actor"),
                        "msg": {"t": "snapshot", "s": snapshot(table, human, names), "ev": mask_event(ev, human)}})
    return out


def kyoku_end_msg(s: Script, human: int) -> dict:
    k = s.k
    return {"t": "kyoku_end", "name": kyoku_name(0, k.honba), "results": k.results,
            "scores_before": [sc - d for sc, d in zip(k.scores, k.kyoku_deltas)], "scores_after": list(k.scores),
            "names": names_for(human), "human": human}


def prompt_of(lg: dict, pid: int) -> dict:
    """server._ask と同じ形（待ちの表示は省く）。"""
    return {"t": "prompt", "id": pid, "hint": None, "legal": {
        "discards": lg["discards"], "tsumo_pai": lg["tsumo_pai"], "reach": lg["reach"] is not None,
        "riichi_discards": [], "ryukyoku": lg["ryukyoku"] is not None, "pass": lg["pass"],
        "hora": None if lg["hora"] is None else ("tsumo" if lg["hora"]["target"] == lg["seat"] else "ron"),
        "chi": [{"consumed": c["consumed"], "pai": c["pai"]} for c in lg["chi"]],
        "pon": [{"consumed": c["consumed"], "pai": c["pai"]} for c in lg["pon"]],
        "kan": [{"type": c["type"], "consumed": c["consumed"], "pai": c.get("pai")} for c in lg["kan"]],
        "tenpai": {}}}


MEASURE_JS = """() => {
  // 牌の動き（配牌・ツモ・副露の出だし）を終わらせてから測る（終わりのある動きだけ）
  document.querySelectorAll('#myseat *, #plane .oppline *').forEach((n) => n.getAnimations().forEach((a) => {
    const e = a.effect && a.effect.getComputedTiming().endTime; if (isFinite(e)) a.finish(); }));
  const r = (n) => { if (!n) return null; const b = n.getBoundingClientRect(); return {l: b.left, t: b.top, r: b.right, b: b.bottom}; };
  const hand = document.querySelectorAll('#myseat .hand .tile');
  const out = {
    n: hand.length, first: r(hand[0]), last: r(hand[hand.length - 1]),
    tsumo: r(document.querySelector('#myseat .hand .tile.tsumo')),
    handBox: r(document.querySelector('#myseat .hand')),
    melds: r(document.querySelector('#myseat .melds')),
    meldList: Array.from(document.querySelectorAll('#myseat .melds .meld')).map(r),
    toggles: r(document.querySelector('#toggles')),
    actions: Array.from(document.querySelectorAll('#actions button')).map(r),
    stageW: document.querySelector('#stage').clientWidth, vh: window.innerHeight,
    info: r(document.querySelector('#info-box')),
    plates: Array.from(document.querySelectorAll('.nameplate')).map(r),
    S: parseFloat(getComputedStyle(document.querySelector('#myseat .handrow')).getPropertyValue('--tw')) || null,
    opp: {},
  };
  for (const p of [1, 2, 3]) {
    const ts = document.querySelectorAll(`.pseat[data-pos="${p}"] .oppline .standing .tile, .pseat[data-pos="${p}"] .oppline .flat .tile`);
    out.opp[p] = {first: r(ts[0]), n: ts.length, melds: document.querySelectorAll(`.pseat[data-pos="${p}"] .oppline .meld`).length,
                  meldBox: r(document.querySelector(`.pseat[data-pos="${p}"] .oppline .melds`))};
  }
  return out;
}"""

RESET_JS = """() => {
  clearTimeout(kyokuEndTimer); clearWinFx(); closeModal();
  viewing = null; live.waiting = null; live.prompt = null; live.phase = 'playing'; live.lastReview = null; live.flagged = [];
  startVisible = false; prefs.fx = true; prefs.sfx = false; settings.speed = 1; settings.mode = 'instant'; settings.pause_on_bad = true;
  render(); renderCoach(); renderHint();
}"""


def overlap(a: dict | None, b: dict | None, gap: float = 0.0) -> bool:
    if not a or not b:
        return False
    return a["l"] < b["r"] + gap and b["l"] < a["r"] + gap and a["t"] < b["b"] + gap and b["t"] < a["b"] + gap


def main() -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    fails: list[str] = []
    report: list[str] = []

    tsumo_k, tsumo_picks = meld_kyoku("tsumo")
    ron_k, _ = meld_kyoku("ron")
    dron_k = double_ron_kyoku()
    draw_k = draw_kyoku()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        for (w, h) in SIZES:
            page = browser.new_page(viewport={"width": w, "height": h})
            page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            page.on("dialog", lambda d: d.accept())
            page.goto(URL)
            page.wait_for_function("document.querySelector('#conn').textContent === '接続済み' && settings !== null")
            tag = f"{w}x{h}"

            # ---------------------------------------------------------- 手牌の位置（4 つの席から同じ局を見る）
            for human in range(4):
                page.evaluate(RESET_JS)
                steps = steps_of(tsumo_k, human)
                meldpos = (0 - human + 4) % 4   # 鳴く 0 番が、この画面でどこに座っているか
                pmap = {i: lg for (i, lg, _) in tsumo_picks} if human == 0 else {}
                names = {i: nm for (i, _, nm) in tsumo_picks}
                rows = []
                for n, st in enumerate(steps):
                    page.evaluate("(m) => onMessage(m)", st["msg"])
                    if st["i"] in pmap:
                        page.evaluate("(m) => onMessage(m)", prompt_of(pmap[st["i"]], 1000 + n))
                    m = page.evaluate(MEASURE_JS)
                    m.update(i=st["i"], type=st["type"], actor=st["actor"])
                    rows.append(m)
                    if human == 0:
                        shot = None
                        if st["type"] == "start_kyoku":
                            shot = "hand_01_before_tsumo"
                        elif st["type"] == "tsumo" and st["actor"] == 0 and n == 1:
                            shot = "hand_02_after_tsumo_kan_prompt"
                        elif st["i"] in pmap and names[st["i"]] in ("pon", "chi"):
                            shot = f"hand_call_prompt_{names[st['i']]}"
                        if st["type"] in ("ankan", "pon", "chi", "daiminkan", "kakan") and st["actor"] == 0:
                            shot = f"hand_after_{st['type']}"
                        if st["i"] in pmap and names[st["i"]] == "hora":
                            shot = "hand_4melds_tsumo_prompt"
                        if shot:
                            page.wait_for_timeout(50)
                            page.screenshot(path=str(SHOTS / f"{shot}_{tag}.png"))
                    if st["i"] in pmap:
                        page.evaluate("live.prompt = null; renderActions();")

                # 自分の手: 1 枚目の左端が変わらない
                lefts = [r["first"]["l"] for r in rows if r["first"]]
                spread = max(lefts) - min(lefts)
                report.append(f"[{tag}] 席{human}から: 自分の手の 1 枚目の左端 {min(lefts):.2f}〜{max(lefts):.2f}px"
                              f"（{len(lefts)} 局面、枚数 {min(r['n'] for r in rows)}〜{max(r['n'] for r in rows)}）")
                if spread > TOL:
                    fails.append(f"[{tag}] 席{human}: 自分の手の左端が動いた（差 {spread:.2f}px）")
                # 相手の立てた手: 副露が変わらない間（ツモ・打牌）は、1 枚目の位置が変わらない。
                # 鳴いた時は手と副露のまとまりを真ん中に置き直すので動く（その量も出す）
                for p in (1, 2, 3):
                    fr = [r["opp"][str(p)] if str(p) in r["opp"] else r["opp"][p] for r in rows]
                    firsts = [x["first"] for x in fr if x["first"]]
                    dl = max(f["l"] for f in firsts) - min(f["l"] for f in firsts)
                    dt = max(f["t"] for f in firsts) - min(f["t"] for f in firsts)
                    ns = sorted({x["n"] for x in fr})
                    mc = sorted({x["melds"] for x in fr})
                    by_m: dict[tuple, list] = {}
                    for x in fr:
                        mb = x["meldBox"]
                        key = (x["melds"], round(mb["r"] - mb["l"] + mb["b"] - mb["t"], 1) if mb else 0)
                        by_m.setdefault(key, []).append(x["first"])
                    per = {k[0]: round(max(abs(f["l"] - v[0]["l"]) + abs(f["t"] - v[0]["t"]) for f in v), 2)
                           for k, v in by_m.items()}
                    report.append(f"[{tag}] 席{human}から: 相手（位置{p}）の 1 枚目 左 {min(f['l'] for f in firsts):.2f}"
                                  f"（全体の差 {dl:.2f}）上 {min(f['t'] for f in firsts):.2f}（全体の差 {dt:.2f}）"
                                  f"枚数 {ns} 副露 {mc}。副露が同じ間の動き（副露の数: px）{per}")
                    if any(v > TOL for v in per.values()):
                        fails.append(f"[{tag}] 席{human}: 相手（位置{p}）の手がツモ・打牌で動いた {per}")
                    # 副露が画面の中・卓の中にあって、便利ボタン・自分の手・左上の箱・名札に重ならない
                    for x, r in zip(fr, rows):
                        mb = x["meldBox"]
                        if not mb:
                            continue
                        if mb["l"] < 0 or mb["t"] < 0 or mb["r"] > r["stageW"] or mb["b"] > r["vh"]:
                            fails.append(f"[{tag}] 席{human}: 相手（位置{p}）の副露が画面の外 {mb}（通知 {r['i']}）")
                            break
                        hit = [nm for nm, box in (("便利ボタン", r["toggles"]), ("自分の手", r["handBox"]),
                                                  ("左上の箱", r["info"])) if overlap(mb, box)]
                        hit += ["名札" for pl in r["plates"] if pl and pl["r"] > pl["l"] and overlap(mb, pl)]
                        if hit:
                            tg = r["toggles"] or {}
                            fails.append(f"[{tag}] 席{human}: 相手（位置{p}）の副露が {hit} に重なる（通知 {r['i']}、副露 {x['melds']} つ・手 {x['n']} 枚、"
                                         f"副露の四角 {({k: round(v) for k, v in mb.items()})}、便利ボタン {({k: round(v) for k, v in tg.items()})}）")
                            break
                if human == 0:
                    # 重なりと、副露の並び
                    for r in rows:
                        tl = r["toggles"]
                        if r["first"] and tl and r["first"]["l"] < tl["r"] + 4:
                            fails.append(f"[{tag}] 便利ボタンと手牌が近すぎる/重なる（通知 {r['i']}）")
                        if r["melds"] and r["last"] and r["last"]["r"] > r["melds"]["l"] - 4:
                            fails.append(f"[{tag}] 手牌（ツモ牌）と副露が重なる（通知 {r['i']}）")
                        for a in r["actions"]:
                            for box in [r["handBox"], r["melds"], r["toggles"]]:
                                if overlap(a, box):
                                    fails.append(f"[{tag}] 操作ボタンが手牌/副露/便利ボタンに重なる（通知 {r['i']}）")
                        if r["meldList"]:
                            rights = [m["r"] for m in r["meldList"]]
                            if rights != sorted(rights):
                                fails.append(f"[{tag}] 副露の並びがおかしい（通知 {r['i']}）")
                    mr = [r["melds"]["r"] for r in rows if r["melds"]]
                    final = rows[-1]
                    report.append(f"[{tag}] 副露の右端 {min(mr):.2f}〜{max(mr):.2f}px（卓の幅 {final['stageW']}px）。"
                                  f"副露 4 つの時: 便利ボタンの右 {final['toggles']['r']:.1f} < 手牌の左 {final['first']['l']:.1f}、"
                                  f"ツモ牌の右 {final['last']['r']:.1f} < 副露の左 {final['melds']['l']:.1f}、"
                                  f"操作ボタン {len(final['actions'])} 個（下端 {max([a['b'] for a in final['actions']] or [0]):.1f} "
                                  f"< 手牌の上 {final['first']['t']:.1f}）")
                    if max(mr) - min(mr) > TOL:
                        fails.append(f"[{tag}] 副露の右端が動いた")
                if human in (1, 2, 3):
                    page.wait_for_timeout(50)
                    page.screenshot(path=str(SHOTS / f"hand_opp_pos{meldpos}_4melds_{tag}.png"))

            # ---------------------------------------------------------- 局の終わり
            def kyoku_end(s: Script, human: int, name: str | None, fx: bool = True, speed: float = 1) -> float:
                page.evaluate(RESET_JS)
                steps = steps_of(s, human)
                for st in steps:
                    page.evaluate("(m) => onMessage(m)", st["msg"])
                page.evaluate(f"prefs.fx = {'true' if fx else 'false'}; settings.speed = {speed};")
                msg = kyoku_end_msg(s, human)
                page.evaluate("(m) => { window.__t0 = performance.now(); window.__open = null; onMessage(m);"
                              " const tick = () => { if (modalOpen) window.__open = performance.now() - window.__t0;"
                              " else requestAnimationFrame(tick); }; tick(); }", msg)
                if name:
                    page.wait_for_timeout(750)
                    page.screenshot(path=str(SHOTS / f"{name}_{tag}.png"))
                page.wait_for_function("window.__open !== null", timeout=10000)
                ms = page.evaluate("window.__open")
                if name:
                    page.wait_for_timeout(900)
                    page.screenshot(path=str(SHOTS / f"{name}_result_{tag}.png"))
                return ms

            for human in range(4):
                pos = (0 - human + 4) % 4
                ms = kyoku_end(ron_k, human, f"win_ron_pos{pos}" if (tag == "1600x900" or pos == 0) else None)
                # 文字がどの席の前に出たか（測った位置）
                report.append(f"[{tag}] ロン（和了った人は位置{pos}）: 結果の窓まで {ms:.0f}ms")
            for human in (0, 2):
                pos = (0 - human + 4) % 4
                ms = kyoku_end(tsumo_k, human, f"win_tsumo_pos{pos}")
                report.append(f"[{tag}] ツモ（位置{pos}）: 結果の窓まで {ms:.0f}ms")
            ms = kyoku_end(dron_k, 0, "win_double_ron")
            report.append(f"[{tag}] ダブロン（位置1と2）: 結果の窓まで {ms:.0f}ms")
            ms_draw = kyoku_end(draw_k, 0, "win_draw")
            report.append(f"[{tag}] 流局: 結果の窓まで {ms_draw:.0f}ms")
            ms_nofx = kyoku_end(ron_k, 0, None, fx=False)
            vis = page.evaluate("Array.from(document.querySelectorAll('.winseat.go')).length")
            report.append(f"[{tag}] 演出なしのロン: 結果の窓まで {ms_nofx:.0f}ms")
            ms_fast = kyoku_end(ron_k, 0, None, speed=0)
            report.append(f"[{tag}] 速さ 0 のロン: 結果の窓まで {ms_fast:.0f}ms")
            if not (2400 <= ms_nofx <= 2900) or not (1700 <= ms_draw <= 2200) or ms_fast > 600:
                fails.append(f"[{tag}] 間の長さがおかしい（演出なし {ms_nofx:.0f} / 流局 {ms_draw:.0f} / 速さ0 {ms_fast:.0f}）")
            if vis:
                fails.append(f"[{tag}] 結果の窓の後ろに和了の文字が残っている")

            # 和了の文字の位置（どの席の前か）を数値で
            page.evaluate(RESET_JS)
            for st in steps_of(dron_k, 0):
                page.evaluate("(m) => onMessage(m)", st["msg"])
            page.evaluate("(m) => onMessage(m)", kyoku_end_msg(dron_k, 0))
            page.wait_for_timeout(700)
            pos_info = page.evaluate("""() => Array.from(document.querySelectorAll('.winseat.go')).map((b) => {
              const r = b.querySelector('.txt').getBoundingClientRect(); const st = document.querySelector('#stage').getBoundingClientRect();
              return {pos: b.dataset.pos, text: b.textContent, cx: Math.round((r.left + r.right) / 2 - st.left),
                      cy: Math.round((r.top + r.bottom) / 2 - st.top), stageW: Math.round(st.width), stageH: Math.round(st.height)}; })""")
            report.append(f"[{tag}] ダブロンの文字（卓の中の中心の位置）: {pos_info}")
            if sorted(x["pos"] for x in pos_info) != ["1", "2"]:
                fails.append(f"[{tag}] ダブロンの文字の場所がおかしい: {pos_info}")
            page.evaluate(RESET_JS)

            # ---------------------------------------------------------- コーチのカード
            rec = json.loads((PROJ / "logs" / "games" / "review-report-0.json").read_text(encoding="utf-8"))
            rv = [slim_review(r) for r in rec["coach"]]
            same = next(r for r in rv if r["same"])
            minor = next(r for r in rv if not r["same"] and not r["bad"] and r["rank"] and r["rank"] <= 3)
            bad = dict(next(r for r in rv if r["bad"]))
            # 理由の文は別の担当が長く（1 行〜90 文字、最大 4 行）するので、その長さで折り返しを見る
            bad["reasons"] = [
                "シャンテン数は同じ 1 シャンテンですが、受け入れが 22 枚から 14 枚に減ります。推奨の手なら両面が 2 つ残り、テンパイした時の待ちも平均 6.5 枚と広くなります。",
                "対面のリーチに対して、自分の手は現物ではなく無筋の 5 筒です。推奨の手は 1 枚切れの字牌で、危険度は大きく下がります（対面の河に 2 筒・8 筒あり）。",
                "テンパイした時の打点は、どちらもリーチのみの 1300〜2600 点で差がありません。ドラの 6 萬を残す推奨の手の方が、ツモで満貫に届く形が多く残ります。",
                "オーラスで 2 着目との差は 3200 点です。放銃すると着順が下がる点数状況なので、押すより回る方が期待値が高い、と Mortal は見ています。",
            ]
            chi = next(r for r in rv if r["same"] and r["actual"]["kind"] == "chi")   # 長い行（チーの候補）
            for name, r in (("coach_same", same), ("coach_minor", minor), ("coach_bad_long_reasons", bad),
                            ("coach_same_chi", chi)):
                page.evaluate(RESET_JS)
                page.evaluate("(r) => { live.phase = 'playing'; onMessage({t: 'review', review: r}); }", r)
                page.wait_for_timeout(200)
                info = page.evaluate("""() => { const c = document.querySelector('#review-box .card');
                  const li = Array.from(c.querySelectorAll('ol.cands li'));
                  const ok = document.querySelector('#btn-review-ok');
                  const tab = document.querySelector('#tab-coach');
                  const rs = Array.from(c.querySelectorAll('ul.reasons li')).map((x) => ({w: x.scrollWidth, cw: x.clientWidth, h: x.getBoundingClientRect().height}));
                  return {cands: li.length, mine: li.filter((x) => x.classList.contains('mine')).length,
                          tags: c.querySelectorAll('.me-tag').length, reasons: rs, cardW: c.clientWidth, cardScrollW: c.scrollWidth,
                          ok: ok ? ok.getBoundingClientRect().bottom : null, tabH: tab.clientHeight, tabScroll: tab.scrollHeight,
                          vh: window.innerHeight}; }""")
                page.screenshot(path=str(SHOTS / f"{name}_{tag}.png"))
                report.append(f"[{tag}] {name}: 候補 {info['cands']} 行（自分の手の印 {info['mine']}）、"
                              f"理由 {len(info['reasons'])} 行の高さ {[round(x['h']) for x in info['reasons']]}、"
                              f"カードの幅 {info['cardW']}（中身 {info['cardScrollW']}）、OK の下端 {info['ok']}／窓の高さ {info['vh']}")
                if info["cands"] != min(3, len(r["top"])):
                    fails.append(f"[{tag}] {name}: 上位 3 候補が出ていない（{info['cands']}）")
                if r["same"] and info["mine"] != 1:
                    fails.append(f"[{tag}] {name}: 一致なのに自分の手の印が無い")
                if info["cardScrollW"] > info["cardW"] + 1:
                    fails.append(f"[{tag}] {name}: カードの中身が横にはみ出している（{info['cardScrollW']} > {info['cardW']}）")
                if any(x["w"] > x["cw"] + 1 for x in info["reasons"]):
                    fails.append(f"[{tag}] {name}: 理由の文がはみ出している")
                if info["ok"] is not None and info["ok"] > info["vh"]:
                    fails.append(f"[{tag}] {name}: OK ボタンが画面の外（{info['ok']} > {info['vh']}）")
            page.evaluate(RESET_JS)
            page.close()
        browser.close()

    print("\n".join(report))
    if errors:
        print("ブラウザのエラー:")
        for e in errors[:20]:
            print("  ", e)
    if fails:
        print("だめだった所:")
        for f in fails[:40]:
            print("  ", f)
    if errors or fails:
        sys.exit(1)
    print("手牌の位置・和了の文字・コーチのカードの確認は通りました。")


if __name__ == "__main__":
    main()
