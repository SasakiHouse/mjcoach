"""M1 の確認: Mortal 4 体を、こちらの卓エンジンで対局させる（画面なし）。

使い方:  python scripts\\m1_selfplay.py [半荘の数=4] [同時に回す数=4] [最初の種=1000]

  - 4 体とも子プロセス。Mjai の JSON を標準入出力でやり取りする
  - 毎回の通知で、Mortal の合法手（mask_bits）と卓の合法手が一致するか突き合わせる（strict）
  - 牌譜は logs\\selfplay\\ に保存する（.json と .mjson）
"""
from __future__ import annotations

import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJ))


def play_one(seed: int, threads: int) -> dict:
    from mjcoach.agents import MortalAgent
    from mjcoach.game import Game, save_record

    agents = [MortalAgent(f"Mortal{i}", threads=threads) for i in range(4)]
    rec = Game(agents, seed=seed, strict=True).run()
    path = save_record(rec, PROJ / "logs" / "selfplay", stem=f"selfplay_{seed}")
    out = {"seed": seed, "path": str(path), "seconds": rec["seconds"], "final_scores": rec["final_scores"],
           "kyokus": len(rec["kyokus"]), "stats": rec["stats"], "results": Counter(), "yaku": Counter()}
    for k in rec["kyokus"]:
        for r in k["results"]:
            if r["type"] == "hora":
                out["results"]["和了"] += 1
                for name, _ in r["detail"]["yaku"]:
                    out["yaku"][name] += 1
            else:
                out["results"][r["reason"]] += 1
    return out


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 4
    workers = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    seed0 = int(sys.argv[3]) if len(sys.argv) > 3 else 1000
    threads = 2
    t0 = time.perf_counter()
    total: Counter = Counter()
    results: Counter = Counter()
    yaku: Counter = Counter()
    failed = 0
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(play_one, seed0 + i, threads): seed0 + i for i in range(n)}
        for fut in as_completed(futs):
            seed = futs[fut]
            try:
                r = fut.result()
            except Exception as e:  # 1 つ失敗しても残りは続ける
                failed += 1
                print(f"seed={seed}: 失敗 {type(e).__name__}: {str(e)[:1500]}")
                continue
            total["半荘"] += 1
            total["局"] += r["kyokus"]
            total["通知"] += r["stats"]["events"]
            total["判断"] += r["stats"]["decisions"]
            total["合法手の突き合わせ"] += r["stats"]["mask_checks"]
            results.update(r["results"])
            yaku.update(r["yaku"])
            print(f"seed={seed}: {r['kyokus']} 局、{r['seconds']:.0f} 秒、最終 {r['final_scores']}")
    dt = time.perf_counter() - t0
    print()
    print(f"{total['半荘']} 半荘を完走（失敗 {failed}）、全体で {dt:.0f} 秒")
    print(f"  局 {total['局']}、通知 {total['通知']}、Mortal の判断 {total['判断']}、合法手の突き合わせ {total['合法手の突き合わせ']} 回（全部一致）")
    print("  結果:", dict(results))
    print("  役:", ", ".join(f"{k} {v}" for k, v in yaku.most_common()))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
