"""確かめ 1 の「本物の答え」を作る: 本物の libriichi（vendor\\Mortal\\mortal\\libriichi.pyd）の PlayerState に
自動対局の牌譜（logs\\selfplay\\selfplay_*.json）を流し、通知 1 つごとの答えを書き出す。

使い方（プロジェクトのフォルダで、. .\\scripts\\env.ps1 のあと）:
  python mobile\\tests\\gen_expected.py [半荘の数=20] [最初の種=1000]
出力: _cache\\mjcore-check\\expected\\ps_<種>.json（1 半荘 1 ファイル）

見方は 2 通り（どちらも 4 席ぶん）:
  masked = ボットの見え方。他人の配牌とツモ牌を隠した通知を、半荘の最初から最後まで 1 つの PlayerState に流す
           （start_game・hora・end_kyoku なども全部。mortal.py に渡しているのと同じ）
  full   = 卓（mjcoach.table.TableState）の使い方。局ごとに新しい PlayerState を作り、全員の手が見える局の中の通知だけを流す

1 つの通知の記録 = [i, cans, snap, mask, obs, kmask, kobs, probes]
  i      牌譜の events の番号
  cans   ActionCandidate の 12 個の真偽を 0/1 で並べ、| のあとに target_actor（例 "100000000000|2"）
  snap   PlayerState の getter とメソッド 23 個（snapshot）を、キーを並べた JSON にして SHA-256 の先頭 16 桁
  mask   何かできる時だけ: encode_obs(4, False) の合法手（46 個）をビットにした数
  obs    何かできる時だけ: encode_obs(4, False) の局面の数字（1012×34 の f32、リトルエンディアン）の SHA-256 の先頭 32 桁
  kmask, kobs  暗槓・加槓ができる時だけ: encode_obs(4, True)（槓の選び直し）の同じもの
  probes 何かできる時だけ: validate_reaction に決まった手を渡して、通れば 1・だめなら 0 を並べたもの（PROBES の順）
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[2]
SNAP = PROJ / "_cache" / "mjcore-check" / "snapshot"
OUT = PROJ / "_cache" / "mjcore-check" / "expected"
sys.path.insert(0, str(PROJ / "vendor" / "Mortal" / "mortal"))
sys.path.insert(0, str(SNAP))

from libriichi.state import PlayerState  # noqa: E402

from mjcoach.table import IN_GAME, dumps, mask_event  # noqa: E402  (凍らせた写し)

CANS_FIELDS = ["can_discard", "can_chi_low", "can_chi_mid", "can_chi_high", "can_pon", "can_daiminkan", "can_kakan",
               "can_ankan", "can_riichi", "can_tsumo_agari", "can_ron_agari", "can_ryukyoku"]
CANS_EXTRA = ["can_chi", "can_kan", "can_agari", "can_pass", "can_act"]
GETTERS = ["player_id", "kyoku", "honba", "kyotaku", "is_oya", "tehai", "akas_in_hand", "chis", "pons", "minkans",
           "ankans", "at_turn", "shanten", "waits", "last_cans", "can_w_riichi", "self_riichi_declared",
           "self_riichi_accepted", "at_furiten"]
METHODS = ["last_self_tsumo", "last_kawa_tile", "ankan_candidates", "kakan_candidates"]


def cans_str(c) -> str:
    return "".join("1" if getattr(c, f) else "0" for f in CANS_FIELDS) + "|" + str(c.target_actor)


def cans_dict(c) -> dict:
    d = {f: bool(getattr(c, f)) for f in CANS_FIELDS + CANS_EXTRA}
    d["target_actor"] = int(c.target_actor)
    return d


def plain(v):
    if isinstance(v, (bytes, bytearray)):
        return list(v)
    if isinstance(v, list):
        return [plain(x) for x in v]
    if hasattr(v, "can_discard"):
        return cans_dict(v)
    return v


def snapshot(ps) -> dict:
    d = {n: plain(getattr(ps, n)) for n in GETTERS}
    for n in METHODS:
        d[n] = plain(getattr(ps, n)())
    return d


def canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def h(b: bytes, n: int) -> str:
    return hashlib.sha256(b).hexdigest()[:n]


def mask_bits(mask) -> int:
    bits = 0
    for i, m in enumerate(mask):
        if m:
            bits |= 1 << i
    return bits


def probes(ps, seat: int, cans, decision: dict | None) -> list[dict]:
    """validate_reaction に渡す決まった手（通るか通らないかを本物と比べる）。"""
    out = [
        {"type": "none"},
        {"type": "hora", "actor": seat, "target": seat},
        {"type": "hora", "actor": seat, "target": int(cans.target_actor)},
        {"type": "reach", "actor": seat},
        {"type": "ryukyoku"},
        {"type": "dahai", "actor": seat, "pai": "1m", "tsumogiri": False},
        {"type": "dahai", "actor": (seat + 1) % 4, "pai": "1m", "tsumogiri": False},
    ]
    t = ps.last_self_tsumo()
    out.append({"type": "dahai", "actor": seat, "pai": t or "9s", "tsumogiri": True})
    for k in ps.ankan_candidates():
        out.append({"type": "ankan", "actor": seat, "consumed": [k] * 4})
    for k in ps.kakan_candidates():
        out.append({"type": "kakan", "actor": seat, "pai": k, "consumed": [k] * 3})
    if decision is not None:
        out.append(decision["reaction"])
    return out


def probe_result(ps, reactions: list[dict]) -> str:
    s = ""
    for r in reactions:
        try:
            ps.validate_reaction(dumps(r))
            s += "1"
        except Exception:
            s += "0"
    return s


def record(ps, i: int, ev_line: str, seat: int, decision: dict | None) -> list:
    cans = ps.update(ev_line)
    rec = [i, cans_str(cans), h(canon(snapshot(ps)).encode(), 16), None, None, None, None, None]
    if cans.can_act:
        obs, mask = ps.encode_obs(4, False)
        rec[3] = mask_bits(mask)
        rec[4] = h(obs.tobytes(), 32)
        if cans.can_ankan or cans.can_kakan:
            ko, km = ps.encode_obs(4, True)
            rec[5] = mask_bits(km)
            rec[6] = h(ko.tobytes(), 32)
        rec[7] = probe_result(ps, probes(ps, seat, cans, decision))
    return rec


def one_game(path: Path) -> dict:
    r = json.loads(path.read_text(encoding="utf-8"))
    events = r["events"]
    dec = {(d["i"], d["seat"]): d for d in r["decisions"]}
    out = {"seed": r["seed"], "file": path.name, "n_events": len(events), "masked": [], "full": []}
    for seat in range(4):
        ps = PlayerState(seat)
        recs = []
        for i, ev in enumerate(events):
            recs.append(record(ps, i, dumps(mask_event(ev, seat)), seat, dec.get((i, seat))))
        out["masked"].append(recs)
    for seat in range(4):
        recs = []
        ps = None
        for i, ev in enumerate(events):
            t = ev["type"]
            if t == "start_kyoku":
                ps = PlayerState(seat)
            if t not in IN_GAME or ps is None:
                continue
            recs.append(record(ps, i, dumps(ev), seat, dec.get((i, seat))))
        out["full"].append(recs)
    return out


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    seed0 = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    total = {"records": 0, "act": 0, "kan": 0}
    for seed in range(seed0, seed0 + n):
        path = PROJ / "logs" / "selfplay" / f"selfplay_{seed}.json"
        g = one_game(path)
        for view in ("masked", "full"):
            for recs in g[view]:
                total["records"] += len(recs)
                total["act"] += sum(1 for x in recs if x[3] is not None)
                total["kan"] += sum(1 for x in recs if x[5] is not None)
        (OUT / f"ps_{seed}.json").write_text(json.dumps(g, separators=(",", ":")), encoding="utf-8")
        print(f"seed={seed}: events {g['n_events']}", flush=True)
    print(json.dumps({"games": n, **total, "seconds": round(time.perf_counter() - t0, 1)}))


if __name__ == "__main__":
    main()
