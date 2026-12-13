"""理由の材料になる「事実」を計算し、差の大きい項目から定型文にする（M4。2026-12-13 に具体的な文へ作り直し）。

決まり:
  - 先に事実を計算する（自分の手と推奨の手の両方）。牌の計算は必ずここでやり、LLM にはさせない
  - 文に出す牌・枚数・形・点は、全部その局面から計算したものだけ。計算していない優劣は書かない
  - 説明がつかない時は、無理に理由を作らず「評価値の差のみ」とする（その時も「参考」の事実は添える）
  - シャンテン数と点数は PyPI の mahjong、合法手は libriichi。ここで自作するのは数え上げだけ

事実の項目:
  シャンテン数（打牌の前と後）/ 受け入れ（牌ごとの残り枚数）/ 切った牌の手の中での形（対子・暗刻・順子・
  両面・カンチャン・ペンチャン・孤立牌、あいまいな時は「つながっている牌」）/ 改良（引けば受け入れを増やせる牌）/
  牌の素性（字牌の種類と見えている枚数、数牌の位置、ターツになる牌、ドラ）/ 七対子のシャンテン数 /
  放銃の危険度（現物・スジ・壁・無筋。誰のリーチ・仕掛けに対してか。手の中の現物の枚数）/
  打点の見込み（ドラ・役・リーチかダマか）/ 鳴いた後の役の見込み / 点数状況（着順・点差・オーラス）
"""
from __future__ import annotations

from functools import lru_cache

from mahjong.shanten import Shanten

from .scoring import ScoringError, calc_hora
from .table import TableState
from .tiles import counts34, deaka, dora_of, from34, idx34, is_aka, ja

REL = {1: "下家", 2: "対面", 3: "上家"}
FALLBACK = "評価値の差のみ（牌効率・危険度・打点では説明がつかない）"

# 直す入口: 理由を出すかどうかの境目
UKEIRE_MIN_DIFF = 4        # 受け入れ枚数の差がこれ以上なら理由にする
UKEIRE_MIN_RATIO = 0.15    # または、差が多い方の 15% 以上
WAIT_AVG_MIN_DIFF = 1.5    # 1 シャンテンで、テンパイ時の待ちの平均枚数の差がこれ以上なら理由にする
DANGER_GAP = 2.0           # 危険度の段階の差がこれ以上なら理由にする
VALUE_MIN_RATIO = 1.5      # 打点の差（倍率）がこれ以上なら理由にする
IMPROVE_NEAR_RATIO = 0.1   # 改良を比べるのは、受け入れの差が 2 枚以下か、多い方の 10% 以下の時だけ
IMPROVE_MIN_DIFF = 1.0     # 改良（手が進まない牌を引いた後に持てる受け入れの平均）の差がこれ以上なら理由にする
IMPROVE_MIN_RATIO = 0.04   # かつ、差が多い方の 4% 以上
IMPROVE_MAIN_DIFF = 2.0    # 改良の差がこれ以上で、
IMPROVE_MAIN_RATIO = 0.08  # かつ多い方の 8% 以上なら「理由」。それより小さい差は「参考」として添えるだけ
SUIT_MAIN_MIN = 7          # 打牌で 1 色が無くなる時、一番多い色がこの枚数以上で、
SUIT_MIN_TILES = 9         # その色と字牌でこの枚数以上なら「色が無くなる」と言う（染め手の形）
STRONG_REASON = 20         # この点以上の理由が無い時だけ、重い「改良」の計算をする
MAX_REASONS = 4            # 理由は大事な順にこの数まで（点数状況の行も含む）
LIST_TILES = 3             # 文に並べる牌の種類の数（残り枚数の多い順）


# ------------------------------------------------------------------ 基本の数え上げ
@lru_cache(maxsize=400_000)
def _shanten_cached(key: tuple, closed: bool) -> int:
    return Shanten.calculate_shanten(key, use_chiitoitsu=closed, use_kokushi=closed)


def shanten_of(c34: list[int], n_melds: int) -> int:
    """シャンテン数（PyPI の mahjong）。同じ手は覚えておいて使い回す。"""
    return _shanten_cached(tuple(c34), n_melds == 0)


def shanten_routes(c34: list[int], n_melds: int) -> dict:
    """形ごとのシャンテン数（一般形・七対子・国士無双。七対子と国士は門前で 13 枚以上の時だけ）。"""
    out = {"regular": Shanten.calculate_shanten_for_regular_hand(c34)}
    if n_melds == 0 and sum(c34) >= 13:
        out["chiitoi"] = Shanten.calculate_shanten_for_chiitoitsu_hand(c34)
        out["kokushi"] = Shanten.calculate_shanten_for_kokushi_hand(c34)
    return out


def shanten_text(s: int) -> str:
    if s < 0:
        return "和了形"
    return "テンパイ" if s == 0 else f"{s}シャンテン"


def visible_counts(table: TableState, seat: int) -> list[int]:
    """席 seat から見えている牌の枚数（自分の手・全員の副露・全員の河・ドラ表示牌）。"""
    v = counts34(table.hands[seat])
    for s in range(4):
        for m in table.melds[s]:
            for t in m.tiles:
                v[idx34(t)] += 1
        for k in table.kawa[s]:
            if not k["called"]:      # 鳴かれた牌は副露の方で数えている
                v[idx34(k["pai"])] += 1
    for t in table.dora_markers:
        v[idx34(t)] += 1
    return v


def ukeire(c13: list[int], visible: list[int], n_melds: int) -> tuple[int, int, list[tuple[int, int]]]:
    """(シャンテン数, 受け入れ枚数, [(牌の番号, 残り枚数)…])。c13 は打牌後の手。"""
    base = shanten_of(c13, n_melds)
    total = 0
    detail = []
    for t in range(34):
        if c13[t] >= 4:
            continue
        c13[t] += 1
        better = shanten_of(c13, n_melds) < base
        c13[t] -= 1
        if better:
            left = max(0, 4 - visible[t])
            detail.append((t, left))
            total += left
    return base, total, detail


def tenpai_wait_avg(c13: list[int], visible: list[int], n_melds: int, detail: list[tuple[int, int]]) -> float | None:
    """1 シャンテンの手が、テンパイした時に何枚待ちになるか（平均）。

    受け入れの牌を 1 枚引いたと仮定し、一番待ちが多くなる打牌を選んだ時の待ちの枚数を、
    その牌の残り枚数で重みを付けて平均する。待ちの良し悪し（両面か愚形か）の目安になる。
    """
    acc = 0.0
    weight = 0
    for t, left in detail:
        if left <= 0:
            continue
        c13[t] += 1
        vis = list(visible)
        vis[t] += 1
        best = 0
        for d in range(34):
            if c13[d] == 0:
                continue
            c13[d] -= 1
            s, uke, _ = ukeire(c13, vis, n_melds)
            c13[d] += 1
            if s == 0 and uke > best:
                best = uke
        c13[t] -= 1
        acc += left * best
        weight += left
    return round(acc / weight, 1) if weight else None


def improve_after_draw(c13: list[int], visible: list[int], n_melds: int) -> dict:
    """改良: 次の 1 枚で手が進まなかった時に、1 枚入れ替えて持てる受け入れ。

    手が進まない牌 t（残りがある牌だけ）を引いたと仮定し、同じシャンテン数のまま一番受け入れが多くなる
    1 枚を切った時の受け入れ枚数 best[t] を数える（引いた牌をそのまま切れば今の受け入れなので、best[t] は
    今の受け入れ以上）。avg はそれを t の残り枚数で重みを付けた平均、tiles は今より受け入れが増える牌。
    重いので、ほかに理由が付かない時だけ呼ぶ。

    メモ: 依頼の最初の案「受け入れが増える牌の枚数」は、悪い形ほど増える牌が多くなり、実際の局面で
    Mortal の推奨と逆を向くことが多かった（_cache\\probe_improve2.py。推奨の方が多い 8 件・逆 17 件）。
    この平均は推奨と同じ向きが多い（24 件・逆 8 件）ので、こちらを使う。
    """
    base_s, base_uke, _ = ukeire(c13, visible, n_melds)
    best: dict[int, int] = {}
    acc = weight = 0
    for t in range(34):
        left = 4 - visible[t]
        if left <= 0 or c13[t] >= 4:
            continue
        c13[t] += 1
        if shanten_of(c13, n_melds) < base_s:      # 引けば手が進む牌（受け入れ）は数えない
            c13[t] -= 1
            continue
        vis = list(visible)
        vis[t] += 1
        top = 0
        for d in range(34):
            if c13[d] == 0:
                continue
            c13[d] -= 1
            if shanten_of(c13, n_melds) == base_s:
                top = max(top, ukeire(c13, vis, n_melds)[1])
            c13[d] += 1
        c13[t] -= 1
        best[t] = top
        acc += left * top
        weight += left
    tiles = [(t, 4 - visible[t]) for t, v in best.items() if v > base_uke]
    return {"base": base_uke, "avg": round(acc / weight, 1) if weight else float(base_uke),
            "best": best, "tiles": tiles}


# ------------------------------------------------------------------ 牌の形と素性
def _same_suit(t: int, u: int) -> bool:
    return 0 <= u < 27 and t < 27 and u // 9 == t // 9


def _neighbors(c: list[int], t: int) -> list[int]:
    """手の中で、同じ色の ±2 以内にある牌（t 自身は除く）。"""
    if t >= 27:
        return []
    return [t + d for d in (-2, -1, 1, 2) if _same_suit(t, t + d) and c[t + d] > 0]


def _group(c: list[int], t: int) -> list[int]:
    """同じ色で、間が 2 以下でつながっている手の牌のまとまり（牌の番号、重なりなし）。"""
    if t >= 27:
        return [t]
    members = {t}
    stack = [t]
    while stack:
        x = stack.pop()
        for u in _neighbors(c, x):
            if u not in members:
                members.add(u)
                stack.append(u)
    return sorted(members)


def tile_role(c: list[int], t: int) -> dict:
    """手 c（打牌の前）の中で、牌 t がどういう形の牌か。形だけを数える（あいまいな時は決めつけない）。

    kind: isolated（孤立牌）/ pair（対子）/ triplet（暗刻）/ quad（4 枚）/ ryanmen・penchan・kanchan（ターツ）/
          shuntsu（順子）/ connected（複合形。±2 以内の牌とつながっている、とだけ言う）
    """
    n = c[t]
    nb = _neighbors(c, t)
    role: dict = {"tile": from34(t), "count": n, "neighbors": [from34(u) for u in nb]}
    if n >= 2:
        role["kind"] = {2: "pair", 3: "triplet"}.get(n, "quad")
        return role
    if not nb:
        role["kind"] = "isolated"
        return role
    g = _group(c, t)
    if len(g) == 2 and all(c[u] == 1 for u in g):
        lo, hi = g
        role["shape"] = [from34(lo), from34(hi)]
        if hi - lo == 2:
            role.update(kind="kanchan", waits=[from34(lo + 1)])
        elif lo % 9 == 0:
            role.update(kind="penchan", waits=[from34(lo + 2)])
        elif hi % 9 == 8:
            role.update(kind="penchan", waits=[from34(hi - 2)])
        else:
            role.update(kind="ryanmen", waits=[from34(lo - 1), from34(hi + 1)])
        return role
    if len(g) == 3 and g[2] - g[0] == 2 and all(c[u] == 1 for u in g):
        role.update(kind="shuntsu", shape=[from34(u) for u in g])
        return role
    role["kind"] = "connected"
    return role


_TAATSU_JA = {"ryanmen": "両面", "penchan": "ペンチャン", "kanchan": "カンチャン"}


def _jn(tiles: list[str]) -> str:
    return "・".join(ja(t) for t in tiles)


def role_text(r: dict, short: bool = False) -> str:
    """形の名前。short は「〜の 1 枚」の言い方（推奨の牌の説明に使う）。"""
    k = r["kind"]
    if k == "isolated":
        return "孤立牌"
    if k in ("pair", "triplet", "quad"):
        name = {"pair": "対子", "triplet": "暗刻", "quad": "4 枚"}[k]
        s = f"{name}の 1 枚" if short else name
        if r["neighbors"]:
            s += f"（{_jn(r['neighbors'])} ともつながっている）"
        return s
    if k in _TAATSU_JA:
        s = f"{_jn(r['shape'])} の{_TAATSU_JA[k]}"
        return s + ("の 1 枚" if short else f"（{_jn(r['waits'])} 待ち）")
    if k == "shuntsu":
        return f"{_jn(r['shape'])} の順子" + ("の 1 枚" if short else "")
    return f"{_jn(r['neighbors'])} とつながっている牌"


def _cut_clause(pai: str, r: dict, route: dict | None) -> str:
    """「〇〇 を切ると、」の部分（その牌が手の中でどういう牌だったかを言う）。"""
    p = ja(pai)
    k = r["kind"]
    if route and route.get("main") == "chiitoi" and k in ("pair", "triplet", "quad"):
        return f"七対子の形（対子 {route['pairs']} つ）で {p} の対子を崩すと、"
    if route and route.get("main") == "kokushi":
        return f"国士無双の形で {p} を切ると、"
    if k in _TAATSU_JA:
        return f"{p} を切ると {role_text(r)}が無くなり、"
    if k == "shuntsu":
        return f"{p} を切ると {_jn(r['shape'])} の順子が崩れ、"
    if k == "pair":
        return f"{p} の対子を崩すと、"
    if k == "triplet":
        return f"{p} の暗刻を崩すと、"
    if k == "quad":
        return f"4 枚ある {p} を切ると、"
    if k == "connected":
        return f"{_jn(r['neighbors'])} とつながっている {p} を切ると、"
    return f"孤立牌の {p} を切ると、"


def tile_profile(table: TableState, seat: int, c14: list[int], pai: str, visible: list[int]) -> dict:
    """切る牌の素性（参考の事実）: 字牌の種類と見えている枚数、数牌の位置とターツになる牌、ドラ。"""
    t = idx34(pai)
    doras = [idx34(dora_of(m)) for m in table.dora_markers]
    p: dict = {"tile": pai, "in_hand": c14[t], "seen": max(0, visible[t] - c14[t]),
               "dora": doras.count(t), "aka": is_aka(pai), "role": tile_role(c14, t)}
    if t >= 27:
        b = from34(t)
        if b in ("P", "F", "C"):
            p["jihai"] = "三元牌"
        else:
            winds = [w for w, ok in (("場風", b == table.bakaze), ("自風", b == table.jikaze(seat))) if ok]
            p["jihai"] = "・".join(winds) if winds else "役にならない風"
        p["yakuhai"] = p["jihai"] != "役にならない風"
        return p
    n = t % 9 + 1
    p["pos"] = "端" if n in (1, 9) else "端寄り" if n in (2, 8) else "真ん中"
    if p["role"]["kind"] == "isolated":
        draws = [t + d for d in (-2, -1, 1, 2) if _same_suit(t, t + d) and visible[t + d] < 4]
        p["taatsu_draws"] = [from34(u) for u in draws]
        p["near_dora"] = [from34(u) for u in draws if u in doras]
    return p


def seen_text(p: dict) -> str:
    """字牌などの見えている枚数（自分の手の分は別に言う）。"""
    return "生牌" if p["seen"] == 0 else f"場に {p['seen']} 枚見え"


def profile_text(p: dict) -> str:
    """素性の文（「X は〜」）。"""
    name = ja(p["tile"])
    tags = (["ドラ"] if p["dora"] else []) + (["赤"] if p["aka"] else [])
    if "jihai" in p:
        kind = f"{p['jihai']}の役牌" if p["yakuhai"] else "役にならない字牌"
        kind += {"pair": "の対子", "triplet": "の暗刻", "quad": "（4 枚）"}.get(p["role"]["kind"], "")
        parts = [seen_text(p), "手に %d 枚" % p["in_hand"]] + tags
        return f"{name} は{kind}（{'、'.join(parts)}）"
    r = p["role"]
    if r["kind"] == "isolated":
        s = f"{name} は{p['pos']}の孤立牌"
        if p.get("taatsu_draws"):
            s += f"で、{_jn(p['taatsu_draws'])} を引けばターツになる"
        if p.get("near_dora"):
            tags.append(f"{_jn(p['near_dora'])} はドラ")
    elif r["kind"] in ("pair", "triplet", "quad"):
        s = f"{name} は{role_text(r, short=True)}"
    elif r["kind"] == "connected":
        s = f"{name} は{p['pos']}の牌で、{_jn(r['neighbors'])} とつながっている"
    else:
        s = f"{name} は{p['pos']}の牌で、{role_text(r, short=True)}"
    if tags:
        s += "（" + "・".join(tags) + "）"
    return s


# ------------------------------------------------------------------ 危険度
def threats(table: TableState, seat: int) -> list[dict]:
    """警戒する相手: リーチ者と、2 つ以上鳴いている人。"""
    out = []
    for o in range(4):
        if o == seat:
            continue
        opened = sum(1 for m in table.melds[o] if m.opened)
        if table.riichi_declared[o]:
            kind, label = "riichi", "リーチ"
        elif opened >= 2:
            kind, label = "open", f"{opened}副露"
        else:
            continue
        who = REL[(o - seat) % 4] + ("（親）" if o == table.oya else "")
        out.append({"seat": o, "kind": kind, "who": who, "label": f"{who}の{label}"})
    return out


def safe_tiles(table: TableState, seat: int, o: int) -> set[int]:
    """相手 o に対する現物（o が切った牌、o のリーチ後に通った牌、o の直前の打牌以降に通った牌）。"""
    g = {idx34(k["pai"]) for k in table.kawa[o]}
    after_riichi = False
    since_last: set[int] = set()
    for ev in table.events:
        t = ev["type"]
        if t == "reach" and ev["actor"] == o:
            after_riichi = True
        elif t == "dahai":
            if ev["actor"] == o:
                since_last = set()
            else:
                since_last.add(idx34(ev["pai"]))
                if after_riichi:
                    g.add(idx34(ev["pai"]))
    return g | since_last


def danger_of(tile: int, genbutsu: set[int], visible: list[int]) -> dict:
    """牌（番号 0〜33）の、ある相手に対する危険度。rank は 0（安全）〜5（危険）。"""
    if tile in genbutsu:
        return {"cls": "現物", "rank": 0.0}
    if tile >= 27:
        v = visible[tile]
        if v >= 4:
            return {"cls": "字牌（4 枚見え）", "rank": 0.2}
        # 見えている枚数は自分の手の分も入れて数える（切る牌は手にあるので、1 枚なら誰も切っていない生牌）
        if v == 3:
            return {"cls": "字牌（手と場で 3 枚見え、単騎のみ）", "rank": 1.0}
        if v == 2:
            return {"cls": "字牌（手と場で 2 枚見え）", "rank": 2.0}
        return {"cls": "字牌（生牌）" if v <= 1 else "字牌", "rank": 3.0}
    n = tile % 9 + 1
    base = tile - (n - 1)

    def seen4(k: int) -> bool:
        return visible[base + k - 1] >= 4

    # この牌で当たる両面の形: 下の形（n-2, n-1）と上の形（n+1, n+2）
    patterns = []
    if n >= 4:
        patterns.append((n - 2, n - 1))
    if n <= 6:
        patterns.append((n + 1, n + 2))
    if patterns and all(seen4(a) or seen4(b) for a, b in patterns):
        return {"cls": "壁（両面なし）", "rank": 1.0}
    lo = (base + n - 4) in genbutsu if n >= 4 else None
    hi = (base + n + 2) in genbutsu if n <= 6 else None
    if n <= 3:
        if hi:
            return {"cls": "スジ", "rank": 1.5 if n == 1 else 2.0}
    elif n >= 7:
        if lo:
            return {"cls": "スジ", "rank": 1.5 if n == 9 else 2.0}
    else:
        if lo and hi:
            return {"cls": "スジ（両スジ）", "rank": 2.0}
        if lo or hi:
            return {"cls": "片スジ", "rank": 4.0}
    return {"cls": "無筋", "rank": 4.5 if n in (1, 9) else 5.0}


# ------------------------------------------------------------------ 打点
def dora_count(table: TableState, seat: int, hand: list[str]) -> int:
    doras = [idx34(dora_of(m)) for m in table.dora_markers]
    tiles = list(hand) + [t for m in table.melds[seat] for t in m.tiles]
    n = sum(1 for t in tiles if is_aka(t))
    for t in tiles:
        n += doras.count(idx34(t))
    return n


def tenpai_value(table: TableState, seat: int, hand13: list[str], waits: list[int], riichi: bool) -> dict:
    """テンパイの手の、待ちごとのロンの点。役が無くて和了れない待ちは None。"""
    values = {}
    for w in waits:
        try:
            d = calc_hora(
                concealed=list(hand13), melds=table.melds[seat], win_tile=from34(w), is_ron=True,
                is_oya=seat == table.oya, bakaze=table.bakaze, jikaze=table.jikaze(seat),
                dora_markers=table.dora_markers, ura_markers=[], riichi=riichi,
            )
            values[w] = d.ron
        except (ScoringError, ValueError):
            values[w] = None
    pts = [v for v in values.values() if v]
    return {"values": values, "min": min(pts) if pts else 0, "max": max(pts) if pts else 0,
            "no_yaku": [w for w, v in values.items() if v is None]}


def situation(table: TableState, seat: int) -> dict:
    scores = table.scores
    order = sorted(range(4), key=lambda i: (-scores[i], i))
    rank = order.index(seat) + 1
    kyoku = "ESW".index(table.bakaze) * 4 + table.kyoku_num - 1
    all_last = kyoku >= 7
    up = scores[order[rank - 2]] - scores[seat] if rank > 1 else None
    down = scores[seat] - scores[order[rank]] if rank < 4 else None
    return {"rank": rank, "score": scores[seat], "to_above": up, "to_below": down, "all_last": all_last,
            "is_oya": seat == table.oya, "kyotaku": table.kyotaku, "honba": table.honba}


# ------------------------------------------------------------------ 手ごとの事実
def _is_menzen(table: TableState, seat: int) -> bool:
    return not any(m.opened for m in table.melds[seat])


SUIT_NAMES = ("萬子", "筒子", "索子")


def _suit_counts(table: TableState, seat: int, concealed: list[str]) -> dict:
    """手と副露の牌を、色ごと（萬子・筒子・索子）と字牌に数える。"""
    tiles = list(concealed) + [t for m in table.melds[seat] for t in m.tiles]
    out = {name: 0 for name in SUIT_NAMES}
    out["字牌"] = 0
    for t in tiles:
        i = idx34(t)
        out["字牌" if i >= 27 else SUIT_NAMES[i // 9]] += 1
    return out


def _yaochu_left(table: TableState, seat: int, concealed: list[str]) -> list[str]:
    """手と副露に残るヤオ九牌（1・9・字牌）の種類。"""
    tiles = list(concealed) + [t for m in table.melds[seat] for t in m.tiles]
    return [from34(i) for i in sorted({idx34(t) for t in tiles}) if i >= 27 or i % 9 in (0, 8)]


def _discard_facts(table: TableState, seat: int, hand: list[str], pai: str, visible: list[int],
                   thr: list[dict], genb: dict[int, set[int]], n_melds: int) -> dict:
    c14 = counts34(hand)
    rest = list(hand)
    rest.remove(pai)
    c13 = counts34(rest)
    s, uke, detail = ukeire(c13, visible, n_melds)
    f = {
        "kind": "dahai", "pai": pai, "shanten": s, "ukeire": uke,
        "shanten_before": shanten_of(c14, n_melds),
        "yakuhai": _is_yakuhai(table, seat, deaka(pai)),
        "count_in_hand": sum(1 for h in hand if deaka(h) == deaka(pai)),
        "ukeire_tiles": [[from34(t), left] for t, left in detail],
        "is_dora": is_aka(pai) or idx34(pai) in [idx34(dora_of(m)) for m in table.dora_markers],
        "dora_after": dora_count(table, seat, rest),
        "role": tile_role(c14, idx34(pai)),
        "profile": tile_profile(table, seat, c14, pai, visible),
        "yaochu_after": _yaochu_left(table, seat, rest),
        "suit_counts": _suit_counts(table, seat, rest),
        "danger": [],
    }
    if n_melds == 0:
        rb, ra = shanten_routes(c14, 0), shanten_routes(c13, 0)
        main = None
        if rb["kokushi"] < min(rb["regular"], rb["chiitoi"]):
            main = "kokushi"
        elif rb["chiitoi"] < rb["regular"]:
            main = "chiitoi"
        f["chiitoi"] = {"before": rb["chiitoi"], "after": ra["chiitoi"], "regular_before": rb["regular"],
                        "regular_after": ra["regular"], "main": main,
                        "pairs": sum(1 for x in c14 if x >= 2), "pairs_after": sum(1 for x in c13 if x >= 2)}
    for th in thr:
        g = genb[th["seat"]]
        d = danger_of(idx34(pai), g, visible)
        f["danger"].append({"seat": th["seat"], "label": th["label"], "cls": d["cls"], "rank": d["rank"],
                            "genbutsu_in_hand": sum(1 for h in hand if idx34(h) in g)})
    if s == 1:
        f["tenpai_wait_avg"] = tenpai_wait_avg(c13, visible, n_melds, detail)
    if s == 0:
        waits = [t for t, _ in detail]
        f["waits"] = [[from34(t), left] for t, left in detail]
        menzen = _is_menzen(table, seat)
        f["value_dama"] = tenpai_value(table, seat, rest, waits, riichi=False)
        if menzen:
            f["value_riichi"] = tenpai_value(table, seat, rest, waits, riichi=True)
    return f


def action_facts(table: TableState, seat: int, legal: dict, action: dict) -> dict:
    """ある手を選んだ場合の事実。"""
    hand = list(table.hands[seat])
    visible = visible_counts(table, seat)
    thr = threats(table, seat)
    genb = {th["seat"]: safe_tiles(table, seat, th["seat"]) for th in thr}
    n_melds = len(table.melds[seat])
    t = action["type"]

    if t == "dahai":
        return _discard_facts(table, seat, hand, action["pai"], visible, thr, genb, n_melds)

    if t == "reach":
        # リーチで切れる牌のうち、待ちの枚数が一番多いもの
        from .legal import riichi_discards
        best = None
        for pai in riichi_discards(table, seat):
            f = _discard_facts(table, seat, hand, pai, visible, thr, genb, n_melds)
            if best is None or f["ukeire"] > best["ukeire"]:
                best = f
        out = dict(best) if best else {"shanten": 0, "ukeire": 0, "danger": []}
        out["kind"] = "reach"
        return out

    if t in ("chi", "pon", "daiminkan"):
        rest = list(hand)
        for c in action["consumed"]:
            rest.remove(c)
        # 鳴いたあと、一番シャンテン数が下がり受け入れが多い打牌（喰い替えになる同じ牌は除く）
        best = None
        if t == "daiminkan":
            s, uke, detail = ukeire(counts34(rest), visible, n_melds + 1)
            best = {"shanten": s, "ukeire": uke, "ukeire_tiles": [[from34(x), left] for x, left in detail]}
        else:
            for pai in sorted(set(rest)):
                if deaka(pai) == deaka(action["pai"]):
                    continue
                r2 = list(rest)
                r2.remove(pai)
                s, uke, detail = ukeire(counts34(r2), visible, n_melds + 1)
                if best is None or (s, -uke) < (best["shanten"], -best["ukeire"]):
                    best = {"shanten": s, "ukeire": uke, "discard": pai,
                            "ukeire_tiles": [[from34(x), left] for x, left in detail]}
        out = best or {"shanten": 9, "ukeire": 0}
        after = list(rest)
        if out.get("discard") in after:
            after.remove(out["discard"])
        new_meld = {"type": t, "tiles": list(action["consumed"]) + [action["pai"]]}
        if out["shanten"] == 0 and "ukeire_tiles" in out:
            out["waits"] = out["ukeire_tiles"]
        out.update({"kind": "call", "call": t, "pai": action["pai"], "consumed": list(action["consumed"]),
                    "was_menzen": _is_menzen(table, seat),
                    "shanten_now": shanten_of(counts34(hand), n_melds),
                    "yakuhai": _is_yakuhai(table, seat, action["pai"]) if t != "chi" else False, "danger": [],
                    "yaku_outlook": open_yaku_outlook(table, seat, after, new_meld),
                    "suits_after": _suits(after, table.melds[seat], new_meld)})
        return out

    if t == "none":
        s, uke, detail = ukeire(counts34(hand), visible, n_melds)
        out = {"kind": "pass", "shanten": s, "ukeire": uke, "danger": [],
               "ukeire_tiles": [[from34(x), left] for x, left in detail]}
        if s == 0:
            out["waits"] = out["ukeire_tiles"]
        return out

    if t == "hora":
        out = {"kind": "hora", "shanten": -1, "ukeire": 0, "danger": []}
        try:
            d = table.hora_detail(seat, action["target"], [])
            out["points"] = d.base_total
            out["yaku"] = [n for n, _ in d.yaku]
            out["level"] = d.level
        except Exception:
            pass
        return out

    if t in ("ankan", "kakan"):
        rest = list(hand)
        for c in (action["consumed"] if t == "ankan" else [action["pai"]]):
            rest.remove(c)
        added = 1 if t == "ankan" else 0     # 加槓はポンが槓になるだけで、副露の数は変わらない
        s, uke, detail = ukeire(counts34(rest), visible, n_melds + added)
        return {"kind": "kan", "kan": t, "pai": deaka(action["consumed"][0] if t == "ankan" else action["pai"]),
                "shanten": s, "ukeire": uke, "ukeire_tiles": [[from34(x), left] for x, left in detail],
                "danger": []}
    return {"kind": t, "shanten": None, "ukeire": None, "danger": []}


def _is_yakuhai(table: TableState, seat: int, pai: str) -> bool:
    return pai in ("P", "F", "C") or pai == table.bakaze or pai == table.jikaze(seat)


def _suits(concealed: list[str], melds, new_meld: dict | None) -> list[str]:
    tiles = list(concealed) + [t for m in melds for t in m.tiles] + (list(new_meld["tiles"]) if new_meld else [])
    names = {0: "萬子", 1: "筒子", 2: "索子"}
    return [names[s] for s in sorted({idx34(t) // 9 for t in tiles if idx34(t) < 27})]


def open_yaku_outlook(table: TableState, seat: int, concealed: list[str], new_meld: dict | None) -> list[str]:
    """鳴いたあとの手に、役の見込みがあるか（形だけを見る。役牌・タンヤオ・染め手・対々）。

    細かい役（三色・一通・チャンタなど）は見ない。空なら「形の上では役の見込みが無い」。
    """
    melds = [{"type": m.type, "tiles": m.tiles} for m in table.melds[seat]]
    if new_meld:
        melds.append(new_meld)
    all_tiles = list(concealed) + [t for m in melds for t in m["tiles"]]
    out = []
    c = counts34(concealed)
    # 役牌: 鳴いた刻子・槓子か、手の中の対子以上
    yaku_tiles = [i for i in range(27, 34) if _is_yakuhai(table, seat, from34(i))]
    has = any(m["type"] != "chi" and idx34(m["tiles"][0]) in yaku_tiles for m in melds)
    if has or any(c[i] >= 2 for i in yaku_tiles):
        out.append("役牌")
    if all(idx34(t) < 27 and 1 <= idx34(t) % 9 <= 7 for t in all_tiles):
        out.append("タンヤオ")
    suits = {idx34(t) // 9 for t in all_tiles if idx34(t) < 27}
    if len(suits) <= 1:
        out.append("染め手")
    if all(m["type"] != "chi" for m in melds):
        singles = sum(1 for n in c if n == 1)
        if singles <= 1:
            out.append("対々和")
    return out


# ------------------------------------------------------------------ 理由の定型文
def _situation_line(sit: dict) -> str | None:
    if not sit["all_last"]:
        return None
    parts = [f"オーラス、{sit['rank']} 着目（{sit['score']} 点）"]
    if sit["to_above"] is not None:
        parts.append(f"上と {sit['to_above']} 点差")
    if sit["to_below"] is not None:
        parts.append(f"下と {sit['to_below']} 点差")
    return "、".join(parts)


def _value_text(v: dict | None) -> str:
    if not v or not v["max"]:
        return "役なし"
    return f"{v['max']} 点" if v["min"] == v["max"] else f"{v['min']}〜{v['max']} 点"


def _kinds(tiles: list) -> int:
    return sum(1 for _, left in tiles if left > 0)


def _left_list(tiles: list, n: int = LIST_TILES) -> str:
    """「7索（残り 3 枚）・9索（残り 3 枚）」。残りの多い順に n 種まで（残り 0 は出さない）。"""
    items = sorted([x for x in tiles if x[1] > 0], key=lambda x: (-x[1], idx34(x[0])))
    s = "・".join(f"{ja(t)}（残り {left} 枚）" for t, left in items[:n])
    return s + ("など" if len(items) > n else "")


def _names_list(tiles: list, n: int = LIST_TILES) -> str:
    items = sorted([x for x in tiles if x[1] > 0], key=lambda x: (-x[1], idx34(x[0])))
    return _jn([t for t, _ in items[:n]]) + ("など" if len(items) > n else "")


def _waits_text(f: dict) -> str:
    """「3筒・6筒 の残り 5 枚」（待ちの牌と、合計の残り枚数）。"""
    w = [x for x in (f.get("waits") or f.get("ukeire_tiles") or [])]
    names = _jn([t for t, _ in sorted(w, key=lambda x: idx34(x[0]))]) or "なし"
    return f"{names} の残り {sum(left for _, left in w)} 枚"


def _route(f: dict) -> dict | None:
    c = f.get("chiitoi")
    return {"main": c["main"], "pairs": c["pairs"]} if c and c.get("main") else None


def _shanten_back_line(a: dict, b: dict) -> str:
    """打牌でシャンテン数が戻る時の文: 何を崩したか → 何シャンテンに戻ったか → 推奨ならどうか。"""
    pa, pb = ja(a["pai"]), ja(b["pai"])
    before = a.get("shanten_before", b["shanten"])
    sa, sb = a["shanten"], b["shanten"]
    line = f"{_cut_clause(a['pai'], a['role'], _route(a))}{shanten_text(before)} → {shanten_text(sa)} に戻る。"
    # 推奨の牌の形（対子・暗刻の「〜ともつながっている」は、長くなるので参考の行に任せる）
    rb = role_text(dict(b["role"], neighbors=[]) if b.get("role", {}).get("kind") in ("pair", "triplet", "quad")
                   else b["role"], short=True) if b.get("role") else ""
    if b.get("profile") and "jihai" in b["profile"] and b["role"]["kind"] == "isolated":
        rb = "孤立した役牌" if b["profile"]["yakuhai"] else "孤立した役にならない字牌"
    if rb and rb[0] in "123456789":
        rb = " " + rb
    if sb == before:
        line += f"推奨の {pb} は{rb}で、切っても {shanten_text(sb)} のまま"
    else:
        line += f"推奨の {pb} を切れば {shanten_text(sb)}"
    if sb == 0:
        line += f"（待ちは {_waits_text(b)}）"
    return line


def _with_improve(table: TableState, seat: int, f: dict) -> dict:
    """事実 f に「改良の牌」を足す（打牌の時だけ。重いので必要な時だけ呼ぶ）。"""
    if "improve" in f or f.get("kind") not in ("dahai", "reach") or not f.get("pai"):
        return f
    rest = list(table.hands[seat])
    rest.remove(f["pai"])
    r = improve_after_draw(counts34(rest), visible_counts(table, seat), len(table.melds[seat]))
    f["improve"] = {"avg": r["avg"], "best": {from34(t): v for t, v in r["best"].items()},
                    "tiles": [[from34(t), left] for t, left in r["tiles"]], "kinds": len(r["tiles"]),
                    "total": sum(left for _, left in r["tiles"])}
    return f


def reasons(table: TableState, seat: int, a: dict, b: dict, sit: dict) -> list[str]:
    """自分の手の事実 a と推奨の手の事実 b を比べて、大事な順に理由を並べる（最大 MAX_REASONS 件）。"""
    scored: list[tuple[float, str]] = []
    ka, kb = a["kind"], b["kind"]
    thr = threats(table, seat)
    riichi_others = [t["label"] for t in thr if t["kind"] == "riichi"]
    pa = ja(a["pai"]) if a.get("pai") else ""
    pb = ja(b["pai"]) if b.get("pai") else ""
    shanten_said = False

    # ---- 和了
    if kb == "hora" and ka != "hora":
        pts = f"（{b['points']} 点）" if b.get("points") else ""
        yaku = f"、役は {'・'.join(b['yaku'])}" if b.get("yaku") else ""
        scored.append((100, f"和了れる{pts}{yaku}。推奨は和了"))
    if ka == "hora" and kb != "hora":
        pts = f"（{a['points']} 点）" if a.get("points") else ""
        scored.append((90, f"和了れる{pts}が、推奨は和了らない方"))

    # ---- リーチかダマか
    if kb == "reach" and ka == "dahai":
        if a["shanten"] == 0:
            line = f"推奨はリーチ（{pb} 切りで待ちは {_waits_text(b)}）"
            vd, vr = a.get("value_dama"), b.get("value_riichi")
            if vr and vr["max"]:
                line += f"。リーチなら {_value_text(vr)}"
                if vd is not None:
                    line += "、自分の形はダマだと役が無くロンできない" if not vd["max"] else f"、自分の形のダマは {_value_text(vd)}"
            scored.append((80, line))
        else:
            clause = _cut_clause(a["pai"], a["role"], _route(a)) if a.get("role") else f"{pa} を切ると、"
            before = a.get("shanten_before", 0)
            scored.append((85, f"{clause}{shanten_text(before)} → {shanten_text(a['shanten'])} に戻る。"
                               f"推奨はリーチ（{pb} 切りで待ちは {_waits_text(b)}）"))
            shanten_said = True
        if riichi_others:
            scored.append((24, f"他家のリーチ: {'・'.join(riichi_others)}"))
    if ka == "reach" and kb == "dahai":
        sb = b.get("shanten")
        if sb == 0:
            line = f"推奨はリーチせず {pb} 切りのダマ（待ちは {_waits_text(b)}、ダマで {_value_text(b.get('value_dama'))}）"
        else:
            line = f"推奨はリーチせず {pb} を切る（{shanten_text(sb)}。テンパイを外す）"
        vr = a.get("value_riichi")
        if a.get("pai") == b.get("pai"):
            line += "。リーチしても待ちは同じ"
        else:
            line += f"。リーチなら {pa} 切りで待ちは {_waits_text(a)}"
        if vr and vr["max"]:
            line += f"で {_value_text(vr)}" if a.get("pai") == b.get("pai") else f"、{_value_text(vr)}"
        scored.append((80, line))
        if riichi_others:
            scored.append((24, f"他家のリーチ: {'・'.join(riichi_others)}"))

    # ---- 鳴くか鳴かないか
    if ka == "call" and kb == "pass":
        call = _call_text(a)
        d = f"して {ja(a['discard'])} を切" if a.get("discard") else None
        even, when, if_ = (d + "っても", d + "ると", d + "れば") if d else ("しても", "すると", "すれば")
        sa_, sb_ = a["shanten"], b["shanten"]
        if not a.get("yaku_outlook"):
            scored.append((85, f"{call}すると役の見込みが無い（役牌・タンヤオ・染め手・対々の形ではない）。推奨は鳴かない"))
        word = "待ち" if sa_ == 0 else "受け入れ"
        if sa_ == sb_:
            scored.append((75, f"{call}{even} {shanten_text(sa_)} のまま（{word} {a['ukeire']} 枚、"
                               f"鳴かなければ{word} {b['ukeire']} 枚）。推奨は鳴かない"))
        elif sa_ > sb_:
            scored.append((75, f"{call}{when} {shanten_text(sb_)} → {shanten_text(sa_)} に戻る。推奨は鳴かない"))
        else:
            line = (f"{call}{if_} {shanten_text(sb_)} → {shanten_text(sa_)}"
                    f"（{word} {a['ukeire']} 枚）に進むが、推奨は鳴かない")
            if a.get("was_menzen"):
                line += "。門前が崩れてリーチできなくなる"
            scored.append((60, line))
    if ka == "pass" and kb == "call":
        call = _call_text(b)
        cut = f"して {ja(b['discard'])} 切り" if b.get("discard") else ""
        if b["shanten"] < a["shanten"]:
            line = f"推奨は {call}{cut}。鳴けば {shanten_text(a['shanten'])} → {shanten_text(b['shanten'])}"
            line += f"、待ちは {_waits_text(b)}" if b["shanten"] == 0 else f"、受け入れ {b['ukeire']} 枚"
        else:
            word = "待ち" if b["shanten"] == 0 else "受け入れ"
            line = (f"推奨は {call}{cut}。鳴いても {shanten_text(b['shanten'])} のまま"
                    f"（{word} {b['ukeire']} 枚、鳴かなければ{word} {a['ukeire']} 枚）")
        scored.append((75, line))
        if b.get("yakuhai"):
            scored.append((55, f"{ja(b['pai'])} は役牌なので、鳴けば役が確定する"))
        elif b.get("yaku_outlook"):
            scored.append((40, "鳴いた後の役の見込み: " + "・".join(_outlook_words(b))))
    if ka == "call" and kb == "call" and (a.get("call"), a.get("consumed"), a.get("discard")) != (b.get("call"), b.get("consumed"), b.get("discard")):
        def how(f: dict) -> str:
            used = f"{_jn(f['consumed'])} で " if f.get("call") == "chi" and f.get("consumed") else ""
            return used + _call_text(f) + (f"して {ja(f['discard'])} 切り" if f.get("discard") else "")
        line = (f"自分は {how(a)}（{shanten_text(a['shanten'])}・受け入れ {a['ukeire']} 枚）、"
                f"推奨は {how(b)}（{shanten_text(b['shanten'])}・受け入れ {b['ukeire']} 枚）")
        if b["shanten"] < a["shanten"] or b["ukeire"] - a["ukeire"] >= UKEIRE_MIN_DIFF:
            scored.append((60, "鳴き方の違い: " + line))
        else:
            scored.append((5, "参考: " + line))

    # ---- 槓
    if (ka == "kan") != (kb == "kan") and a.get("shanten") is not None and b.get("shanten") is not None:
        k, o = (a, b) if ka == "kan" else (b, a)
        kan = f"{ja(k['pai'])} の{'暗槓' if k.get('kan') == 'ankan' else '加槓'}"
        other = f"{ja(o['pai'])} 切り" if o.get("pai") and o["kind"] == "dahai" else "槓しない形"
        who = "自分" if ka == "kan" else "推奨"
        if (k["shanten"], k["ukeire"]) != (o["shanten"], o["ukeire"]):
            scored.append((30, f"{who}の {kan}の後は {shanten_text(k['shanten'])}・受け入れ {k['ukeire']} 枚、"
                               f"{other}なら {shanten_text(o['shanten'])}・受け入れ {o['ukeire']} 枚"))
        else:
            scored.append((5, f"参考: {who}の {kan}の後も {other}の後も {shanten_text(k['shanten'])}・"
                              f"受け入れ {k['ukeire']} 枚で同じ"))

    # ---- 打牌どうし（リーチ宣言牌どうしも同じ見方）
    if ka in ("dahai", "reach") and kb in ("dahai", "reach") and a.get("shanten") is not None and b.get("shanten") is not None:
        sa, sb = a["shanten"], b["shanten"]
        ua, ub = a.get("ukeire") or 0, b.get("ukeire") or 0
        ta = {t: left for t, left in a.get("ukeire_tiles") or []}
        tb = {t: left for t, left in b.get("ukeire_tiles") or []}
        b_only = [[t, left] for t, left in tb.items() if t not in ta and left > 0]
        a_only = [[t, left] for t, left in ta.items() if t not in tb and left > 0]
        if sa > sb and not shanten_said and a.get("role") and b.get("role"):
            scored.append((70 + 10 * (sa - sb), _shanten_back_line(a, b)))
        elif sa > sb and not shanten_said:
            scored.append((70 + 10 * (sa - sb), f"自分の手は {shanten_text(sa)}、推奨なら {shanten_text(sb)}"))
        elif sa < sb and a.get("pai") and b.get("pai"):
            # 推奨の方がシャンテン数を戻す手（受け入れを広げるか、ほかの理由）
            before = a.get("shanten_before", sa)
            kb_, ka_ = _kinds(b.get("ukeire_tiles") or []), _kinds(a.get("ukeire_tiles") or [])
            if ub >= 2 * ua and ub - ua >= 8:
                scored.append((30, f"推奨の {pb} 切りは {shanten_text(before)} → {shanten_text(sb)} に戻す手で、受け入れは "
                                   f"{kb_} 種 {ub} 枚。自分の {pa} 切りは {shanten_text(sa)} で {ka_} 種 {ua} 枚"))
            else:
                scored.append((5, f"参考: 推奨の {pb} 切りは {shanten_text(before)} → {shanten_text(sb)} に戻す手"
                                  f"（受け入れ {ub} 枚）。自分の {pa} 切りは {shanten_text(sa)}（受け入れ {ua} 枚）"))
        elif sa == sb:
            gap = ub - ua
            clear = gap >= UKEIRE_MIN_DIFF or (gap > 0 and gap >= UKEIRE_MIN_RATIO * max(ub, 1) and gap >= 2)
            if sa == 0:
                if clear:
                    scored.append((30 + min(30, gap * 2), f"自分の形の待ちは {_waits_text(a)}。推奨の {pb} 切りなら {_waits_text(b)}"))
                elif gap > 0:
                    scored.append((8, f"自分の形の待ちは {_waits_text(a)}。推奨の {pb} 切りなら {_waits_text(b)}（小さな差）"))
            else:
                counts = f"受け入れは自分 {_kinds(a['ukeire_tiles'])} 種 {ua} 枚、推奨 {_kinds(b['ukeire_tiles'])} 種 {ub} 枚"
                if clear:
                    keep = f"{pa} を残して {pb} を切れば" if pa and pb else "推奨の形なら"
                    if b_only:
                        scored.append((30 + min(30, gap * 2), f"{keep}、{_left_list(b_only)}でも手が進む（{counts}）"))
                    else:
                        scored.append((30 + min(30, gap * 2), f"{keep}受け入れが増える（{counts}）"))
                elif gap > 0:
                    extra = f"。推奨だけ: {_names_list(b_only)}" if b_only else ""
                    scored.append((8, f"{counts}（小さな差{extra}）"))
                elif b_only or a_only:
                    # 受け入れの枚数では推奨が多くない時: 牌の違いだけを参考に出す
                    parts = []
                    if a_only:
                        parts.append(f"自分の形だけ {_names_list(a_only)}")
                    if b_only:
                        parts.append(f"推奨だけ {_names_list(b_only)}")
                    same = f"同じ {ua} 枚" if ua == ub else f"自分 {ua} 枚・推奨 {ub} 枚"
                    scored.append((4, f"参考: 受け入れは{same}（{'、'.join(parts)}）"))
            # 1 シャンテンどうし: テンパイした時の待ちの良さ
            wa, wb = a.get("tenpai_wait_avg"), b.get("tenpai_wait_avg")
            if sa == 1 and wa is not None and wb is not None and wb - wa >= WAIT_AVG_MIN_DIFF:
                scored.append((28, f"テンパイした時の待ち（平均）: 自分の形 {wa} 枚、推奨なら {wb} 枚"))
        # 七対子（一般形のシャンテン数は変わらないが、七対子の方が戻る時）
        ca, cb = a.get("chiitoi"), b.get("chiitoi")
        if (ca and cb and sa == sb and ca["after"] > cb["after"] and a.get("count_in_hand", 1) >= 2
                and cb["after"] <= cb["regular_after"]):
            scored.append((26, f"{pa} の対子を崩したので、七対子は {ca['before']}シャンテン（対子 {ca['pairs']} つ）→ "
                               f"{ca['after']}シャンテン に戻る（推奨の形は {cb['after']}シャンテン のまま）"))
        # 危険度（リーチは強く、2 副露以上の仕掛けは弱く見る）
        push: dict[tuple[str, str], list[str]] = {}     # 推奨が押す手: (推奨の牌の種類, 自分の牌の種類) → 相手
        fold_said = False     # リーチに対する危険度の理由を出したか（出したら、牌の価値の話は添えない）
        for da in a.get("danger", []):
            db = next((x for x in b.get("danger", []) if x["seat"] == da["seat"]), None)
            if db is None:
                continue
            gap = da["rank"] - db["rank"]
            is_riichi = "リーチ" in da["label"]
            need = DANGER_GAP if is_riichi else DANGER_GAP + 1.0
            g = da.get("genbutsu_in_hand")
            if gap >= need:
                line = f"{da['label']}に {pa} は{da['cls']}。推奨の {pb} は{db['cls']}。"
                if g is not None:
                    line += f"手の中の現物は {g} 枚、"
                line += f"自分の手は {shanten_text(sa)}"
                if sb > sa:
                    line += f"（推奨の形は {shanten_text(sb)}）"
                scored.append(((40 if is_riichi else 22) + gap * (8 if is_riichi else 4), line))
                fold_said = fold_said or is_riichi
            elif -gap >= need and sa > sb:
                # 自分は安全な牌を選んだが、推奨は手を進める方（同じ種類なら相手をまとめて 1 行に）
                push.setdefault((db["cls"], da["cls"]), []).append(da["label"])
        for (cls_b, cls_a), labels in push.items():
            scored.append((35, f"推奨は押す手（{pb} は{'・'.join(labels)}に{cls_b}、切っても {shanten_text(sb)}）。"
                               f"自分の {pa} は{cls_a}だが {shanten_text(sa)} に戻る"))
        # ドラ・役牌
        if ka == "dahai" and kb == "dahai":
            if a.get("is_dora") and not b.get("is_dora"):
                scored.append((45, f"ドラの {pa} を切っている（手に残るドラ: 自分 {a.get('dora_after', 0)} 枚、"
                                   f"推奨 {b.get('dora_after', 0)} 枚）。推奨は {pb} 切り"))
            if a.get("yakuhai") and deaka(a["pai"]) != deaka(b["pai"]) and a.get("profile"):
                seen = seen_text(a["profile"])
                if a.get("count_in_hand", 1) >= 2:
                    scored.append((50, f"役牌の {pa} の対子を崩している（{seen}）。推奨は {pb} 切り"))
                elif not b.get("yakuhai") and not fold_said:
                    # リーチに安全な牌を選ぶ場面では、1 枚だけの役牌を残す話は的外れなので出さない
                    scored.append((12, f"役牌の {pa}（{seen}、手に 1 枚）を切っている。推奨は {pa} を残して {pb} 切り"))
            # タンヤオの形（切った後、手と副露にヤオ九牌が残るか）
            ya, yb = a.get("yaochu_after"), b.get("yaochu_after")
            if ya and yb == [] and sb <= sa:
                scored.append((16, f"推奨の {pb} を切ると、手と副露が全部 2〜8 の牌になる（タンヤオの形）。"
                                   f"自分の形には {_jn(ya)} が残る"))
            # 染め手の形（切った後、1 色が無くなるか）
            ca_, cb_ = a.get("suit_counts"), b.get("suit_counts")
            if ca_ and cb_ and sb <= sa:
                gone = [s for s in SUIT_NAMES if cb_[s] == 0 and ca_[s] > 0]
                main = max(SUIT_NAMES, key=lambda s: cb_[s])
                if gone and cb_[main] >= SUIT_MAIN_MIN and cb_[main] + cb_["字牌"] >= SUIT_MIN_TILES:
                    where = "手と副露" if table.melds[seat] else "手"
                    counts = "・".join(f"{s} {cb_[s]} 枚" for s in SUIT_NAMES + ("字牌",) if cb_[s] > 0)
                    scored.append((14, f"推奨の {pb} を切ると{where}から{gone[0]}が無くなる（{counts}）。"
                                       f"自分の形には {pb} が残る"))
        # テンパイ時の打点
        if sa == 0 and sb == 0:
            in_riichi = table.riichi_declared[seat] or (ka == "reach" and kb == "reach")
            key = "value_riichi" if in_riichi else "value_dama"
            va, vb = a.get(key), b.get(key)
            if va and vb:
                if va["max"] == 0 and vb["max"] > 0:
                    scored.append((65, f"自分の形（待ち {_waits_text(a)}）は役が無くロンできない。"
                                       f"推奨の {pb} 切りなら {_value_text(vb)}"))
                elif va["max"] and vb["max"] >= va["max"] * VALUE_MIN_RATIO and vb["max"] - va["max"] >= 2000:
                    scored.append((40, f"ロンの点: 自分の形 {_value_text(va)}、推奨の {pb} 切りなら {_value_text(vb)}"))

        # ---- 改良（ほかに強い理由が無い時だけ。同じシャンテン数・受け入れもほぼ同じ打牌どうし）
        near = abs(ub - ua) <= max(2, IMPROVE_NEAR_RATIO * max(ua, ub))
        if (sa == sb and sa > 0 and near and ka == "dahai" and kb == "dahai"
                and max((s for s, _ in scored), default=0) < STRONG_REASON):
            ia = _with_improve(table, seat, a)["improve"]
            ib = _with_improve(table, seat, b)["improve"]
            diff = ib["avg"] - ia["avg"]
            if diff >= IMPROVE_MIN_DIFF and diff >= IMPROVE_MIN_RATIO * max(ia["avg"], ib["avg"]):
                # 差が大きい牌: 両方で手が進まない牌のうち、推奨の形の方が多く持てる牌
                gaps = sorted(((ib["best"][t] - ia["best"][t], t) for t in ib["best"] if t in ia["best"]),
                              key=lambda x: (-x[0], idx34(x[1])))
                top = [t for g, t in gaps if g > 0][:LIST_TILES]
                if a["ukeire"] == b["ukeire"]:
                    uk = f"受け入れは同じ {a['ukeire']} 枚"
                else:
                    uk = f"受け入れは自分 {a['ukeire']} 枚・推奨 {b['ukeire']} 枚"
                tail = f"（差が大きいのは {_jn(top)} を引いた時）" if top else ""
                # 受け入れの小さな差の文は、この文と枚数が重なるので出さない
                scored = [x for x in scored if "（小さな差" not in x[1]]
                text = (f"{uk}。手が進まない牌を引いた時、入れ替え後の受け入れは平均 "
                        f"自分 {ia['avg']} 枚・推奨 {ib['avg']} 枚{tail}")
                # 20.5 枚と 21.5 枚のような小さな差は、評価値の差の説明にはならないので「参考」に下げる
                main = diff >= IMPROVE_MAIN_DIFF and diff >= IMPROVE_MAIN_RATIO * max(ia["avg"], ib["avg"])
                if main:
                    scored.append((22, text))
                else:
                    # 受け入れの枚数を言う参考の行がもうある時は、同じ枚数を 2 回言わない
                    said = any(s.startswith("参考: 受け入れは") for _, s in scored)
                    scored.append((5, "参考: " + (text.split("。", 1)[1] if said else text)))

        # ---- 参考の事実（切った牌・推奨の牌の素性。字牌・端牌の切り順のため）
        if ka == "dahai" and kb == "dahai" and sa == sb and a.get("profile") and b.get("profile") and not fold_said:
            ref =f"参考: 切った {profile_text(a['profile'])}。推奨の {profile_text(b['profile'])}"
            scored.append((5, ref))

    scored.sort(key=lambda x: -x[0])
    explained = [s for p, s in scored if p > 5]
    line = _situation_line(sit)
    if not explained:
        out = [FALLBACK] + [s for p, s in scored if p <= 5]
    else:
        out = [s for p, s in scored if p >= 5]   # 受け入れの牌の違い（4）は、ほかに理由が無い時だけ
    limit = MAX_REASONS - (1 if line else 0)
    out = out[:limit]
    if line:
        out.append("点数状況: " + line)
    return out


def _call_text(f: dict) -> str:
    """「7索 をチー」など。"""
    p = ja(f.get("pai") or "")
    name = {"chi": "チー", "pon": "ポン", "daiminkan": "大明槓"}.get(f.get("call"), "鳴き")
    return f"{p} を{name}"


def _outlook_words(f: dict) -> list[str]:
    out = []
    for y in f.get("yaku_outlook") or []:
        if y == "染め手" and f.get("suits_after"):
            out.append(f"染め手（{f['suits_after'][0]}と字牌だけ）")
        elif y == "タンヤオ":
            out.append("タンヤオ（全部 2〜8 の牌）")
        else:
            out.append(y)
    return out


def explain(table: TableState, seat: int, legal: dict, review: dict) -> dict:
    """coach.evaluate の結果 review に、事実（facts）と理由（reasons）を足して返す。

    自分の手が推奨と同じ時は、事実だけ付ける（理由は空）。
    """
    sit = situation(table, seat)
    out = {"facts": {"situation": sit, "threats": [t["label"] for t in threats(table, seat)]}, "reasons": []}
    try:
        fa = action_facts(table, seat, legal, review["actual"]["action"])
        out["facts"]["actual"] = fa
        if review["same"]:
            out["facts"]["best"] = fa
            return out
        fb = action_facts(table, seat, legal, review["best"]["action"])
        out["facts"]["best"] = fb
        rs = reasons(table, seat, fa, fb, sit)
        out["reasons"] = rs if rs else [FALLBACK]
    except Exception as ex:  # 事実の計算に失敗しても対局は止めない
        out["reasons"] = ["評価値の差のみ（事実の計算に失敗: " + type(ex).__name__ + "）"]
        out["error"] = repr(ex)
    return out
