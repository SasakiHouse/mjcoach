"""和了の点数計算。役・符・翻は PyPI の mahjong に任せる（自作しない）。

ルールは Mortal の卓エンジン（libriichi/src/arena/board.rs, state/agent_helper.rs, algo/point.rs）に合わせる:
  - 喰いタンあり・赤あり・数え役満あり・切り上げ満貫なし
  - 四暗刻単騎・国士十三面・純正九蓮・大四喜は役満 1 倍（別々の役満が重なれば倍になる）
  - 天和・地和は他の役満と重ねず、常に役満 1 倍
  - 嶺上開花と海底は重ならない
"""
from __future__ import annotations

from dataclasses import dataclass, field

from mahjong.hand_calculating.hand import HandCalculator
from mahjong.hand_calculating.hand_config import HandConfig, OptionalRules
from mahjong.meld import Meld

from .tiles import Alloc136, idx34

OPTIONS = OptionalRules(
    has_open_tanyao=True,
    has_aka_dora=True,
    has_double_yakuman=False,
    kazoe_limit=HandConfig.KAZOE_LIMITED,
    kiriage=False,
    fu_for_open_pinfu=True,
    fu_for_pinfu_tsumo=False,
    renhou_as_yakuman=False,
    has_daisharin=False,
    has_daichisei=False,
)

YAKU_JA = {
    0: "門前清自摸和", 1: "立直", 3: "一発", 4: "槍槓", 5: "嶺上開花", 6: "海底摸月", 7: "河底撈魚",
    8: "ダブル立直", 12: "平和", 13: "断幺九", 14: "一盃口", 15: "役牌 白", 16: "役牌 發", 17: "役牌 中",
    18: "自風 東", 19: "自風 南", 20: "自風 西", 21: "自風 北",
    22: "場風 東", 23: "場風 南", 24: "場風 西", 25: "場風 北",
    26: "三色同順", 27: "一気通貫", 28: "混全帯幺九", 29: "混老頭", 30: "対々和", 31: "三暗刻",
    32: "三槓子", 33: "三色同刻", 34: "七対子", 35: "小三元", 36: "混一色", 37: "純全帯幺九",
    38: "二盃口", 39: "清一色",
    100: "国士無双", 101: "九蓮宝燈", 102: "四暗刻", 103: "大三元", 104: "小四喜", 105: "緑一色",
    106: "四槓子", 107: "字一色", 108: "清老頭", 111: "大四喜", 112: "国士無双十三面",
    113: "四暗刻単騎", 114: "純正九蓮宝燈", 115: "天和", 116: "地和",
    120: "ドラ", 121: "赤ドラ", 122: "裏ドラ",
}
_DORA_IDS = (120, 121, 122)


@dataclass
class MeldInfo:
    """副露 1 つ。type は chi / pon / daiminkan / ankan / kakan。"""
    type: str
    tiles: list[str]            # この面子の牌ぜんぶ（3 枚か 4 枚）
    pai: str | None = None      # 鳴いた牌（暗槓は None）
    target: int | None = None   # 誰から鳴いたか

    @property
    def is_kan(self) -> bool:
        return self.type in ("daiminkan", "ankan", "kakan")

    @property
    def opened(self) -> bool:
        return self.type != "ankan"

    def to_json(self) -> dict:
        return {"type": self.type, "tiles": list(self.tiles), "pai": self.pai, "target": self.target}


@dataclass
class HoraDetail:
    """和了 1 つ分の中身。点は本場・供託を含まない素の点。"""
    is_oya: bool
    is_ron: bool
    ron: int = 0          # ロンの点
    tsumo_ko: int = 0     # ツモで子が払う点
    tsumo_oya: int = 0    # ツモで親が払う点（和了者が親なら 0）
    han: int = 0
    fu: int = 0
    yakuman: int = 0      # 役満の倍数（0 = 役満ではない）
    yaku: list[tuple[str, int]] = field(default_factory=list)  # (名前, 翻)
    level: str = ""       # 満貫・跳満など

    @property
    def tsumo_total(self) -> int:
        return self.tsumo_ko * 3 if self.is_oya else self.tsumo_ko * 2 + self.tsumo_oya

    @property
    def base_total(self) -> int:
        return self.ron if self.is_ron else self.tsumo_total

    def to_json(self) -> dict:
        return {
            "is_oya": self.is_oya, "is_ron": self.is_ron, "ron": self.ron,
            "tsumo_ko": self.tsumo_ko, "tsumo_oya": self.tsumo_oya, "han": self.han, "fu": self.fu,
            "yakuman": self.yakuman, "yaku": [list(y) for y in self.yaku], "level": self.level,
            "total": self.base_total,
        }


class ScoringError(Exception):
    pass


def _level_name(han: int, fu: int, yakuman: int, level: str) -> str:
    if yakuman:
        return "役満" if yakuman == 1 else f"{yakuman}倍役満"
    if "kazoe" in level or han >= 13:
        return "数え役満"
    return {"mangan": "満貫", "haneman": "跳満", "baiman": "倍満", "sanbaiman": "三倍満"}.get(level, "")


def fixed_yakuman(is_oya: bool, is_ron: bool, name: str) -> HoraDetail:
    """天和・地和（役満 1 倍で固定）。"""
    d = HoraDetail(is_oya=is_oya, is_ron=is_ron, yakuman=1, han=13, yaku=[(name, 13)], level="役満")
    if is_oya:
        d.ron, d.tsumo_ko, d.tsumo_oya = 48000, 16000, 0
    else:
        d.ron, d.tsumo_ko, d.tsumo_oya = 32000, 8000, 16000
    return d


def calc_hora(
    *,
    concealed: list[str],        # 手の中の牌（ツモ和了ならツモ牌を含む。ロン牌は含めない）
    melds: list[MeldInfo],
    win_tile: str,
    is_ron: bool,
    is_oya: bool,
    bakaze: str,                 # 場風 "E" / "S" / "W"
    jikaze: str,                 # 自風
    dora_markers: list[str],
    ura_markers: list[str],      # リーチしていなければ空
    riichi: bool = False,
    double_riichi: bool = False,
    ippatsu: bool = False,
    rinshan: bool = False,
    chankan: bool = False,
    haitei: bool = False,        # 海底（ツモ）
    houtei: bool = False,        # 河底（ロン）
    tenhou: bool = False,        # 天和か地和（第 1 ツモでの和了）
) -> HoraDetail:
    if tenhou and not is_ron:
        return fixed_yakuman(is_oya, False, "天和" if is_oya else "地和")

    alloc = Alloc136()
    hand_ids: list[int] = []
    win_id = None
    if is_ron:
        hand_ids = alloc.take_all(concealed)
        win_id = alloc.take(win_tile)
        hand_ids.append(win_id)
    else:
        # ツモ牌は手の中にある。同じ牌が複数あっても、どれを和了牌にしても結果は同じ
        for t in concealed:
            n = alloc.take(t)
            hand_ids.append(n)
            if win_id is None and t == win_tile:
                win_id = n
        if win_id is None:
            raise ScoringError(f"ツモ牌 {win_tile} が手に無い: {concealed}")

    lib_melds = []
    all_ids = list(hand_ids)
    for m in melds:
        ids = alloc.take_all(m.tiles)
        all_ids += ids
        if m.type == "chi":
            lib_melds.append(Meld(meld_type=Meld.CHI, tiles=sorted(ids), opened=True))
        elif m.type == "pon":
            lib_melds.append(Meld(meld_type=Meld.PON, tiles=ids, opened=True))
        elif m.type == "daiminkan":
            lib_melds.append(Meld(meld_type=Meld.KAN, tiles=ids, opened=True))
        elif m.type == "kakan":
            lib_melds.append(Meld(meld_type=Meld.SHOUMINKAN, tiles=ids, opened=True))
        elif m.type == "ankan":
            lib_melds.append(Meld(meld_type=Meld.KAN, tiles=ids, opened=False))
        else:
            raise ScoringError(f"知らない副露: {m.type}")

    # ドラ表示牌は、手の牌と番号が重なってもよい（種類だけ見られる）ので別に割り当てる
    dora_ids = [idx34(t) * 4 + 1 for t in dora_markers]
    ura_ids = [idx34(t) * 4 + 1 for t in ura_markers] if riichi else []

    config = HandConfig(
        is_tsumo=not is_ron,
        is_riichi=riichi,
        is_daburu_riichi=double_riichi,
        is_ippatsu=ippatsu,
        is_rinshan=rinshan,
        is_chankan=chankan,
        is_haitei=haitei and not rinshan,
        is_houtei=houtei,
        player_wind=idx34(jikaze),
        round_wind=idx34(bakaze),
        options=OPTIONS,
    )
    res = HandCalculator.estimate_hand_value(
        all_ids, win_id, melds=lib_melds, dora_indicators=dora_ids, config=config,
        ura_dora_indicators=ura_ids,
    )
    if res.error:
        raise ScoringError(
            f"点数計算できない（{res.error}）: 手 {concealed} 副露 {[m.tiles for m in melds]} "
            f"和了牌 {win_tile} ロン={is_ron}"
        )

    is_open = any(m.opened for m in melds)
    yaku_list: list[tuple[str, int]] = []
    yakuman = 0
    for y in res.yaku:
        han = y.han_open if is_open else y.han_closed
        if y.is_yakuman:
            yakuman += max(1, han // 13)
        yaku_list.append((YAKU_JA.get(y.yaku_id, y.name), han))
    if yakuman:
        # 役満の時はドラを数えない
        yaku_list = [(n, h) for (n, h), y in zip(yaku_list, res.yaku) if y.yaku_id not in _DORA_IDS]

    cost = res.cost
    d = HoraDetail(is_oya=is_oya, is_ron=is_ron, han=res.han, fu=res.fu, yakuman=yakuman, yaku=yaku_list)
    d.level = _level_name(res.han, res.fu, yakuman, cost.get("yaku_level", ""))
    if is_ron:
        d.ron = cost["main"]
    elif is_oya:
        d.tsumo_ko = cost["main"]
        d.tsumo_oya = 0
    else:
        d.tsumo_oya = cost["main"]
        d.tsumo_ko = cost["additional"]
    return d
