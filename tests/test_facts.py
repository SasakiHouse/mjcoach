"""理由の文の材料になる事実（facts.py）を、手で計算した答えと比べる。

局面は牌山を仕込んで作る（親の配牌 13 枚 ＋ 第 1 ツモ）。ほかの 3 人の配牌は残りの牌から順に取る
（自分からは見えないので、答えには関係しない）。
"""
from __future__ import annotations

from helpers import Script, parse, rigged_wall

from mjcoach import llm
from mjcoach.coach import evaluate
from mjcoach.facts import (FALLBACK, _cut_clause, _suit_counts, explain, improve_after_draw, profile_text,
                           shanten_of, shanten_routes, tile_profile, tile_role)
from mjcoach.kyoku import Wall
from mjcoach.tiles import MJAI_TILES, counts34, idx34


def meta_for(legal: dict, q_by_label: dict[int, float], default: float = -5.0) -> dict:
    labels = [i for i in range(46) if (legal["mask_bits"] >> i) & 1]
    return {"mask_bits": legal["mask_bits"], "q_values": [q_by_label.get(i, default) for i in labels],
            "shanten": 1, "at_furiten": False}


def first_draw(hand13: str, draw: str, dora: str) -> tuple[Script, dict]:
    """親（0 番）が配牌 hand13 から draw をツモった所。ドラ表示牌は dora。"""
    pool = Wall.unshuffled()
    for t in parse(hand13) + parse(draw) + parse(dora):
        pool.remove(t)
    others = [pool[i * 13:(i + 1) * 13] for i in range(3)]
    s = Script(rigged_wall([hand13] + others, draws=draw, dora=dora))
    assert s.turn() == 0
    return s, s.legal(0)


def explain_discard(s: Script, legal: dict, best: str, actual: str) -> tuple[dict, dict]:
    """推奨（Mortal）が best 切り、自分が actual 切りだったことにして、理由を出す。"""
    meta = meta_for(legal, {MJAI_TILES.index(best): 0.5, MJAI_TILES.index(actual): -3.0})
    r = evaluate(legal, {"type": "dahai", "actor": 0, "pai": best, "tsumogiri": False, "meta": meta},
                 {"type": "dahai", "actor": 0, "pai": actual, "tsumogiri": False}, 2.0)
    assert r and r["bad"]
    return r, explain(s.k, 0, legal, r)


# ---------------------------------------------------------------- 牌の形（A: 何を崩したか）
def test_tile_role_names_the_shape():
    def role(hand: str, t: str) -> dict:
        return tile_role(counts34(parse(hand)), idx34(t))

    r = role("12m", "1m")
    assert (r["kind"], r["shape"], r["waits"]) == ("penchan", ["1m", "2m"], ["3m"])
    assert role("89s", "8s")["waits"] == ["7s"]                                  # 89 のペンチャンは 7 待ち
    r = role("46p", "4p")
    assert (r["kind"], r["waits"]) == ("kanchan", ["5p"])
    r = role("34s", "3s")
    assert (r["kind"], r["waits"]) == ("ryanmen", ["2s", "5s"])
    assert role("345m", "4m")["kind"] == "shuntsu"
    assert (role("55p", "5p")["kind"], role("55p", "5p")["neighbors"]) == ("pair", [])
    assert role("557p", "5p")["neighbors"] == ["7p"]                             # 対子で、7p ともつながっている
    assert role("222s", "2s")["kind"] == "triplet"
    assert role("C", "C")["kind"] == "isolated"
    assert role("15m", "1m")["kind"] == "isolated"                               # 1 と 5 は 4 離れている
    r = role("3445m", "3m")                                                     # 複合形は決めつけない
    assert (r["kind"], r["neighbors"]) == ("connected", ["4m", "5m"])
    r = role("135p", "3p")
    assert (r["kind"], r["neighbors"]) == ("connected", ["1p", "5p"])
    assert _cut_clause("3s", role("34s", "3s"), None) == "3索 を切ると 3索・4索 の両面（2索・5索 待ち）が無くなり、"


def test_shanten_back_reason_names_the_broken_ryanmen():
    # 23456m 789p 34s 99s C E（14 枚）は 1 シャンテン。3s を切ると 34s の両面が無くなり 2 シャンテン。
    # 中 を切れば 1 シャンテンのまま。受け入れは 1m（4）・4m（手に 1 枚 → 3）・7m（4）・2s（4）・5s（4）＝ 5 種 19 枚
    s, legal = first_draw("23m 456m 789p 34s 99s C", "E", "6p")
    _, ex = explain_discard(s, legal, best="C", actual="3s")
    fa, fb = ex["facts"]["actual"], ex["facts"]["best"]
    assert (fa["shanten_before"], fa["shanten"], fb["shanten"]) == (1, 2, 1)
    assert fa["role"]["kind"] == "ryanmen" and fa["role"]["waits"] == ["2s", "5s"]
    assert fb["ukeire"] == 19
    assert sorted(fb["ukeire_tiles"]) == sorted([["1m", 4], ["4m", 3], ["7m", 4], ["2s", 4], ["5s", 4]])
    assert ex["reasons"][0] == ("3索 を切ると 3索・4索 の両面（2索・5索 待ち）が無くなり、1シャンテン → 2シャンテン に戻る。"
                                "推奨の 中 は孤立した役牌で、切っても 1シャンテン のまま"), ex["reasons"]


# ---------------------------------------------------------------- 受け入れの差（B）
def test_ukeire_reason_names_the_extra_tiles():
    # 789m EEE SS 34p 12s 79s（14 枚）は 1 シャンテン（ターツが 1 つ多い）。
    # 3p を切ると受け入れは 3s・8s の 2 種 8 枚。1s を切れば 2p・5p・8s の 3 種 12 枚 → 推奨だけ 2p・5p
    s, legal = first_draw("789m 34p 12s 79s EEE S", "S", "W")
    _, ex = explain_discard(s, legal, best="1s", actual="3p")
    fa, fb = ex["facts"]["actual"], ex["facts"]["best"]
    assert (fa["shanten"], fb["shanten"]) == (1, 1)
    assert sorted(fa["ukeire_tiles"]) == [["3s", 4], ["8s", 4]]
    assert sorted(fb["ukeire_tiles"]) == [["2p", 4], ["5p", 4], ["8s", 4]]
    assert ex["reasons"][0] == ("3筒 を残して 1索 を切れば、2筒（残り 4 枚）・5筒（残り 4 枚）でも手が進む"
                                "（受け入れは自分 2 種 8 枚、推奨 3 種 12 枚）"), ex["reasons"]


# ---------------------------------------------------------------- テンパイの待ちとタンヤオの形（B・G）
def test_tenpai_waits_and_tanyao_shape():
    # 234m 456p 678p 34s 55s 9m（親）: 9m を切れば 34s 待ち（2s・5s）のテンパイ。5s は手に 2 枚 → 残り 2、2s は 4 → 6 枚。
    # 平和・タンヤオで 30 符 2 翻、親のロンは 2900 点。
    # 5s を切っても 345s ができて 9m 単騎のテンパイ（9m は手に 1 枚 → 残り 3 枚）だが、役が無くロンできない
    s, legal = first_draw("234m 456p 678p 34s 5s 9m", "5s", "W")
    _, ex = explain_discard(s, legal, best="9m", actual="5s")
    rs = ex["reasons"]
    assert rs[0] == "自分の形（待ち 9萬 の残り 3 枚）は役が無くロンできない。推奨の 9萬 切りなら 2900 点", rs
    assert rs[1] == "自分の形の待ちは 9萬 の残り 3 枚。推奨の 9萬 切りなら 2索・5索 の残り 6 枚", rs
    assert "推奨の 9萬 を切ると、手と副露が全部 2〜8 の牌になる（タンヤオの形）。自分の形には 9萬 が残る" in rs, rs
    assert ex["facts"]["actual"]["yaochu_after"] == ["9m"] and ex["facts"]["best"]["yaochu_after"] == []
    # 4s を切ると 1 シャンテンに戻る。4s は 3s・55s と重なる複合形なので、形の名前を決めつけずに「つながっている」と言う
    _, ex = explain_discard(s, legal, best="9m", actual="4s")
    assert ex["facts"]["actual"]["role"]["kind"] == "connected"
    assert ex["reasons"][0] == ("3索・5索 とつながっている 4索 を切ると、テンパイ → 1シャンテン に戻る。"
                                "推奨の 9萬 は孤立牌で、切っても テンパイ のまま（待ちは 2索・5索 の残り 6 枚）"), ex["reasons"]


def test_riichi_reason_has_waits_and_values():
    # 上と同じ手。9m を切ってダマにした所を、推奨はリーチ。待ちは 2s・5s の残り 6 枚。
    # 親のロン: ダマは平和・タンヤオ 30 符 2 翻で 2900 点、リーチなら 3 翻で 5800 点
    from mjcoach.legal import A_RIICHI
    s, legal = first_draw("234m 456p 678p 34s 5s 9m", "5s", "W")
    meta = meta_for(legal, {A_RIICHI: 0.5, MJAI_TILES.index("9m"): -3.0})
    r = evaluate(legal, {"type": "reach", "actor": 0, "meta": meta},
                 {"type": "dahai", "actor": 0, "pai": "9m", "tsumogiri": False}, 2.0)
    ex = explain(s.k, 0, legal, r)
    assert ex["reasons"][0] == "推奨はリーチ（9萬 切りで待ちは 2索・5索 の残り 6 枚）。リーチなら 5800 点、自分の形のダマは 2900 点", ex["reasons"]


# ---------------------------------------------------------------- 牌の素性（D）
def test_tile_profile_counts_what_is_visible():
    s, _ = first_draw("23m 456m 789p 34s 99s C", "E", "6p")      # 東場の親（場風・自風とも 東）、ドラは 7p
    c14 = counts34(parse("1m 5p 8s W E"))
    vis = list(c14)
    vis[idx34("3p")] = 4                 # 3p は 4 枚見えている → ターツになる牌から除く
    vis[idx34("W")] += 1                 # 西 は場に 1 枚
    p = tile_profile(s.k, 0, c14, "1m", vis)
    assert (p["pos"], p["taatsu_draws"], p["near_dora"]) == ("端", ["2m", "3m"], [])
    p = tile_profile(s.k, 0, c14, "5p", vis)
    assert (p["pos"], p["taatsu_draws"], p["near_dora"]) == ("真ん中", ["4p", "6p", "7p"], ["7p"])
    assert profile_text(p) == "5筒 は真ん中の孤立牌で、4筒・6筒・7筒 を引けばターツになる（7筒 はドラ）"
    p = tile_profile(s.k, 0, c14, "8s", vis)
    assert (p["pos"], p["taatsu_draws"]) == ("端寄り", ["6s", "7s", "9s"])
    p = tile_profile(s.k, 0, c14, "W", vis)
    assert (p["jihai"], p["yakuhai"], p["seen"], p["in_hand"]) == ("役にならない風", False, 1, 1)
    assert profile_text(p) == "西 は役にならない字牌（場に 1 枚見え、手に 1 枚）"
    p = tile_profile(s.k, 0, c14, "E", vis)
    assert (p["jihai"], p["yakuhai"], p["seen"]) == ("場風・自風", True, 0)
    assert profile_text(p) == "東 は場風・自風の役牌（生牌、手に 1 枚）"


def test_no_reason_still_gives_reference_facts():
    # 123m 456m 789p 258s E C: 東 と 中 はどちらも孤立した役牌で、形も受け入れも同じ → 説明がつかない。
    # その時も「評価値の差のみ」と正直に出し、切った牌と推奨の牌の素性を添える
    hands = ["123m 456m 789p 258s E", "1379m 1379p 137s ES", "1379m 2468p 137s WN", "2468m 2468s 99p EW N"]
    s = Script(rigged_wall(hands, draws="C"))
    legal = s.legal(0)
    _, ex = explain_discard(s, legal, best="C", actual="E")
    assert ex["reasons"][0] == FALLBACK
    assert ex["reasons"][1] == ("参考: 切った 東 は場風・自風の役牌（生牌、手に 1 枚）。"
                                "推奨の 中 は三元牌の役牌（生牌、手に 1 枚）"), ex["reasons"]


# ---------------------------------------------------------------- 改良（C）
def test_improve_after_draw_on_a_tanki_wait():
    # 副露 4 つで 5p 単騎（5p は 3 枚見え → 受け入れ 1 枚）。手が進まない牌 t を引くと、5p を切って t 単騎に
    # 変えられる（t の残りは 4 − 見え − 引いた 1 枚）。1m は 2 枚見え → 1m 単騎は 1 枚で、入れ替えても 1 枚。
    # 9s は 4 枚見えなので引けない。ほかの 31 種は 3 枚 → 平均 (31×4×3 + 2×1) / (31×4 + 2) = 374/126 ≒ 3.0
    c13 = counts34(["5p"])
    vis = list(c13)
    vis[idx34("5p")] = 3
    vis[idx34("1m")] = 2
    vis[idx34("9s")] = 4
    assert shanten_of(c13, 4) == 0
    r = improve_after_draw(list(c13), vis, 4)
    assert r["base"] == 1
    assert r["best"][idx34("1m")] == 1 and r["best"][idx34("2m")] == 3
    assert idx34("9s") not in r["best"] and idx34("5p") not in r["best"]      # 引けない牌・手が進む牌は数えない
    assert r["avg"] == round(374 / 126, 1)
    assert len(r["tiles"]) == 31 and (idx34("1m"), 2) not in r["tiles"]


# ---------------------------------------------------------------- 七対子・色の数（G）
def test_shanten_routes_and_suit_counts():
    # 11m 33m 55p 77p 99s E W N: 対子 5 つ → 七対子は 1 シャンテン。一般形は 3、国士は 13 − 5 種 − 対子 1 ＝ 7
    assert shanten_routes(counts34(parse("1133m 5577p 99s EWN")), 0) == {"regular": 3, "chiitoi": 1, "kokushi": 7}
    s, _ = first_draw("23m 456m 789p 34s 99s C", "E", "6p")
    assert _suit_counts(s.k, 0, parse("23m 456m 789p 34s 99s C")) == {"萬子": 5, "筒子": 3, "索子": 4, "字牌": 1}


# ---------------------------------------------------------------- LLM に渡す文
def test_longer_reasons_pass_the_number_check():
    """理由の文は LLM に渡す事実の中に入るので、理由をそのまま言い直した文は数字の検査を通る。"""
    s, legal = first_draw("789m 34p 12s 79s EEE S", "S", "W")
    r, ex = explain_discard(s, legal, best="1s", actual="3p")
    review = dict(r, **ex, kyoku="東1局", junme=1)
    src = llm.facts_text(review)
    for line in ex["reasons"]:
        assert f"- {line}" in src
    assert llm.numbers_ok("\n".join(ex["reasons"]), src)
    assert not llm.numbers_ok("6索 を引けば 13 枚になる。", src)        # 渡していない牌と数字は通らない
