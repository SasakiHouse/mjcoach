"""コーチ: 自分の席の視点で同じ通知を流した Miai の評価値から、自分の手を採点する。

返事の形は Mortal のレビュー用モードと同じ（Miai の答えを mjcoach/miai.py がこの形に直す）。

評価値の読み方は Mortal 本体（libriichi/src/agent/mortal.rs の gen_meta）と
mjai-reviewer（src/review/mortal.rs）で確かめた通り:
  - mask_bits の i 番目のビットが 1 なら行動 i が合法
  - q_values は合法な行動の分だけ、番号の小さい順に詰めて入っている
  - 槓の牌が 2 通り以上ある時は、kan_select（牌の番号ごとの評価値）で置き換える
"""
from __future__ import annotations

from .legal import (A_AGARI, A_CHI_HIGH, A_CHI_LOW, A_KAN, A_PASS, A_PON, A_RIICHI, A_RYUKYOKU,
                    kan_label, reaction_label)
from .tiles import MJAI_TILES, deaka, idx34, ja


def decode_q(meta: dict | None) -> dict[int, float]:
    """meta → {行動番号: 評価値}。"""
    if not meta or not meta.get("mask_bits") or "q_values" not in meta:
        return {}
    mask = meta["mask_bits"]
    labels = [i for i in range(46) if (mask >> i) & 1]
    q = meta["q_values"]
    if len(q) != len(labels):
        raise ValueError(f"q_values {len(q)} 個と合法手 {len(labels)} 個の数が合わない")
    return dict(zip(labels, q))


def _kan_tile(action: dict) -> int | None:
    if action["type"] == "ankan":
        return idx34(action["consumed"][0])
    if action["type"] in ("kakan", "daiminkan"):
        return idx34(action["pai"])
    return None


def _describe(action: dict, seat: int) -> dict:
    """手を、画面と文章で使う形にする。"""
    t = action["type"]
    if t == "dahai":
        return {"kind": "dahai", "tiles": [action["pai"]], "text": f"{ja(action['pai'])} 切り"}
    if t == "reach":
        return {"kind": "reach", "tiles": [], "text": "リーチ"}
    if t == "chi":
        return {"kind": "chi", "tiles": list(action["consumed"]) + [action["pai"]],
                "text": f"チー（{ja(action['consumed'][0])}・{ja(action['consumed'][1])} で {ja(action['pai'])}）"}
    if t == "pon":
        return {"kind": "pon", "tiles": [action["pai"]] * 3, "text": f"{ja(action['pai'])} をポン"}
    if t == "daiminkan":
        return {"kind": "kan", "tiles": [action["pai"]] * 4, "text": f"{ja(action['pai'])} を大明槓"}
    if t == "ankan":
        return {"kind": "kan", "tiles": list(action["consumed"]), "text": f"{ja(deaka(action['consumed'][0]))} を暗槓"}
    if t == "kakan":
        return {"kind": "kan", "tiles": [action["pai"]] * 4, "text": f"{ja(deaka(action['pai']))} を加槓"}
    if t == "hora":
        tsumo = action.get("target") == seat
        return {"kind": "hora", "tiles": [], "text": "ツモ和了" if tsumo else "ロン"}
    if t == "ryukyoku":
        return {"kind": "ryukyoku", "tiles": [], "text": "九種九牌で流す"}
    return {"kind": "pass", "tiles": [], "text": "見送る"}


def candidates(legal: dict, meta: dict | None) -> list[dict]:
    """できる手と評価値の一覧（評価値の高い順）。"""
    q = decode_q(meta)
    if not q:
        return []
    seat = legal["seat"]
    out: list[dict] = []

    def add(label: int, value: float, action: dict, kan_tile: int | None = None) -> None:
        d = _describe(action, seat)
        d.update({"label": label, "kan_tile": kan_tile, "q": value, "action": action})
        out.append(d)

    for label, value in q.items():
        if label < 37:
            pai = MJAI_TILES[label]
            add(label, value, {"type": "dahai", "actor": seat, "pai": pai, "tsumogiri": pai == legal["tsumo_pai"]})
        elif label == A_RIICHI:
            add(label, value, legal["reach"] or {"type": "reach", "actor": seat})
        elif A_CHI_LOW <= label <= A_CHI_HIGH:
            opts = [c for c in legal["chi"] if reaction_label(c) == label]
            if opts:
                add(label, value, opts[0])   # 赤があれば赤を使う形（Mortal と同じ）
        elif label == A_PON:
            if legal["pon"]:
                add(label, value, legal["pon"][0])
        elif label == A_KAN:
            kans = legal["kan"]
            ks = decode_q(meta.get("kan_select")) if meta.get("kan_select") else {}
            self_kans = [k for k in kans if k["type"] in ("ankan", "kakan")]
            if len(self_kans) > 1 and len(ks) > 1:
                for k in self_kans:
                    kt = _kan_tile(k)
                    if kt in ks:
                        add(label, ks[kt], k, kt)
            else:
                for k in kans[:1]:
                    add(label, value, k, _kan_tile(k))
        elif label == A_AGARI:
            if legal["hora"]:
                add(label, value, legal["hora"])
        elif label == A_RYUKYOKU:
            if legal["ryukyoku"]:
                add(label, value, legal["ryukyoku"])
        elif label == A_PASS:
            add(label, value, {"type": "none"})
    out.sort(key=lambda c: -c["q"])
    return out


def _find(cands: list[dict], action: dict) -> dict | None:
    label = reaction_label(action)
    kt = kan_label(action)
    same = [c for c in cands if c["label"] == label]
    if not same:
        return None
    if label == A_KAN and kt is not None:
        for c in same:
            if c["kan_tile"] == kt:
                return c
    return same[0]


def evaluate(legal: dict, coach_reply: dict, actual: dict, threshold: float) -> dict | None:
    """自分の手 actual を採点する。

    戻り値: actual（自分の手）、best（Miai の推奨）、diff（評価値の差）、bad（閾値以上か）、
    candidates（全部の候補、評価値の高い順）。コーチの評価が無い場面は None。
    """
    meta = coach_reply.get("meta")
    cands = candidates(legal, meta)
    if len(cands) <= 1:
        return None   # 選びようがない場面
    recommended = {k: v for k, v in coach_reply.items() if k != "meta"}
    best = _find(cands, recommended) or cands[0]
    mine = _find(cands, actual)
    if mine is None:
        return None
    diff = best["q"] - mine["q"]
    same = mine is best
    if same:
        diff = 0.0
    return {
        "seat": legal["seat"],
        "actual": mine,
        "best": best,
        "diff": round(diff, 4),
        "same": same,
        "bad": (not same) and diff >= threshold,
        "threshold": threshold,
        "candidates": cands,
        "shanten": meta.get("shanten"),
        "at_furiten": meta.get("at_furiten"),
    }


def hint(legal: dict, coach_reply: dict) -> dict | None:
    """打つ前のヒント用: 推奨の手と上位の候補。"""
    meta = coach_reply.get("meta")
    cands = candidates(legal, meta)
    if not cands:
        return None
    recommended = {k: v for k, v in coach_reply.items() if k != "meta"}
    best = _find(cands, recommended) or cands[0]
    discards = [c for c in cands if c["kind"] == "dahai"][:3]
    return {"best": best, "candidates": cands[:3], "discards": discards}
