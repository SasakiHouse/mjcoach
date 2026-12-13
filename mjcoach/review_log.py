"""すでにある牌譜（Mjai 形式）を、コーチ（Mortal）で採点する。

対局中と同じ評価（coach.evaluate）と理由（facts.explain）を、牌譜の中の 1 人の判断すべてに付ける。
結果は対局の牌譜と同じ形で保存できるので、画面の「牌譜」から見直せる。

「実際に何をしたか」の読み取りは mjai-reviewer（src/review/mortal.rs の next_action）と同じ:
  - 次の通知が自分の行動ならそれ
  - 鳴けた・和了れたのに次が他人のツモ・行動なら「見送った」
  - 他人の行動で割り込まれて、そもそも選べなかった場面は採点しない
"""
from __future__ import annotations

from datetime import datetime

from .agents import MortalProcess
from .coach import evaluate
from .facts import explain
from .game import kyoku_name, ranks
from .legal import legal_actions
from .table import IN_GAME, NONE, TableState, mask_event
from .view import snapshot


def next_action(events: list[dict], start: int, seat: int, legal: dict) -> dict | None:
    """牌譜の start 番目以降から、席 seat が実際に選んだ手を読む。選べなかった場面は None。"""
    can_call = bool(legal["pon"]) or any(k["type"] == "daiminkan" for k in legal["kan"])
    can_agari = legal["hora"] is not None
    i = start
    while i < len(events):
        ev = events[i]
        t = ev["type"]
        if t in ("dora", "reach_accepted"):
            i += 1
            continue
        if t == "tsumo":
            return NONE   # 鳴けたが見送った
        if t == "hora":
            for h in events[i:i + 3]:
                if h["type"] == "hora" and h["actor"] == seat:
                    return h
            return NONE if can_agari else None
        if t == "ryukyoku":
            return ev if legal["ryukyoku"] is not None else None
        actor = ev.get("actor")
        if actor is not None and actor != seat:
            return NONE if (can_agari or can_call) else None
        return ev
    return None


def review_events(events: list[dict], seat: int, threshold: float, names: list[str] | None = None,
                  threads: int = 8, with_snapshots: bool = True) -> dict:
    """牌譜を採点して、対局の牌譜と同じ形の記録を返す。"""
    if names is None:
        names = next((e.get("names") for e in events if e["type"] == "start_game"), None) or ["A", "B", "C", "D"]
    names = list(names)
    coach = MortalProcess(seat, threads=threads, tag="review")
    reviews: list[dict] = []
    kyokus: list[dict] = []
    table: TableState | None = None
    start_index = 0
    scores_before = [25000] * 4
    scores = [25000] * 4
    try:
        i = 0
        n = len(events)
        while i < n:
            ev = events[i]
            t = ev["type"]
            coach.send(mask_event(ev, seat))
            reply = coach.recv()
            if t == "start_kyoku":
                table = TableState()
                start_index = i
                scores_before = list(ev["scores"])
            if t in IN_GAME and table is not None:
                table.apply(ev)
                legal = legal_actions(table, seat)
                if legal is not None:
                    actual = next_action(events, i + 1, seat, legal)
                    if actual is not None:
                        r = evaluate(legal, reply, {k: v for k, v in actual.items() if k not in ("deltas", "ura_markers")}, threshold)
                        if r is not None:
                            r.update(explain(table, seat, legal, r))
                            kyoku = "ESW".index(table.bakaze) * 4 + table.kyoku_num - 1
                            r["i"] = i
                            r["kyoku"] = kyoku_name(kyoku, table.honba)
                            r["junme"] = len(table.kawa[seat]) + 1
                            if with_snapshots:
                                r["snapshot"] = snapshot(table, seat, names)
                            reviews.append(r)
            elif t == "hora" and table is not None:
                horas = [ev]
                while i + 1 < n and events[i + 1]["type"] == "hora":
                    i += 1
                    coach.send(events[i])
                    coach.recv()
                    horas.append(events[i])
                ura = max((h.get("ura_markers") or [] for h in horas), key=len)
                try:
                    mine = table.compute_hora([h["actor"] for h in horas], horas[0]["target"], ura)
                    for h, res in zip(horas, table.results[-len(mine):]):
                        if h.get("deltas"):
                            res["deltas"] = h["deltas"]   # 点の移動は牌譜の値を正とする
                except Exception as ex:
                    for h in horas:
                        table.results.append({"type": "ryukyoku", "reason": f"和了（中身の計算に失敗: {type(ex).__name__}）",
                                              "deltas": h.get("deltas") or [0] * 4})
                table.kyoku_deltas = [0] * 4
                for h in horas:
                    for s in range(4):
                        table.kyoku_deltas[s] += (h.get("deltas") or [0] * 4)[s]
            elif t == "ryukyoku" and table is not None:
                deltas = ev.get("deltas") or [0] * 4
                exhaustive = table.tiles_left == 0 and table.last_type == "dahai" and table.pending_abort is None
                if exhaustive:
                    table.compute_exhaustive_ryukyoku()
                    table.results[-1]["deltas"] = deltas
                else:
                    reason = table.pending_abort or ("九種九牌" if table.last_type == "tsumo" else "途中流局")
                    table.compute_abortive_ryukyoku(reason)
                table.kyoku_deltas = list(deltas)
            elif t == "end_kyoku" and table is not None:
                table.finish()
                scores = list(table.scores)
                kyoku = "ESW".index(table.bakaze) * 4 + table.kyoku_num - 1
                kyokus.append({
                    "index": start_index, "kyoku": kyoku, "honba": table.honba, "name": kyoku_name(kyoku, table.honba),
                    "scores_before": scores_before, "scores_after": scores, "kyotaku_after": table.kyotaku,
                    "results": table.results,
                })
            i += 1
    finally:
        coach.kill()
    return {
        "version": 1,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "seconds": 0,
        "seed": 0,
        "names": names,
        "human_seat": seat,
        "rule": "読み込んだ牌譜",
        "final_scores": scores,
        "ranks": ranks(scores),
        "kyokus": kyokus,
        "events": events,
        "decisions": [],
        "coach": reviews,
        "stats": {},
    }
