"""ある席が今できることを、具体的な手の一覧にする。

できる・できないの判定は libriichi の PlayerState（Mortal と同じコード）から取る。
ここでやるのは「チーならどの 2 枚を出すか」のような、牌の組み合わせを並べることだけ。
"""
from __future__ import annotations

from itertools import product

from .table import TableState
from .tiles import MJAI_TILES, akaize, deaka, from34, idx34, is_aka, sort_tiles

# Mortal の行動番号（libriichi/src/consts.rs, agent/mortal.rs）
A_RIICHI, A_CHI_LOW, A_CHI_MID, A_CHI_HIGH, A_PON, A_KAN, A_AGARI, A_RYUKYOKU, A_PASS = 37, 38, 39, 40, 41, 42, 43, 44, 45
ACTION_NAMES = MJAI_TILES + ["リーチ", "チー", "チー", "チー", "ポン", "カン", "和了", "九種九牌", "パス"]


def mask_to_bits(mask) -> int:
    bits = 0
    for i, m in enumerate(mask):
        if m:
            bits |= 1 << i
    return bits


def _variants(hand: list[str], base: str) -> list[str]:
    """手の中にある、種類 base の牌の候補（赤と普通の 5 があれば両方）。"""
    out = []
    aka = akaize(base)
    if aka != base and aka in hand:
        out.append(aka)
    if base in hand:
        out.append(base)
    return out


def legal_actions(table: TableState, seat: int) -> dict | None:
    """席 seat が今できる手。何もできなければ None。

    戻り値の各手は、そのまま卓に返せる Mjai の形（type, actor, …）になっている。
    """
    cans = table.cans[seat]
    if cans is None or not cans.can_act:
        return None
    st = table.states[seat]
    hand = table.hands[seat]
    target = cans.target_actor
    pai = table.last_pai

    _, mask = st.encode_obs(4, False)
    out: dict = {
        "seat": seat,
        "mask_bits": mask_to_bits(mask),
        "discards": [],     # 切れる牌（Mjai の書き方。赤は別の牌として入る）
        "reach": None,
        "hora": None,
        "ryukyoku": None,
        "chi": [],
        "pon": [],
        "kan": [],          # 大明槓・暗槓・加槓
        "pass": bool(cans.can_pass),
        "tsumo_pai": table.last_tsumo[seat],
    }

    if cans.can_discard:
        out["discards"] = [MJAI_TILES[i] for i in range(37) if mask[i]]
    if cans.can_riichi:
        out["reach"] = {"type": "reach", "actor": seat}
    if cans.can_tsumo_agari:
        out["hora"] = {"type": "hora", "actor": seat, "target": seat}
    elif cans.can_ron_agari:
        out["hora"] = {"type": "hora", "actor": seat, "target": target}
    if cans.can_ryukyoku:
        out["ryukyoku"] = {"type": "ryukyoku"}

    if pai is not None and (cans.can_chi_low or cans.can_chi_mid or cans.can_chi_high):
        x = idx34(pai)
        shapes = []
        if cans.can_chi_low:
            shapes.append((x + 1, x + 2))
        if cans.can_chi_mid:
            shapes.append((x - 1, x + 1))
        if cans.can_chi_high:
            shapes.append((x - 2, x - 1))
        for a, b in shapes:
            for ta, tb in product(_variants(hand, from34(a)), _variants(hand, from34(b))):
                out["chi"].append({"type": "chi", "actor": seat, "target": target, "pai": pai, "consumed": [ta, tb]})

    if pai is not None and cans.can_pon:
        base = deaka(pai)
        n_norm = hand.count(base)
        aka = akaize(base)
        has_aka = aka != base and aka in hand
        if has_aka and n_norm >= 1:
            out["pon"].append({"type": "pon", "actor": seat, "target": target, "pai": pai, "consumed": [aka, base]})
        if n_norm >= 2:
            out["pon"].append({"type": "pon", "actor": seat, "target": target, "pai": pai, "consumed": [base, base]})

    if pai is not None and cans.can_daiminkan:
        consumed = sort_tiles([t for t in hand if deaka(t) == deaka(pai)])
        out["kan"].append({"type": "daiminkan", "actor": seat, "target": target, "pai": pai, "consumed": consumed})

    if cans.can_ankan:
        for t in st.ankan_candidates():
            consumed = sort_tiles([h for h in hand if deaka(h) == deaka(t)])
            out["kan"].append({"type": "ankan", "actor": seat, "consumed": consumed})

    if cans.can_kakan:
        for t in st.kakan_candidates():
            mine = [h for h in hand if deaka(h) == deaka(t)]
            meld = next(m for m in table.melds[seat] if m.type == "pon" and deaka(m.tiles[0]) == deaka(t))
            out["kan"].append({"type": "kakan", "actor": seat, "pai": mine[0], "consumed": list(meld.tiles)})

    return out


def probe_state(events: list[dict], seat: int, extra: list[dict] | None = None):
    """局の通知を最初から当て直して、席 seat の PlayerState を作る（「もしこうしたら」を調べる用）。

    PlayerState は複製できないので、通知を流し直す。戻り値は (PlayerState, 最後の通知のあとにできること)。
    """
    from libriichi.state import PlayerState

    from .table import dumps

    st = PlayerState(seat)
    cans = None
    for ev in list(events) + list(extra or []):
        cans = st.update(dumps(ev))
    return st, cans


def riichi_discards(table: TableState, seat: int) -> list[str]:
    """リーチを宣言した場合に切れる牌（テンパイが残る牌）。"""
    st, cans = probe_state(table.events, seat, [{"type": "reach", "actor": seat}])
    if cans is None or not cans.can_discard:
        return []
    _, mask = st.encode_obs(4, False)
    return [MJAI_TILES[i] for i in range(37) if mask[i]]


def reaction_label(r: dict) -> int:
    """返事を Mortal の行動番号にする（mjai-reviewer の to_label と同じ）。槓はどの牌でも 42。"""
    t = r["type"]
    if t == "dahai":
        return MJAI_TILES.index(r["pai"])
    if t == "reach":
        return A_RIICHI
    if t == "chi":
        a, b = sorted(idx34(c) for c in r["consumed"])
        x = idx34(r["pai"])
        if x < a:
            return A_CHI_LOW
        if x < b:
            return A_CHI_MID
        return A_CHI_HIGH
    if t == "pon":
        return A_PON
    if t in ("daiminkan", "ankan", "kakan"):
        return A_KAN
    if t == "hora":
        return A_AGARI
    if t == "ryukyoku":
        return A_RYUKYOKU
    return A_PASS


def kan_label(r: dict) -> int | None:
    """暗槓・加槓で、どの牌を槓したかの番号（kan_select 用）。大明槓は None。"""
    if r["type"] == "ankan":
        return idx34(r["consumed"][0])
    if r["type"] == "kakan":
        return idx34(r["pai"])
    return None


def is_legal(legal: dict | None, r: dict) -> bool:
    """返事 r が、一覧 legal の中にあるか。"""
    t = r["type"]
    if legal is None:
        return t == "none"
    if t == "none":
        return bool(legal["pass"])
    if t == "dahai":
        if r["pai"] not in legal["discards"]:
            return False
        if r.get("tsumogiri") and legal["tsumo_pai"] != r["pai"]:
            return False
        return True
    if t == "reach":
        return legal["reach"] is not None
    if t == "hora":
        return legal["hora"] is not None and legal["hora"]["target"] == r.get("target")
    if t == "ryukyoku":
        return legal["ryukyoku"] is not None
    key = {"chi": "chi", "pon": "pon", "daiminkan": "kan", "ankan": "kan", "kakan": "kan"}.get(t)
    if key is None:
        return False
    for c in legal[key]:
        if c["type"] != t:
            continue
        if t in ("chi", "pon", "daiminkan"):
            if sorted(c["consumed"]) == sorted(r["consumed"]) and c["pai"] == r["pai"]:
                return True
        elif t == "ankan":
            if sorted(c["consumed"]) == sorted(r["consumed"]):
                return True
        elif t == "kakan":
            if deaka(c["pai"]) == deaka(r["pai"]):
                return True
    return False


__all__ = ["legal_actions", "reaction_label", "kan_label", "is_legal", "mask_to_bits", "ACTION_NAMES", "is_aka"]
