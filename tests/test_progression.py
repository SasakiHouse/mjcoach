"""半荘の進み方（連荘・本場・西入・終了）。Mortal の game.rs と同じ判定になっていること。"""
from __future__ import annotations

import helpers  # noqa: F401  (パスの設定)

from mjcoach.game import kyoku_name, next_step, ranks, should_end_before, top_seat


class K:
    def __init__(self, scores, hora=False, renchan=False, abortive=False):
        self.scores = scores
        self.has_hora = hora
        self.can_renchan = renchan or abortive
        self.has_abortive_ryukyoku = abortive


def test_ko_win_moves_on_and_resets_honba():
    assert next_step(0, 2, K([25000] * 4, hora=True)) == (False, 1, 0, False)


def test_oya_win_is_renchan():
    assert next_step(0, 0, K([33000, 22000, 22000, 23000], hora=True, renchan=True)) == (False, 0, 1, True)


def test_exhaustive_draw_oya_noten_moves_on_with_honba():
    assert next_step(3, 1, K([25000] * 4)) == (False, 4, 2, False)


def test_exhaustive_draw_oya_tenpai_is_renchan():
    assert next_step(3, 1, K([25000] * 4, renchan=True)) == (False, 3, 2, True)


def test_abortive_draw_repeats_the_kyoku():
    assert next_step(5, 0, K([25000] * 4, abortive=True)) == (False, 5, 1, False)


def test_tobi_ends_the_game():
    assert next_step(2, 0, K([60000, -1000, 20000, 21000], hora=True))[0] is True
    # ちょうど 0 点は飛びではない
    assert next_step(2, 0, K([59000, 0, 20000, 21000], hora=True))[0] is False


def test_all_last_oya_top_ends():
    # 南 4 局（7）: 親（3 番）が 30000 以上のトップで和了 → 終了
    assert next_step(7, 0, K([20000, 20000, 20000, 40000], hora=True, renchan=True))[0] is True
    # テンパイ流局でも同じ（テンパイやめ）
    assert next_step(7, 0, K([20000, 20000, 20000, 40000], renchan=True))[0] is True


def test_all_last_oya_not_top_continues():
    assert next_step(7, 0, K([20000, 45000, 5000, 30000], hora=True, renchan=True)) == (False, 7, 1, True)


def test_all_last_oya_top_but_under_30000_continues():
    assert next_step(7, 0, K([24000, 24000, 24000, 28000], hora=True, renchan=True)) == (False, 7, 1, True)


def test_west_round_entry_and_sudden_death():
    # 南 4 局が終わって誰も 30000 に届かない → 西 1 局へ
    assert should_end_before(8, [28000, 26000, 24000, 22000], False) is False
    # 誰かが 30000 以上なら終了
    assert should_end_before(8, [30000, 26000, 24000, 20000], False) is True
    # 西入後、連荘中は続ける
    assert should_end_before(9, [31000, 26000, 23000, 20000], True) is False
    # 西 4 局が終わったら、点数に関係なく終了
    assert should_end_before(12, [26000, 26000, 24000, 24000], False) is True
    # 東場・南場の途中では終わらない
    assert should_end_before(5, [60000, 10000, 15000, 15000], False) is False


def test_top_and_ranks_tie_break_by_seat():
    assert top_seat([30000, 30000, 20000, 20000]) == 0
    assert ranks([25000, 30000, 25000, 20000]) == [2, 1, 3, 4]


def test_kyoku_name():
    assert kyoku_name(0) == "東1局" and kyoku_name(7, 2) == "南4局 2本場" and kyoku_name(8) == "西1局"
