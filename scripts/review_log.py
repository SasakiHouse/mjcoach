"""すでにある牌譜を、このツールのコーチ（Mortal）で採点して、画面の「牌譜」で見直せるようにする。

使い方:  python scripts\\review_log.py <牌譜のファイル> [席の番号 0〜3] [閾値]

  牌譜のファイル: Mjai 形式（.mjson / .json.gz、1 行 1 通知）、このツールの .json、
                 または mjai.ekyu.moe の検討データ（report.json。中の mjai_log と player_id を使う）
  席の番号を省くと、検討データなら player_id、それ以外は 0。

採点した結果は logs\\games\\ に保存され、画面の「牌譜」タブに並ぶ。
評価値の差の分布も出す（悪手とみなす閾値を決める材料）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJ))

from mjcoach import settings as settings_mod  # noqa: E402
from mjcoach.game import save_record  # noqa: E402
from mjcoach.replay import load_events  # noqa: E402
from mjcoach.review_log import review_events  # noqa: E402
from mjcoach.server import GAMES_DIR, write_meta  # noqa: E402


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    path = Path(sys.argv[1])
    seat = None
    events = None
    if path.suffix == ".json":
        obj = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(obj, dict) and "mjai_log" in obj:
            events = obj["mjai_log"]
            seat = obj.get("player_id")
    if events is None:
        events = load_events(path)
    if len(sys.argv) > 2:
        seat = int(sys.argv[2])
    if seat is None:
        seat = 0
    threshold = float(sys.argv[3]) if len(sys.argv) > 3 else float(settings_mod.load()["threshold"])

    rec = review_events(events, seat, threshold)
    out = save_record(rec, GAMES_DIR, stem=f"review-{path.stem}-{seat}")
    write_meta(out, rec)

    rv = rec["coach"]
    same = sum(1 for r in rv if r["same"])
    diffs = sorted(r["diff"] for r in rv if not r["same"])
    print(f"{len(rec['kyokus'])} 局、自分の判断 {len(rv)} 回、Mortal と一致 {same} 回（{same * 100 // max(1, len(rv))}%）")
    if diffs:
        def pct(p: float) -> float:
            return diffs[min(len(diffs) - 1, int(len(diffs) * p))]
        print(f"一致しなかった {len(diffs)} 回の評価値の差: 中央 {pct(0.5):.2f}、上位 25% {pct(0.75):.2f}、上位 10% {pct(0.9):.2f}、最大 {diffs[-1]:.2f}")
        for th in (0.3, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0):
            print(f"  閾値 {th}: 指摘 {sum(1 for d in diffs if d >= th)} 回")
    print(f"今の閾値 {threshold} での指摘（差の大きい順）:")
    for r in sorted((r for r in rv if r["bad"]), key=lambda r: -r["diff"]):
        print(f"  {r['kyoku']} {r['junme']}巡: {r['actual']['text']} → 推奨 {r['best']['text']}（差 {r['diff']:.2f}）: " + " / ".join(r["reasons"]))
    print(f"保存: {out}")


if __name__ == "__main__":
    main()
