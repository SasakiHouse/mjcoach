"""「手牌」ボタン: 相手の手牌は snapshot の peek に入る。見ながら打った手の採点には peeked の印。"""
from mjcoach import session_core as core
from mjcoach.table import TableState


def test_snapshot_msg_has_peek_for_opponents_only():
    t = TableState()
    m = [f"{n}m" for n in range(1, 10)] + ["1p", "2p", "3p", "4p"]
    p = [f"{n}p" for n in range(5, 10)] + [f"{n}s" for n in range(1, 9)]
    s = ["9s", "E", "S", "W", "N", "P", "F", "C", "1m", "2m", "3m", "4m", "5m"]
    z = ["6m", "7m", "8m", "9m", "1p", "2p", "3p", "4p", "5p", "6p", "7p", "8p", "9p"]
    hands = [m, p, s, z]
    ev = {"type": "start_kyoku", "bakaze": "E", "kyoku": 1, "honba": 0, "kyotaku": 0, "oya": 0,
          "dora_marker": "1s", "scores": [25000] * 4, "tehais": hands}
    t.apply(ev)
    msg = core.snapshot_msg(ev, t, 0, ["a", "b", "c", "d"])
    ps = msg["s"]["players"]
    assert "peek" not in ps[0] and ps[0]["tiles"]
    assert sorted(ps[1]["peek"]["tiles"]) == sorted(p) and "tiles" not in ps[1]


def test_mark_peeked():
    r = {"i": 1}
    core.mark_peeked(r, False)
    assert "peeked" not in r
    core.mark_peeked(r, True)
    assert r["peeked"] is True
    core.mark_peeked(None, True)   # 採点が無い時は何もしない
