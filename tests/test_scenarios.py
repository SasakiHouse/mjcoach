"""牌山を仕込んで局を進め、点の受け渡しと進行を確かめる（めったに出ない場面）。"""
from __future__ import annotations

from helpers import Script, parse, remaining_after, rigged_wall

from mjcoach.tiles import is_yaochu


def hora_of(seat, target):
    return {"type": "hora", "actor": seat, "target": target}


def test_double_ron_kyotaku_and_honba_go_to_the_first():
    # 親（0 番）の 5s に、1 番（カンチャン、断幺のみ 40 符 1 翻 = 1300）と
    # 2 番（断幺・平和 30 符 2 翻 = 2000）がロン。2 本場・供託 1 本は放銃者に近い 1 番へ
    hands = ["19m 19p 19s ESWN P 55s", "234m 567m 234p 88p 46s", "345m 678m 567p 22s 34s", "111p 999p 777s WW N F"]
    s = Script(rigged_wall(hands, draws="C", dora="C"), honba=2, kyotaku=1)
    s.discard(0, "5s")
    assert s.legal(1)["hora"] and s.legal(2)["hora"]
    s.act(s1=hora_of(1, 0), s2=hora_of(2, 0))
    assert s.ended
    r1, r2 = s.result(0), s.result(1)
    assert (r1["actor"], r2["actor"]) == (1, 2)
    assert r1["deltas"] == [-1900, 2900, 0, 0]
    assert r2["deltas"] == [-2000, 0, 2000, 0]
    assert s.k.scores == [25000 - 3900, 25000 + 2900, 27000, 25000]
    assert s.k.kyotaku == 0 and s.k.has_hora and not s.k.can_renchan


def _daisangen_setup(draws: str, honba: int = 1) -> Script:
    # 1 番が白・發・中を順にポン。3 枚目（中）を鳴かせた 3 番が包
    hands = [
        "1469m 147p 147s SW P",
        "PP FF CC 23m 99s 19p E",
        "258m 258p 258s NN W F",
        "369m 369p 369s SS N C",
    ]
    s = Script(rigged_wall(hands, draws=draws, dora="1s"), honba=honba)
    s.discard(0, "P")
    s.act(s1={"type": "pon", "actor": 1, "target": 0, "pai": "P", "consumed": ["P", "P"]})
    s.discard(1, "1p")
    s.discard(2, "F")
    s.act(s1={"type": "pon", "actor": 1, "target": 2, "pai": "F", "consumed": ["F", "F"]})
    s.discard(1, "9p")
    s.discard(2)          # ツモ切り
    s.discard(3, "C")
    s.act(s1={"type": "pon", "actor": 1, "target": 3, "pai": "C", "consumed": ["C", "C"]})
    assert s.k.paos[1] == 3
    s.discard(1, "E")
    return s


def test_pao_tsumo_pao_player_pays_all():
    s = _daisangen_setup("7p 7p 8p 8p 6p 6p 6s 4m")
    s.discard(2); s.discard(3); s.discard(0)
    assert s.legal(1)["hora"]
    s.act(s1=hora_of(1, 1))
    r = s.result()
    assert r["detail"]["yakuman"] == 1 and r["pao"] == 3
    assert r["deltas"] == [0, 32300, 0, -32300]


def test_pao_ron_split_half_and_honba_on_pao_player():
    s = _daisangen_setup("7p 7p 8p 8p 1m")
    s.discard(2)          # 1m をツモ切り
    assert s.legal(1)["hora"]
    s.act(s1=hora_of(1, 2))
    assert s.result()["deltas"] == [0, 32300, -16000, -16300]


def test_nagashi_mangan_no_tenpai_payment():
    # 1 番（子）のツモを全部ヤオ九牌にして、全員ツモ切り。鳴きなしで流局
    hands = ["2345m 2345p 2345s 6m", "2345m 2345p 2345s 6p", "2378m 2378p 2378s 6s", "3478m 3478p 3478s 6m"]
    pool = remaining_after(hands)
    yao = [t for t in pool if is_yaochu(t)]
    rest = [t for t in pool if not is_yaochu(t)]
    assert len(yao) == 52
    draws, n = [], 0
    for i in range(70):
        if i % 4 == 1:
            draws.append(yao.pop(0))
        else:
            # 他の人のツモは、鳴かれても困らないよう残りから順に
            draws.append(rest.pop(0) if rest else yao.pop())
        n += 1
    s = Script(rigged_wall(hands, draws=draws, dora=[yao.pop()]))
    s.play_out()
    r = s.result()
    assert r["reason"] == "流し満貫" and r["nagashi"] == [1]
    assert r["deltas"] == [-4000, 8000, -2000, -2000]
    assert not s.k.has_hora


def test_chankan():
    # 1 番が 3m をポンして、あとで 4 枚目を加槓。2 番（12m のペンチャン 3m 待ち）が槍槓
    hands = ["3m 1469p 147s ESWN 9m", "33m 258p 258s EESS 7m", "12m 456p 789p 456s 99s", "6789m 23p 369s WW NN"]
    s = Script(rigged_wall(hands, draws="C C F F 3m", dora="P"))
    s.discard(0, "3m")
    s.act(s1={"type": "pon", "actor": 1, "target": 0, "pai": "3m", "consumed": ["3m", "3m"]})
    s.discard(1, "7m")
    s.discard(2); s.discard(3); s.discard(0)
    lg = s.legal(1)
    kakan = [k for k in lg["kan"] if k["type"] == "kakan"]
    assert kakan
    s.act(s1=kakan[0])
    assert s.legal(2)["hora"], "槍槓できるはず"
    s.act(s2=hora_of(2, 1))
    r = s.result()
    assert "槍槓" in [n for n, _ in r["detail"]["yaku"]]
    assert r["deltas"] == [0, -1300, 1300, 0]
    assert "dora" not in s.types()[2:], "加槓の槓ドラは、槍槓されたらめくらない"


def test_ankan_dora_is_revealed_immediately():
    hands = ["1111m 258p 258s ESW", "2345m 2345p 2345s 9m", "2378m 3478p 2378s 9p", "3478m 3478s 67p 9s N N"]
    s = Script(rigged_wall(hands, draws="C", rinshan="F"))
    lg = s.legal(0)
    ankan = [k for k in lg["kan"] if k["type"] == "ankan"]
    assert ankan
    s.act(s0=ankan[0])
    assert s.types()[:5] == ["start_kyoku", "tsumo", "ankan", "dora", "tsumo"]
    assert s.k.last_tsumo[0] == "F" and s.k.at_rinshan[0]
    assert len(s.k.dora_markers) == 2


def test_daiminkan_dora_is_revealed_at_discard():
    hands = ["1m 258p 258s ESWN PF", "111m 2345p 2345s 99m", "2378m 3478p 2378s 9p", "3478m 3478s 67p 9s N N"]
    s = Script(rigged_wall(hands, draws="C", rinshan="F"))
    s.discard(0, "1m")
    lg = s.legal(1)
    kan = [k for k in lg["kan"] if k["type"] == "daiminkan"]
    assert kan
    s.act(s1=kan[0])
    assert s.types()[-2:] == ["daiminkan", "tsumo"]
    assert len(s.k.dora_markers) == 1
    s.discard(1)
    assert s.types()[-3:] == ["dora", "dahai", "tsumo"]
    assert len(s.k.dora_markers) == 2


def test_tenhou():
    hands = ["123m 456m 789m 11p 23p", "2345m 2345p 2345s 9s", "2378m 3478p 2378s 9p", "3478m 3478s 67p 9s N N"]
    s = Script(rigged_wall(hands, draws="4p"))
    assert s.legal(0)["hora"]
    s.act(s0=hora_of(0, 0))
    r = s.result()
    assert r["detail"]["yaku"] == [["天和", 13]]
    assert r["deltas"] == [48000, -16000, -16000, -16000]
    assert s.k.can_renchan


def test_riichi_stick_and_ippatsu_tsumo():
    # 親がリーチして一発ツモ。リーチ棒 1000 は自分に戻る
    hands = ["234m 567m 234p 67s 99s", "1379m 1379p 137s ES", "1379m 2468p 137s WN", "2468m 2468s 99p EW N"]
    s = Script(rigged_wall(hands, draws="1p C F F 8s", dora="E", ura="E"))
    assert s.legal(0)["reach"]
    s.act(s0={"type": "reach", "actor": 0})
    lg = s.legal(0)
    # リーチ宣言の後は、テンパイが残る牌しか切れない
    assert "1p" in lg["discards"] and "2m" not in lg["discards"] and "9s" not in lg["discards"]
    s.discard(0, "1p")
    s.discard(1); s.discard(2); s.discard(3)
    assert s.k.riichi_accepted[0] and s.k.scores[0] == 24000 and s.k.kyotaku == 1
    assert s.legal(0)["hora"]
    s.act(s0=hora_of(0, 0))
    r = s.result()
    y = dict(r["detail"]["yaku"])
    # 第 1 ツモでのリーチなのでダブル立直になる
    assert {"ダブル立直", "一発", "門前清自摸和", "平和"} <= set(y) and "立直" not in y
    # 5 翻 = 親の満貫 4000 オール。供託 1000 が戻る
    assert r["deltas"] == [12000 + 1000, -4000, -4000, -4000]
    assert s.k.scores[0] == 24000 + 13000


def test_exhaustive_draw_tenpai_payment():
    # 0 番だけテンパイ（23m の両面待ち）で流局 → 3000 点もらう
    hands = ["23m 456m 789m 111p 99s", "1379m 1379p 137s ES", "1379m 2468p 137s WN", "2468m 2468s 99p EW N"]
    pool = remaining_after(hands)
    draws = [t for t in pool if t not in ("1m", "4m")][:70]
    s = Script(rigged_wall(hands, draws=draws))
    s.play_out()
    r = s.result()
    if r["type"] == "ryukyoku" and r["reason"] == "荒牌流局":
        assert r["tenpai"][0]
        n = sum(r["tenpai"])
        want = {1: 3000, 2: 1500, 3: 1000, 4: 0}[n]
        assert r["deltas"][0] == want and sum(r["deltas"]) == 0
        assert s.k.can_renchan
    else:
        raise AssertionError(f"荒牌流局になるはず: {r}")


def test_kuikae_is_forbidden():
    # 45m で 3m をチーしたら、3m と 6m は切れない
    hands = ["3m 1469p 147s ESWN 9m", "345m 6m 258p 258s EES", "1278m 456p 789p 99s 1s", "6789m 23p 369s WW NN"]
    s = Script(rigged_wall(hands, draws="C"))
    s.discard(0, "3m")
    chi =[c for c in s.legal(1)["chi"] if sorted(c["consumed"]) == ["4m", "5m"]]
    assert chi
    s.act(s1=chi[0])
    d = s.legal(1)["discards"]
    assert "3m" not in d and "6m" not in d and "E" in d
