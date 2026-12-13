"""画面に送る卓の状態（自分の席から見える範囲だけ）。"""
from __future__ import annotations

from .game import kyoku_name
from .table import TableState
from .tiles import WINDS, dora_of, from34, sort_tiles


def hand_view(table: TableState, seat: int) -> dict:
    """手牌を並べ替え、ツモ牌を分けて返す。"""
    hand = list(table.hands[seat])
    tsumo = table.last_tsumo[seat]
    if tsumo is not None and tsumo in hand:
        hand.remove(tsumo)
    return {"tiles": sort_tiles(hand), "tsumo": tsumo}


def waits_of(state, visible: list[int]) -> dict | None:
    """PlayerState がテンパイなら、待ちの牌と残り枚数（自分から見えている牌を除く）、フリテンかどうか。"""
    if state.shanten != 0:
        return None
    tiles = [[from34(i), max(0, 4 - visible[i])] for i, w in enumerate(state.waits) if w]
    if not tiles:
        return None
    return {"tiles": tiles, "total": sum(n for _, n in tiles), "furiten": bool(state.at_furiten)}


def my_waits(table: TableState, seat: int) -> dict | None:
    """自分が 13 枚（打った後・鳴く前）でテンパイしている時の待ち。"""
    if len(table.hands[seat]) % 3 != 1:
        return None
    from .facts import visible_counts
    return waits_of(table.states[seat], visible_counts(table, seat))


def snapshot(table: TableState, human: int | None, names: list[str], reveal: bool = False) -> dict:
    """卓の状態。human の席以外の手牌は枚数だけ（reveal が真なら全員見せる）。"""
    kyoku = "ESW".index(table.bakaze) * 4 + table.kyoku_num - 1
    players = []
    for s in range(4):
        show = reveal or s == human
        p = {
            "seat": s,
            "name": names[s],
            "wind": WINDS[(s - table.oya) % 4],
            "score": int(table.scores[s]),
            "riichi": table.riichi_accepted[s],
            "riichi_declared": table.riichi_declared[s],
            "melds": [m.to_json() for m in table.melds[s]],
            # 必ず写しを渡す（卓の方はこのあとも書き換わるので、同じリストを渡すと後の打牌が写り込む）
            "kawa": [dict(k) for k in table.kawa[s]],
            "count": len(table.hands[s]),
            "has_tsumo": table.last_tsumo[s] is not None,
        }
        if show:
            p.update(hand_view(table, s))
        players.append(p)
    # 手番: 打牌の直後は次の人、それ以外は直前に動いた人
    if table.last_type == "dahai" and table.last_actor is not None:
        turn = (table.last_actor + 1) % 4
    elif table.last_actor is not None and table.last_type not in ("start_kyoku", "dora", "reach_accepted"):
        turn = table.last_actor
    else:
        turn = table.tsumo_actor
    return {
        "turn": turn,
        "waits": my_waits(table, human) if human is not None else None,
        "kyoku": kyoku,
        "name": kyoku_name(kyoku, table.honba),
        "bakaze": table.bakaze,
        "honba": table.honba,
        "kyotaku": table.kyotaku,
        "oya": table.oya,
        "tiles_left": table.tiles_left,
        "dora_markers": list(table.dora_markers),
        "doras": [dora_of(m) for m in table.dora_markers],
        "players": players,
        "human": human,
        "last": {"type": table.last_type, "actor": table.last_actor, "pai": table.last_pai},
    }
