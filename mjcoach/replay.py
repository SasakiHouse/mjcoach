"""牌譜（Mjai 形式）を卓の状態に当てはめて再生する。

用途:
  - テスト: Mortal 自身の卓エンジンが出した牌譜と、こちらの点数計算・進行の判定を突き合わせる
  - 振り返り: 保存した牌譜の好きな局面を見直す
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

from .game import HANCHAN, next_step, should_end_before, top_seat
from .table import IN_GAME, TableState


def load_events(path: str | Path) -> list[dict]:
    """.json.gz / .mjson（1 行 1 通知）か、このツールの .json（全部入り）を読む。"""
    p = Path(path)
    if p.suffix == ".gz":
        text = gzip.open(p, "rt", encoding="utf-8").read()
    else:
        text = p.read_text(encoding="utf-8")
    text = text.strip()
    if text.startswith("{") and "\n" not in text:
        obj = json.loads(text)
        if "events" in obj:
            return obj["events"]
        return [obj]
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def split_kyokus(events: list[dict]) -> list[list[dict]]:
    """start_kyoku〜end_kyoku ごとに分ける。"""
    out: list[list[dict]] = []
    cur: list[dict] | None = None
    for ev in events:
        if ev["type"] == "start_kyoku":
            cur = [ev]
        elif cur is not None:
            cur.append(ev)
            if ev["type"] == "end_kyoku":
                out.append(cur)
                cur = None
    return out


class Mismatch(Exception):
    pass


def verify_kyoku(kyoku_events: list[dict]) -> TableState:
    """1 局ぶんの牌譜を再生し、点の移動と途中流局の判定を突き合わせる。合わなければ Mismatch。

    牌譜の hora には裏ドラ表示牌が、和了者がリーチしている時だけ入っている（Mortal の卓エンジンの仕様）。
    """
    table = TableState()
    n = len(kyoku_events)
    i = 0
    while i < n:
        ev = kyoku_events[i]
        t = ev["type"]
        if t in IN_GAME:
            table.apply(ev)
            nxt = kyoku_events[i + 1]["type"] if i + 1 < n else None
            # 途中流局の判定の突き合わせ
            if table.pending_abort == "四風連打" and nxt != "ryukyoku":
                raise Mismatch(f"四風連打のはずなのに次が {nxt}")
            if table.pending_abort == "四家立直":
                # Mortal の卓エンジンは 1 枚ツモらせてから流局にする
                after = [e["type"] for e in kyoku_events[i + 1:i + 3]]
                if "ryukyoku" not in after:
                    raise Mismatch(f"四家立直のはずなのに次が {after}")
            if t == "dahai" and table.check_four_kan and nxt not in ("hora", "ryukyoku"):
                raise Mismatch(f"四槓散了のはずなのに次が {nxt}")
            i += 1
            continue

        if t == "hora":
            horas = []
            while i < n and kyoku_events[i]["type"] == "hora":
                horas.append(kyoku_events[i])
                i += 1
            target = horas[0]["target"]
            actors = [h["actor"] for h in horas]
            ura_full = max((h.get("ura_markers") or [] for h in horas), key=len)
            if any(table.riichi_accepted[a] for a in actors) and len(ura_full) != len(table.dora_markers):
                raise Mismatch(f"裏ドラ表示牌の枚数 {len(ura_full)} が表ドラ {len(table.dora_markers)} と違う")
            mine = table.compute_hora(actors, target, ura_full)
            if [m[0]["actor"] for m in mine] != actors:
                raise Mismatch(f"和了の順番が違う: 牌譜 {actors} / こちら {[m[0]['actor'] for m in mine]}")
            for h, (m_ev, detail) in zip(horas, mine):
                if h["deltas"] != m_ev["deltas"]:
                    raise Mismatch(
                        f"点の移動が違う: 牌譜 {h['deltas']} / こちら {m_ev['deltas']}  "
                        f"和了 {h['actor']} 放銃 {h['target']} {detail.to_json()}  "
                        f"手 {table.hands[h['actor']]} 副露 {[m.to_json() for m in table.melds[h['actor']]]} "
                        f"和了牌 {table.last_pai if h['actor'] != h['target'] else table.last_tsumo[h['actor']]} "
                        f"ドラ表示 {table.dora_markers} 裏 {h.get('ura_markers')}"
                    )
            continue

        if t == "ryukyoku":
            prev = kyoku_events[i - 1]["type"]
            exhaustive = table.tiles_left == 0 and prev == "dahai" and table.pending_abort is None and not table.check_four_kan
            if exhaustive:
                m_ev = table.compute_exhaustive_ryukyoku()
            else:
                if prev == "tsumo" and table.pending_abort is None:
                    reason = "九種九牌"
                    cans = table.cans[kyoku_events[i - 1]["actor"]]
                    if not (cans and cans.can_ryukyoku):
                        raise Mismatch("九種九牌ができない局面で流局している")
                elif table.pending_abort:
                    reason = table.pending_abort
                elif table.check_four_kan:
                    reason = "四槓散了"
                else:
                    raise Mismatch(f"流局の理由が分からない（直前 {prev}、残り {table.tiles_left} 枚）")
                m_ev = table.compute_abortive_ryukyoku(reason)
            if ev.get("deltas") != m_ev["deltas"]:
                raise Mismatch(f"流局の点の移動が違う: 牌譜 {ev.get('deltas')} / こちら {m_ev['deltas']}（{table.results[-1]}）")
            i += 1
            continue

        if t == "end_kyoku":
            table.finish()
            i += 1
            continue

        raise Mismatch(f"想定外の通知 {ev}")
    return table


def verify_game(events: list[dict], length: int = HANCHAN) -> dict:
    """半荘 1 回ぶんの牌譜を突き合わせる。局ごとの点数と、次の局・本場・供託・終了の判定も見る。"""
    kyokus = split_kyokus(events)
    stats = {"kyoku": 0, "hora": 0, "ryukyoku": 0, "yaku": {}, "reasons": {}}
    kyoku, honba, kyotaku, in_renchan = 0, 0, 0, False
    scores = [25000] * 4
    for idx, kev in enumerate(kyokus):
        sk = kev[0]
        where = f"{idx + 1} 局目（{sk['bakaze']}{sk['kyoku']} {sk['honba']}本場）"
        if should_end_before(kyoku, scores, in_renchan, length):
            raise Mismatch(f"{where}: こちらの判定では半荘は終わっているのに牌譜は続いている")
        want = {"kyoku": kyoku % 4 + 1, "bakaze": "ESW"[kyoku // 4], "honba": honba, "kyotaku": kyotaku,
                "oya": kyoku % 4, "scores": scores}
        got = {key: sk[key] for key in want}
        if want != got:
            raise Mismatch(f"{where}: 局の始まりが違う: 牌譜 {got} / こちら {want}")
        try:
            table = verify_kyoku(kev)
        except Mismatch as ex:
            raise Mismatch(f"{where}: {ex}") from ex
        scores = list(table.scores)
        kyotaku = table.kyotaku
        stats["kyoku"] += 1
        for r in table.results:
            if r["type"] == "hora":
                stats["hora"] += 1
                for name, _ in r["detail"]["yaku"]:
                    stats["yaku"][name] = stats["yaku"].get(name, 0) + 1
            else:
                stats["ryukyoku"] += 1
                stats["reasons"][r["reason"]] = stats["reasons"].get(r["reason"], 0) + 1

        class _K:  # next_step が見る値だけを持たせる
            pass
        k = _K()
        k.scores, k.has_abortive_ryukyoku, k.can_renchan, k.has_hora = scores, table.has_abortive_ryukyoku, table.can_renchan, table.has_hora
        done, kyoku, honba, in_renchan = next_step(kyoku, honba, k, length)
        is_last = idx == len(kyokus) - 1
        if done != is_last and not (is_last and should_end_before(kyoku, scores, in_renchan, length)):
            raise Mismatch(f"{where}: 半荘の終了の判定が違う（こちら 終了={done}、牌譜 最後の局={is_last}）")
        if done:
            break
    final = list(scores)
    if kyotaku > 0:
        final[top_seat(final)] += kyotaku * 1000
    stats["final_scores"] = final
    return stats
