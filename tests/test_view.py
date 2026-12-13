"""画面に送る卓の状態。"""
from __future__ import annotations

import json

from helpers import Script, rigged_wall

from mjcoach.table import mask_event
from mjcoach.view import snapshot

HANDS = ["123m 456m 789p 258s E", "1379m 1379p 137s ES", "1379m 2468p 137s WN", "2468m 2468s 99p EW N"]
NAMES = ["A", "B", "C", "D"]


def test_snapshot_is_a_copy_and_does_not_change_later():
    s = Script(rigged_wall(HANDS, draws="C"))
    s.discard(0)
    before = snapshot(s.k, 0, NAMES)
    frozen = json.dumps(before, ensure_ascii=False)
    s.tsumogiri(6)   # このあと 6 巡ぶん進める
    assert json.dumps(before, ensure_ascii=False) == frozen, "前に作った状態が、後の打牌で書き換わっている"
    after = snapshot(s.k, 0, NAMES)
    assert len(after["players"][0]["kawa"]) > len(before["players"][0]["kawa"])


def test_snapshot_hides_other_hands():
    s = Script(rigged_wall(HANDS, draws="C"))
    snap = snapshot(s.k, 1, NAMES)
    me, other = snap["players"][1], snap["players"][0]
    assert len(me["tiles"]) == 13 and "tiles" not in other and other["count"] == 14 and other["has_tsumo"]
    assert snap["tiles_left"] == 69 and snap["name"] == "東1局"
    revealed = snapshot(s.k, 1, NAMES, reveal=True)
    assert revealed["players"][0]["tsumo"] == "C" and len(revealed["players"][0]["tiles"]) == 13


def test_mask_event_hides_other_tiles():
    ev = {"type": "tsumo", "actor": 2, "pai": "5mr"}
    assert mask_event(ev, 2)["pai"] == "5mr" and mask_event(ev, 0)["pai"] == "?"
    sk = {"type": "start_kyoku", "tehais": [["1m"] * 13, ["2m"] * 13, ["3m"] * 13, ["4m"] * 13]}
    m = mask_event(sk, 3)
    assert m["tehais"][3] == ["4m"] * 13 and m["tehais"][0] == ["?"] * 13 and sk["tehais"][0] == ["1m"] * 13
