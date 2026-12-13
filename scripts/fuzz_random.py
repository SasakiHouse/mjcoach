"""でたらめ打ち 4 人で半荘をたくさん回し、卓エンジンが止まらないか見る（Mortal を使わないので速い）。

使い方:  python scripts\\fuzz_random.py [半荘の数=200] [最初の乱数の種=1]

見るもの: 例外が出ないこと、点数の合計が保たれること（合計 = 100000 − 卓に残った供託）、
和了・流局の種類ごとの回数。
"""
from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjcoach.agents import RandomAgent  # noqa: E402
from mjcoach.game import Game  # noqa: E402


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    seed0 = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    stats: Counter = Counter()
    yaku: Counter = Counter()
    t0 = time.perf_counter()
    for g in range(n):
        seed = seed0 + g
        agents = [RandomAgent(seed * 10 + i, call_rate=0.15 + 0.2 * i) for i in range(4)]
        try:
            rec = Game(agents, seed=seed).run()
        except Exception:
            print(f"半荘 seed={seed} で失敗")
            raise
        total = sum(rec["final_scores"])
        assert total == 100000, f"seed={seed}: 点数の合計が {total}"
        stats["半荘"] += 1
        stats["局"] += len(rec["kyokus"])
        for k in rec["kyokus"]:
            assert sum(k["scores_after"]) + k["kyotaku_after"] * 1000 == 100000, f"seed={seed} {k['name']}: 合計が合わない"
            for r in k["results"]:
                if r["type"] == "hora":
                    stats["和了"] += 1
                    stats["ロン" if r["actor"] != r["target"] else "ツモ"] += 1
                    if r["pao"] is not None:
                        stats["包"] += 1
                    for name, _ in r["detail"]["yaku"]:
                        yaku[name] += 1
                    assert sum(r["deltas"]) >= 0
                else:
                    stats[r["reason"]] += 1
            if len([r for r in k["results"] if r["type"] == "hora"]) >= 2:
                stats["ダブロン以上"] += 1
        if rec["kyokus"][-1]["kyoku"] >= 8:
            stats["西入した半荘"] += 1
        if min(rec["final_scores"]) < 0:
            stats["飛びで終わった半荘"] += 1
    dt = time.perf_counter() - t0
    print(f"{n} 半荘を {dt:.1f} 秒で完走（例外なし、点数の合計も全部一致）")
    for key, v in stats.most_common():
        print(f"  {key}: {v}")
    print("役:", ", ".join(f"{k} {v}" for k, v in yaku.most_common()))


if __name__ == "__main__":
    main()
