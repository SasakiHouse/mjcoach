"""Mortal 自身の卓エンジンが出した牌譜と、こちらの卓エンジンを突き合わせる。

牌譜は scripts\\gen_reference_logs.py で作る（tests\\reference_logs\\*.json.gz）。
全部の和了の点の移動・流局の点の移動・途中流局の判定・次の局と本場と供託・半荘の終了が一致すること。

直接動かすと集計も出る:  python tests\\test_reference_replay.py
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjcoach.replay import load_events, verify_game  # noqa: E402

LOG_DIR = Path(__file__).resolve().parent / "reference_logs"


def reference_files() -> list[Path]:
    # 同じ種の a〜d は、4 人とも同じ Mortal なので中身が同じ。a だけ使う
    return sorted(LOG_DIR.glob("*_a.json.gz"))


def run_all(verbose: bool = False) -> dict:
    total: Counter = Counter()
    yaku: Counter = Counter()
    reasons: Counter = Counter()
    files = reference_files()
    for f in files:
        stats = verify_game(load_events(f))
        total["半荘"] += 1
        total["局"] += stats["kyoku"]
        total["和了"] += stats["hora"]
        total["流局"] += stats["ryukyoku"]
        yaku.update(stats["yaku"])
        reasons.update(stats["reasons"])
    if verbose:
        print(f"{total['半荘']} 半荘・{total['局']} 局・和了 {total['和了']} 回・流局 {total['流局']} 回が、Mortal の卓エンジンと全部一致")
        print("流局の内訳:", dict(reasons))
        print("出た役:", ", ".join(f"{k} {v}" for k, v in yaku.most_common()))
    return {"total": total, "yaku": yaku, "reasons": reasons}


def test_reference_logs_match():
    files = reference_files()
    assert files, "答え合わせ用の牌譜が無い。scripts\\gen_reference_logs.py を先に動かす"
    res = run_all()
    assert res["total"]["和了"] > 0


if __name__ == "__main__":
    run_all(verbose=True)
