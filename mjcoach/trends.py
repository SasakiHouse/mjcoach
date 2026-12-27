"""傾向: たまった牌譜から、自分の判断が Miai とずれやすい場面をまとめる（/api/trends）。

牌譜の coach（自分の判断ごとの評価）を、場面の種類に分けて数える:
  riichi   リーチ判断    リーチできた場面（リーチするか、どれを切るか）
  call     鳴き判断      人の捨て牌をチー・ポン・カンできた場面
  agari    和了判断      ロンできた場面（見送りもできた）
  push     押し引き      リーチか 2 副露の相手がいる時の打牌
  build    手作り        それ以外の打牌
  other    その他        ツモ和了・暗槓・加槓・九種九牌など
種類ごとに、判断の数・Miai と同じ手だった割合・1 回あたりの損（評価値の差の平均、pt）・悪手の数を出し、
ずれ方（例: 「鳴かなかったが Miai は鳴く」）と、損の大きかった局面（例）を付ける。

評価値の差は Miai の pt（順位点込みの半荘の点）。Mortal の頃の牌譜（coach_engine が無い物）は
目盛りが違うので数えない（skipped で数だけ返す）。

AI の打ち方のモード（play_modes.py）ごとに、Miai の推奨も pt の目盛りも違う。play_mode を渡すと、
そのモードで打った牌譜だけを数える（モードの無い牌譜はラス回避。いつもボット C で打っていた頃の物）。
"""
from __future__ import annotations

from . import play_modes

ENGINE = "miai"
MAX_GAMES = 50          # 新しい方からこの数まで（スマホで全部読むと重いので）
MIN_DECISIONS = 5       # これより少ない種類は「弱いところ」に選ばない（たまたまの 1 回で決めない）
N_EXAMPLES = 3
SAFE = 1.0              # 押し引き: 切る牌の危険度（facts.danger_of の rank）がこれ以下なら「降りた」とみる

CATEGORIES = [
    ("riichi", "リーチ判断"),
    ("call", "鳴き判断"),
    ("agari", "和了判断"),
    ("push", "押し引き"),
    ("build", "手作り"),
    ("other", "その他"),
]
NAMES = dict(CATEGORIES)

# ずれ方ごとの説明（「Miai はこうする」という形で書く。Miai の判断の傾向で、麻雀の正解の断定ではない）
PATTERNS = {
    "riichi_skip": ("リーチしなかったが、Miai はリーチ", "テンパイした時、Miai はリーチする方を選ぶことが多いです。ダマにする前に、リーチの得を考えてみてください。"),
    "riichi_over": ("リーチしたが、Miai はリーチしない", "Miai はこの形ではリーチせず、ダマや手替わりを選んでいます。待ちの数・打点・巡目を見直してみてください。"),
    "riichi_tile": ("リーチの場面で切る牌が違う", "リーチする・しないは同じでも、切る牌の選び方が Miai と違います。待ちの広さと安全度を比べてみてください。"),
    "call_skip": ("鳴かなかったが、Miai は鳴く", "Miai はこの場面で鳴いて速さを取っています。役が付く鳴き（役牌・タンヤオ）を見逃していないか見てください。"),
    "call_over": ("鳴いたが、Miai は見送る", "Miai はこの鳴きを見送っています。鳴くと打点や守りが落ちる形ではないか見てください。"),
    "call_kind": ("鳴き方が違う", "鳴くこと自体は同じでも、どの形で鳴くかが Miai と違います。"),
    "agari_skip": ("和了らなかったが、Miai は和了る", "Miai はここで和了っています。見逃しの得が本当にあるか見直してみてください。"),
    "agari_over": ("和了ったが、Miai は見送る", "Miai は見逃して、もっと高い和了りや順位を狙っています。"),
    "push_over": ("押したが、Miai は降りる", "相手の攻撃に対して、Miai は安全な牌を切って降りています。自分の手の価値と、相手への危険度を比べてみてください。"),
    "push_fold": ("降りたが、Miai は押す", "Miai はここでは押しています。降りるのが早すぎないか（テンパイや好形の 1 向聴か）見てください。"),
    "push_tile": ("押し引きで切る牌が違う", "押す・降りるは同じでも、切る牌の選び方が Miai と違います。"),
    "build_back": ("向聴数を戻した", "Miai より向聴数が遠くなる牌を切っています。まずは向聴数を進める打牌を考えてください。"),
    "build_ukeire": ("受け入れの少ない方を切った", "向聴数は同じでも、Miai より受け入れ（有効牌）が少ない形を残しています。"),
    "build_other": ("形・打点・安全度の違い", "受け入れは同じくらいでも、Miai は打点や安全度、先の形で別の牌を選んでいます。"),
    "other": ("その他の判断", "ツモ和了・カン・九種九牌などで、Miai と判断が違いました。"),
}


def category(r: dict) -> str:
    """1 つの判断の場面の種類。"""
    kinds = {c["kind"] for c in r.get("candidates") or []}
    if "pass" in kinds:   # 人の捨て牌への反応（見送りができる）
        return "agari" if "hora" in kinds else "call"
    if "reach" in kinds:
        return "riichi"
    facts = r.get("facts") or {}
    a, b = r["actual"]["kind"], r["best"]["kind"]
    if a == "dahai" and b == "dahai":
        return "push" if facts.get("threats") else "build"
    return "other"


def _max_danger(f: dict | None) -> float | None:
    if not f or not isinstance(f.get("danger"), list):
        return None
    ranks = [d.get("rank") for d in f["danger"] if isinstance(d.get("rank"), (int, float))]
    return max(ranks) if ranks else 0.0


def pattern(r: dict, cat: str) -> str | None:
    """Miai とずれた判断の、ずれ方（同じ手だった時は None）。"""
    if r.get("same"):
        return None
    a, b = r["actual"]["kind"], r["best"]["kind"]
    facts = r.get("facts") or {}
    fa, fb = facts.get("actual") or {}, facts.get("best") or {}
    if cat == "riichi":
        if b == "reach" and a != "reach":
            return "riichi_skip"
        if a == "reach" and b != "reach":
            return "riichi_over"
        return "riichi_tile"
    if cat == "call":
        if a == "pass":
            return "call_skip"
        if b == "pass":
            return "call_over"
        return "call_kind"
    if cat == "agari":
        return "agari_skip" if b == "hora" else "agari_over"
    if cat == "push":
        da, db = _max_danger(fa), _max_danger(fb)
        if da is not None and db is not None:   # 危険度 0〜5。1 以下（現物・壁・見えている字牌）を安全とみる
            if db <= SAFE < da:
                return "push_over"
            if da <= SAFE < db:
                return "push_fold"
        return "push_tile"
    if cat == "build":
        sa, sb = fa.get("shanten"), fb.get("shanten")
        if isinstance(sa, int) and isinstance(sb, int) and sa > sb:
            return "build_back"
        ua, ub = fa.get("ukeire"), fb.get("ukeire")
        if sa == sb and isinstance(ua, int) and isinstance(ub, int) and ua < ub:
            return "build_ukeire"
        return "build_other"
    return "other"


def _kyoku_of(rec: dict, i: int) -> int:
    n = 0
    for k, ky in enumerate(rec.get("kyokus") or []):
        if ky.get("index", 0) <= i:
            n = k
    return n


def analyze(records: list[tuple[str, dict]], play_mode: str | None = None) -> dict:
    """records: (牌譜の id, 牌譜) の並び（新しい順）。/api/trends の中身を返す。

    play_mode: そのモードの牌譜だけ数える（None はすべてのモード）。mode_games はモードごとの牌譜の数（絞る前）。
    """
    used = skipped = peeked = 0
    mode_games = {k: 0 for k in play_modes.KEYS}
    stats = {key: {"n": 0, "same": 0, "loss": 0.0, "bad": 0, "patterns": {}, "worst": []} for key, _ in CATEGORIES}
    for game_id, rec in records:
        if rec.get("coach_engine") != ENGINE:
            skipped += 1
            continue
        mode = play_modes.record_mode(rec)
        mode_games[mode] += 1
        if play_mode is not None and mode != play_mode:
            continue
        if used >= MAX_GAMES:
            continue   # 数えるのはここまで（モードごとの数 mode_games は最後まで数える）
        used += 1
        for r in rec.get("coach") or []:
            if r.get("peeked"):
                peeked += 1   # 相手の手牌を見ながら打った手は数えない
                continue
            try:
                cat = category(r)
                pat = pattern(r, cat)
                diff = float(r.get("diff") or 0.0)
            except (KeyError, TypeError, ValueError):
                continue
            s = stats[cat]
            s["n"] += 1
            s["same"] += 1 if r.get("same") else 0
            s["loss"] += diff
            s["bad"] += 1 if r.get("bad") else 0
            if pat:
                p = s["patterns"].setdefault(pat, {"n": 0, "loss": 0.0})
                p["n"] += 1
                p["loss"] += diff
                s["worst"].append((diff, game_id, rec, r, pat))
    cats = []
    total_n = total_same = 0
    total_loss = 0.0
    for key, name in CATEGORIES:
        s = stats[key]
        total_n += s["n"]
        total_same += s["same"]
        total_loss += s["loss"]
        if not s["n"]:
            continue
        pats = sorted(s["patterns"].items(), key=lambda kv: -kv[1]["loss"])
        worst = sorted(s["worst"], key=lambda w: -w[0])[:N_EXAMPLES]
        cats.append({
            "key": key, "name": name, "n": s["n"],
            "same_rate": round(s["same"] / s["n"], 3),
            "avg_loss": round(s["loss"] / s["n"], 4),
            "total_loss": round(s["loss"], 3),
            "bad": s["bad"],
            "patterns": [{"key": k, "label": PATTERNS[k][0], "advice": PATTERNS[k][1], "n": v["n"],
                          "loss": round(v["loss"], 3)} for k, v in pats],
            "examples": [{
                "game": gid, "i": r.get("i"), "kyoku_n": _kyoku_of(rec, r.get("i") or 0),
                "kyoku": r.get("kyoku"), "junme": r.get("junme"), "started_at": rec.get("started_at"),
                "actual": r["actual"].get("text"), "best": r["best"].get("text"), "diff": round(d, 3),
                "pattern": PATTERNS[p][0], "reasons": list(r.get("reasons") or [])[:2],
            } for d, gid, rec, r, p in worst],
        })
    # 弱いところ: 1 回あたりの損が大きい順（数が少ない種類は除く）。上から 2 つ
    weak = sorted((c for c in cats if c["n"] >= MIN_DECISIONS and c["avg_loss"] > 0),
                  key=lambda c: -c["avg_loss"])[:2]
    return {
        "games": used, "skipped_old": skipped, "skipped_peeked": peeked, "decisions": total_n,
        "same_rate": round(total_same / total_n, 3) if total_n else None,
        "avg_loss": round(total_loss / total_n, 4) if total_n else None,
        "categories": cats, "weak": [c["key"] for c in weak],
        "min_decisions": MIN_DECISIONS, "max_games": MAX_GAMES,
        "play_mode": play_mode or "all", "mode_games": mode_games,
    }
