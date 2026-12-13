"""点数計算（役・符・翻は PyPI の mahjong。こちらはルールの設定と点の受け渡し）。"""
from __future__ import annotations

from helpers import parse

from mjcoach.scoring import MeldInfo, calc_hora


def hora(hand: str, win: str, *, ron: bool, oya: bool = False, melds=None, bakaze="E", jikaze=None,
         dora="", ura="", **flags):
    concealed = parse(hand)
    if not ron:
        concealed = concealed + [parse(win)[0]]
    return calc_hora(
        concealed=concealed, melds=melds or [], win_tile=parse(win)[0], is_ron=ron, is_oya=oya,
        bakaze=bakaze, jikaze=jikaze or ("E" if oya else "S"),
        dora_markers=parse(dora), ura_markers=parse(ura), **flags,
    )


def names(d):
    return [n for n, _ in d.yaku]


def test_riichi_tsumo_pinfu_ko():
    d = hora("234m 567m 234p 67s 99s", "5s", ron=False, riichi=True, dora="E")
    assert (d.han, d.fu) == (3, 20)
    assert (d.tsumo_ko, d.tsumo_oya) == (700, 1300)
    assert d.tsumo_total == 2700


def test_oya_mangan_ron():
    # 立直・断幺・平和・ドラ 2
    d = hora("234m 456m 345p 67s 88s", "5s", ron=True, oya=True, riichi=True, dora="7s")
    assert d.han == 5 and d.ron == 12000 and d.level == "満貫"


def test_chiitoitsu():
    d = hora("11m 33m 55p 77p 99s EE P", "P", ron=True, dora="1s")
    assert (d.han, d.fu, d.ron) == (2, 25, 1600)


def test_kuitan_30fu():
    melds = [MeldInfo("pon", parse("222m"), "2m", 0)]
    d = hora("345p 678s 44s 67m", "8m", ron=True, melds=melds, dora="E")
    assert names(d) == ["断幺九"]
    assert (d.han, d.fu, d.ron) == (1, 30, 1000)


def test_aka_and_ura_dora():
    # 立直・断幺・平和 ＋ 赤 1 ＋ 裏 2（裏ドラ表示 7s → 8s が 2 枚）
    d = hora("234m 406m 345p 67s 88s", "5s", ron=True, riichi=True, dora="E", ura="7s")
    assert dict(d.yaku)["赤ドラ"] == 1 and dict(d.yaku)["裏ドラ"] == 2
    assert d.han == 6 and d.ron == 12000 and d.level == "跳満"


def test_ura_not_counted_without_riichi():
    d = hora("234m 456m 345p 67s 88s", "5s", ron=True, dora="E", ura="7s")
    assert "裏ドラ" not in names(d) and d.han == 2


def test_kokushi_single_yakuman_even_with_13_waits():
    d = hora("19m 19p 19s ESWNPFC", "1m", ron=True)
    assert d.yakuman == 1 and d.ron == 32000


def test_suuankou_tanki_is_single_yakuman():
    d = hora("111m 222m 333p 444s 5s", "5s", ron=True)
    assert d.yakuman == 1 and d.ron == 32000


def test_two_different_yakuman_stack():
    melds = [MeldInfo("pon", parse("PPP"), "P", 0), MeldInfo("pon", parse("FFF"), "F", 2)]
    d = hora("CCC EEE S", "S", ron=True, melds=melds)
    assert d.yakuman == 2 and d.ron == 64000
    assert set(names(d)) == {"大三元", "字一色"}


def test_kazoe_yakuman():
    # 清一色 6・二盃口 3・断幺 1・平和 1・立直 1・ドラ 2 = 14 翻
    d = hora("2233445566778m", "8m", ron=True, riichi=True, dora="1m")
    assert d.han >= 13 and d.yakuman == 0 and d.ron == 32000 and d.level == "数え役満"


def test_tenhou_is_always_single_yakuman():
    # 天和は他の役満（ここでは四暗刻）と重ねない
    d = hora("111m 222m 333p 444s 5s", "5s", ron=False, oya=True, tenhou=True)
    assert d.yakuman == 1 and d.tsumo_ko == 16000 and names(d) == ["天和"]
    d2 = hora("111m 222m 333p 444s 5s", "5s", ron=False, oya=False, tenhou=True)
    assert (d2.tsumo_ko, d2.tsumo_oya) == (8000, 16000) and names(d2) == ["地和"]


def test_double_wind_pair_is_4fu():
    # 東場の東家。暗刻 8 ＋ 門前ロン 10 ＋ 連風牌の雀頭 4 = 42 → 50 符（雀頭が 2 符なら 40 符）
    d = hora("111m 456m 789p 23s EE", "4s", ron=True, oya=True, riichi=True, bakaze="E", jikaze="E", dora="5p")
    assert (d.han, d.fu, d.ron) == (1, 50, 2400)


def test_rinshan_and_haitei_do_not_stack():
    melds = [MeldInfo("daiminkan", parse("9999m"), "9m", 0)]
    d = hora("123p 456p 789s 2s", "2s", ron=False, melds=melds, rinshan=True, haitei=True, dora="E")
    assert "嶺上開花" in names(d) and "海底摸月" not in names(d)


def test_houtei_and_ippatsu_flags():
    d = hora("234m 567m 234p 67s 99s", "5s", ron=True, riichi=True, ippatsu=True, houtei=True, dora="E")
    assert {"立直", "一発", "河底撈魚", "平和"} <= set(names(d)) and d.han == 4


def test_double_riichi():
    d = hora("234m 567m 234p 67s 99s", "5s", ron=True, riichi=True, double_riichi=True, dora="E")
    assert "ダブル立直" in names(d) and "立直" not in names(d) and d.han == 3
