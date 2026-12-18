"""コーチ（評価値の読み方・採点）、事実の計算、理由、LLM に渡す文の検査。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from helpers import Script, parse, rigged_wall

from mjcoach import PROJ, llm
from mjcoach.coach import candidates, decode_q, evaluate, hint
from mjcoach.facts import (danger_of, explain, safe_tiles, shanten_of, threats, ukeire, visible_counts)
from mjcoach.legal import A_KAN, A_PASS, A_PON, A_RIICHI, legal_actions
from mjcoach.review_log import next_action
from mjcoach.table import IN_GAME, NONE, TableState
from mjcoach.tiles import MJAI_TILES, counts34, idx34


def meta_for(legal: dict, q_by_label: dict[int, float], default: float = -5.0) -> dict:
    """合法手の一覧から、Mortal の meta と同じ形（mask_bits と詰めた q_values）を作る。"""
    labels = [i for i in range(46) if (legal["mask_bits"] >> i) & 1]
    return {"mask_bits": legal["mask_bits"], "q_values": [q_by_label.get(i, default) for i in labels], "shanten": 1, "at_furiten": False}


# ---------------------------------------------------------------- 評価値の読み方
def test_decode_q_is_compact_in_label_order():
    mask = (1 << 0) | (1 << 5) | (1 << 37) | (1 << 45)
    q = decode_q({"mask_bits": mask, "q_values": [0.1, 0.2, 0.3, 0.4]})
    assert q == {0: 0.1, 5: 0.2, 37: 0.3, 45: 0.4}


def test_decode_q_rejects_wrong_length():
    with pytest.raises(ValueError):
        decode_q({"mask_bits": 0b111, "q_values": [0.1, 0.2]})


def _first_turn() -> tuple[Script, dict]:
    hands = ["123m 456m 789p 258s E", "1379m 1379p 137s ES", "1379m 2468p 137s WN", "2468m 2468s 99p EW N"]
    s = Script(rigged_wall(hands, draws="C"))
    return s, s.legal(0)


def test_evaluate_same_bad_and_minor():
    s, legal = _first_turn()
    e, c, s8 = MJAI_TILES.index("E"), MJAI_TILES.index("C"), MJAI_TILES.index("8s")
    meta = meta_for(legal, {c: 0.5, e: 0.1, s8: -3.0})
    reply = {"type": "dahai", "actor": 0, "pai": "C", "tsumogiri": True, "meta": meta}
    same = evaluate(legal, reply, {"type": "dahai", "actor": 0, "pai": "C", "tsumogiri": True}, 2.0)
    assert same["same"] and not same["bad"] and same["diff"] == 0
    minor = evaluate(legal, reply, {"type": "dahai", "actor": 0, "pai": "E", "tsumogiri": False}, 2.0)
    assert not minor["same"] and not minor["bad"] and minor["diff"] == pytest.approx(0.4)
    bad = evaluate(legal, reply, {"type": "dahai", "actor": 0, "pai": "8s", "tsumogiri": False}, 2.0)
    assert bad["bad"] and bad["diff"] == pytest.approx(3.5)
    assert [x["text"] for x in bad["candidates"][:3]] == ["中 切り", "東 切り", "8索 切り"]
    assert bad["best"]["action"]["pai"] == "C"


def test_evaluate_pass_vs_pon():
    hands = ["1m 258p 258s ESWN PF", "11m 2345p 2345s 99m 7s", "2378m 3478p 2378s 9p", "3478m 3478s 67p 9s N N"]
    s = Script(rigged_wall(hands, draws="C"))
    s.discard(0, "1m")
    legal = s.legal(1)
    assert legal["pon"] and legal["pass"]
    meta = meta_for(legal, {A_PON: 1.0, A_PASS: -2.0})
    reply = dict(legal["pon"][0], meta=meta)
    r = evaluate(legal, reply, NONE, 2.0)
    assert r["bad"] and r["actual"]["kind"] == "pass" and r["best"]["kind"] == "pon"
    r2 = evaluate(legal, reply, legal["pon"][0], 2.0)
    assert r2["same"]


def test_kan_select_replaces_the_kan_value():
    # 1m と 9m の暗槓が両方できる。どちらを槓するかは kan_select の評価値で決まる
    hands = ["1111m 999m 258p 25s E", "2345m 2345p 2345s 7s", "2378m 3478p 2378s 6p", "3478m 3478s 67p 9s N N"]
    s = Script(rigged_wall(hands, draws="9m"))
    legal = s.legal(0)
    assert len([k for k in legal["kan"] if k["type"] == "ankan"]) == 2
    meta = meta_for(legal, {A_KAN: 0.7, MJAI_TILES.index("E"): 0.2})
    meta["kan_select"] = {"mask_bits": (1 << idx34("1m")) | (1 << idx34("9m")), "q_values": [0.9, -1.0]}
    cands = candidates(legal, meta)
    kans = {c["kan_tile"]: c["q"] for c in cands if c["kind"] == "kan"}
    assert kans == {idx34("1m"): 0.9, idx34("9m"): -1.0}
    reply = {"type": "ankan", "actor": 0, "consumed": ["1m"] * 4, "meta": meta}
    r = evaluate(legal, reply, {"type": "ankan", "actor": 0, "consumed": ["9m"] * 4}, 1.0)
    assert r["bad"] and r["diff"] == pytest.approx(1.9)


def test_riichi_label_is_a_candidate():
    hands = ["234m 567m 234p 67s 99s", "1379m 1379p 137s ES", "1379m 2468p 137s WN", "2468m 2468s 99p EW N"]
    s = Script(rigged_wall(hands, draws="1p"))
    legal = s.legal(0)
    meta = meta_for(legal, {A_RIICHI: 2.0, MJAI_TILES.index("1p"): 0.0})
    r = evaluate(legal, {"type": "reach", "actor": 0, "meta": meta},
                 {"type": "dahai", "actor": 0, "pai": "1p", "tsumogiri": True}, 1.5)
    assert r["bad"] and r["best"]["kind"] == "reach"
    ex = explain(s.k, 0, legal, r)
    assert any("リーチ" in x for x in ex["reasons"])


def test_hint_discards_rank_only_discards():
    """アシストの 🔻・▼ に使う「切る牌の上位 3 つ」は、リーチなど打牌でない手を飛ばして並べる。"""
    hands = ["234m 567m 234p 67s 99s", "1379m 1379p 137s ES", "1379m 2468p 137s WN", "2468m 2468s 99p EW N"]
    s = Script(rigged_wall(hands, draws="1p"))
    legal = s.legal(0)
    p1, s9, m2 = MJAI_TILES.index("1p"), MJAI_TILES.index("9s"), MJAI_TILES.index("2m")
    meta = meta_for(legal, {A_RIICHI: 2.0, p1: 1.0, s9: 0.5, m2: 0.2})
    h = hint(legal, {"type": "reach", "actor": 0, "meta": meta})
    assert h["best"]["kind"] == "reach"
    assert [c["tiles"][0] for c in h["discards"]] == ["1p", "9s", "2m"]
    assert all(c["kind"] == "dahai" for c in h["discards"])


# ---------------------------------------------------------------- 事実の計算
def test_shanten_and_ukeire():
    # 123456789m 12p 99p: ペン 3p 待ちのテンパイ（残り 4 枚）
    c = counts34(parse("123456789m 12p 99p"))
    s, total, detail = ukeire(c, counts34(parse("123456789m 12p 99p")), 0)
    assert (s, total, [(t, n) for t, n in detail]) == (0, 4, [(idx34("3p"), 4)])
    # 見えている牌は受け入れから除く
    vis = counts34(parse("123456789m 12p 99p 33p"))
    assert ukeire(c, vis, 0)[1] == 2
    # 副露 1 つ（10 枚）: 七対子・国士は数えない
    assert shanten_of(counts34(parse("123m 2378p 455s")), 1) == 1


def test_tenpai_wait_average_for_one_shanten():
    from mjcoach.facts import tenpai_wait_avg
    # 23m 67m 456p 789p 11s ＋ 孤立の 9s: 1m・4m・5m・8m を引けば、残った両面の 8 枚待ちでテンパイ
    hand = parse("23m 67m 456p 789p 11s 9s")
    c = counts34(hand)
    s, total, detail = ukeire(c, counts34(hand), 0)
    assert s == 1 and total == 16
    assert tenpai_wait_avg(c, counts34(hand), 0, detail) == 8.0
    # 13m 67m …: カン 2m を引くと 5m8m の両面（8 枚）、5m8m を引くとカン 2m（4 枚）→ 平均は 8 より少ない
    hand2 = parse("13m 67m 456p 789p 11s 9s")
    c2 = counts34(hand2)
    s2, _, detail2 = ukeire(c2, counts34(hand2), 0)
    assert s2 == 1 and tenpai_wait_avg(c2, counts34(hand2), 0, detail2) < 6.0


def test_danger_classes():
    vis = [0] * 34
    g = {idx34("4p"), idx34("1s"), idx34("7s")}
    assert danger_of(idx34("4p"), g, vis)["cls"] == "現物"
    assert danger_of(idx34("1p"), g, vis)["cls"] == "スジ"          # 1-4
    assert danger_of(idx34("7p"), g, vis)["cls"] == "スジ"          # 4-7
    assert danger_of(idx34("4s"), g, vis)["cls"] == "スジ（両スジ）"   # 1-4-7 の両方が通っている
    assert danger_of(idx34("5p"), g, vis)["cls"] == "無筋"
    assert danger_of(idx34("4m"), {idx34("1m")}, vis)["cls"] == "片スジ"
    # 壁: 8m が 4 枚見えていれば、9m は両面で当たらない（78 の形が無い）
    wall = [0] * 34
    wall[idx34("8m")] = 4
    assert danger_of(idx34("9m"), set(), wall)["cls"].startswith("壁")
    # 字牌は見えている枚数で
    hv = [0] * 34
    hv[idx34("E")] = 3
    assert "3 枚見え" in danger_of(idx34("E"), set(), hv)["cls"]
    assert danger_of(idx34("5p"), g, vis)["rank"] > danger_of(idx34("1p"), g, vis)["rank"] > danger_of(idx34("4p"), g, vis)["rank"]


def test_threats_safe_tiles_and_danger_reason():
    # 親（0 番）が第 1 ツモでリーチ。1 番から見て、親が切った 1p は現物
    hands = ["234m 567m 234p 67s 99s", "1379m 13p 55p 137s E 5s", "1379m 2468p 137s WN", "2468m 2468s 99p EW N"]
    s = Script(rigged_wall(hands, draws="1p 9s"))
    s.act(s0={"type": "reach", "actor": 0})
    s.discard(0, "1p")
    assert s.turn() == 1
    th = threats(s.k, 1)
    assert [t["kind"] for t in th] == ["riichi"] and "上家" in th[0]["label"] and "親" in th[0]["label"]
    assert idx34("1p") in safe_tiles(s.k, 1, 0)
    vis = visible_counts(s.k, 1)
    assert vis[idx34("1p")] == 2      # 自分の手の 1 枚 ＋ 親の河の 1 枚
    legal = s.legal(1)
    p1, s5 = MJAI_TILES.index("1p"), MJAI_TILES.index("5s")
    meta = meta_for(legal, {p1: 0.3, s5: -4.0})
    r = evaluate(legal, {"type": "dahai", "actor": 1, "pai": "1p", "tsumogiri": False, "meta": meta},
                 {"type": "dahai", "actor": 1, "pai": "5s", "tsumogiri": False}, 2.0)
    ex = explain(s.k, 1, legal, r)
    assert any("リーチに 5索 は無筋" in x and "推奨の 1筒 は現物" in x for x in ex["reasons"]), ex["reasons"]
    assert ex["facts"]["actual"]["danger"][0]["cls"] == "無筋"
    assert ex["facts"]["best"]["danger"][0]["cls"] == "現物"
    # 手の中の現物: 親の河は 1p だけ、手（1379m 13p 55p 137s E 5s ＋ ツモ 9s）の 1p は 1 枚
    assert ex["facts"]["actual"]["danger"][0]["genbutsu_in_hand"] == 1
    assert any("手の中の現物は 1 枚" in x for x in ex["reasons"]), ex["reasons"]


def test_no_reason_is_reported_honestly():
    s, legal = _first_turn()
    e, c = MJAI_TILES.index("E"), MJAI_TILES.index("C")
    # 中 と 東（どちらも孤立した字牌。東は親の役牌）で、受け入れも同じなら説明できない
    meta = meta_for(legal, {c: 0.5, MJAI_TILES.index("9p"): -3.0})
    r = evaluate(legal, {"type": "dahai", "actor": 0, "pai": "C", "tsumogiri": True, "meta": meta},
                 {"type": "dahai", "actor": 0, "pai": "9p", "tsumogiri": False}, 2.0)
    ex = explain(s.k, 0, legal, r)
    assert ex["reasons"], "理由が空になってはいけない"
    assert all(isinstance(x, str) for x in ex["reasons"])


def test_shanten_matches_mortal_on_selfplay_log():
    """事実のシャンテン数（PyPI の mahjong）が、Mortal の PlayerState のシャンテン数と一致すること。"""
    p = PROJ / "logs" / "selfplay" / "selfplay_1000.json"
    if not p.exists():
        pytest.skip("自動対局の牌譜が無い（scripts\\m1_selfplay.py を先に動かす）")
    events = json.loads(p.read_text(encoding="utf-8"))["events"]
    table = None
    checked = 0
    for ev in events:
        if ev["type"] == "start_kyoku":
            table = TableState()
        if ev["type"] not in IN_GAME:
            continue
        table.apply(ev)
        for seat in range(4):
            hand = table.hands[seat]
            if len(hand) % 3 != 1 or table.riichi_accepted[seat]:
                continue
            mine = shanten_of(counts34(hand), len(table.melds[seat]))
            assert mine == table.states[seat].shanten, (ev, seat, hand)
            checked += 1
    assert checked > 1000


# ---------------------------------------------------------------- 牌譜の読み取り
def test_next_action_reads_what_the_player_did():
    legal_call = {"pon": [1], "kan": [], "hora": None, "ryukyoku": None}
    legal_chi_only = {"pon": [], "kan": [], "hora": None, "ryukyoku": None}
    legal_turn = {"pon": [], "kan": [], "hora": None, "ryukyoku": {"type": "ryukyoku"}}
    evs = [{"type": "dora", "dora_marker": "1m"}, {"type": "tsumo", "actor": 2, "pai": "?"}]
    assert next_action(evs, 0, 1, legal_call) == NONE                     # 鳴けたが見送った
    evs = [{"type": "pon", "actor": 3, "target": 0, "pai": "1m", "consumed": ["1m", "1m"]}]
    assert next_action(evs, 0, 1, legal_call) == NONE                     # ポンできたのにしなかった
    assert next_action(evs, 0, 1, legal_chi_only) is None                 # チーは割り込まれて選べなかった
    evs = [{"type": "dahai", "actor": 1, "pai": "1m", "tsumogiri": True}]
    assert next_action(evs, 0, 1, legal_turn)["type"] == "dahai"
    evs = [{"type": "ryukyoku", "deltas": [0, 0, 0, 0]}]
    assert next_action(evs, 0, 1, legal_turn)["type"] == "ryukyoku"
    assert next_action(evs, 0, 1, legal_call) is None
    evs = [{"type": "hora", "actor": 2, "target": 0}, {"type": "hora", "actor": 1, "target": 0}]
    assert next_action(evs, 0, 1, dict(legal_call, hora={"x": 1}))["actor"] == 1
    assert next_action(evs[:1], 0, 1, dict(legal_call, hora={"x": 1})) == NONE   # ロンできたのに見逃した


# ---------------------------------------------------------------- LLM に渡す文と検査
def _review_for_llm() -> dict:
    return {
        "kyoku": "東3局", "junme": 10, "diff": 7.82, "threshold": 2.0,
        "actual": {"text": "3萬 切り"}, "best": {"text": "東 切り"},
        "reasons": ["自分の手は 1シャンテン、推奨なら テンパイ", "下家のリーチに無筋（3萬）。推奨の 東 は字牌（生牌）"],
        "facts": {
            "situation": {"rank": 2, "score": 27000, "all_last": False},
            "threats": ["下家のリーチ"],
            "actual": {"kind": "dahai", "shanten": 1, "ukeire": 12, "dora_after": 1,
                       "danger": [{"seat": 1, "label": "下家のリーチ", "cls": "無筋", "rank": 5}]},
            "best": {"kind": "dahai", "shanten": 0, "ukeire": 6, "dora_after": 1,
                     "danger": [{"seat": 1, "label": "下家のリーチ", "cls": "字牌（生牌）", "rank": 3}],
                     "value_dama": {"min": 2600, "max": 5200}},
        },
    }


def test_facts_text_contains_only_given_facts():
    text = llm.facts_text(_review_for_llm())
    for must in ("東3局", "3萬 切り", "東 切り", "7.82", "1シャンテン", "テンパイ", "12 枚", "6 枚", "無筋", "2600〜5200 点"):
        assert must in text, must


def test_llm_output_with_unknown_numbers_is_rejected():
    src = llm.facts_text(_review_for_llm())
    assert llm.numbers_ok("3萬は無筋で危険です。推奨の東ならテンパイで、受け入れは 6 枚あります。", src)
    assert llm.numbers_ok("３萬は危険です。", src)                       # 全角の数字も同じに扱う
    assert not llm.numbers_ok("受け入れは 8 枚あります。", src)           # 渡していない数字
    assert not llm.numbers_ok("5筒を切るべきでした。", src)               # 渡していない牌
    assert not llm.numbers_ok("満貫 8000 点が見込めます。", src)
