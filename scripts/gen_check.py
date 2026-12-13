"""Game の進行を作り直した時に、同じ種なら記録が完全に同じかを確かめる（でたらめ打ち 4 人）。

使い方:
  python scripts\\gen_check.py save    <フォルダ> [半荘の数=30] [最初の種=1]   # 今の game.py で記録を保存
  python scripts\\gen_check.py compare <フォルダ> [半荘の数=30] [最初の種=1]   # 今の game.py の記録と比べる
  python scripts\\gen_check.py compare <フォルダ> 30 1 steps                     # 同じく、Game.steps() を外から回して

比べるもの: events・kyokus・final_scores・ranks・decisions・stats と、on_event が呼ばれた順番と
その時の卓の状態（view.snapshot。画面に送る形）。時刻（started_at・seconds）だけ除く。
フォルダは _cache の中に置く（例: _cache\\gen-check\\before）。
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJ))

from mjcoach.agents import RandomAgent  # noqa: E402
from mjcoach.game import Game  # noqa: E402
from mjcoach.table import IN_GAME  # noqa: E402
from mjcoach.view import snapshot  # noqa: E402

KEYS = ("events", "kyokus", "final_scores", "ranks", "decisions", "stats", "seed", "names", "human_seat")


def play(seed: int, via_steps: bool = False) -> dict:
    """via_steps: run() を使わず、Game.steps() を外から回す（ブラウザ用の websession.py と同じ回し方。
    on_event の代わりに track_view で卓の状態を進め、yield の後で同じ物を記録する）。"""
    agents = [RandomAgent(seed * 10 + i, call_rate=0.15 + 0.2 * i) for i in range(4)]
    trace: list[str] = []
    names = [a.name for a in agents]

    def on_event(ev: dict, view, k) -> None:
        if ev["type"] in IN_GAME:
            s = json.dumps(snapshot(view, seed % 4, names), ensure_ascii=False, sort_keys=True)
            trace.append(ev["type"] + ":" + hashlib.sha256(s.encode("utf-8")).hexdigest()[:16])
        else:
            trace.append(ev["type"] + (":k" if k is not None else ":-"))

    if not via_steps:
        rec = Game(agents, seed=seed, on_event=on_event, human_seat=seed % 4).run()
    else:
        from mjcoach.table import mask_event
        game = Game(agents, seed=seed, human_seat=seed % 4, track_view=True)
        for s, a in enumerate(agents):
            a.start(s)
        gen = game.steps()
        try:
            ev, legals = next(gen)
            while True:
                on_event(ev, game.view, game.step_kyoku)
                for s, a in enumerate(agents):
                    a.post(mask_event(ev, s), legals[s])
                ev, legals = gen.send([a.collect() for a in agents])
        except StopIteration as stop:
            rec = stop.value
    out = {key: rec[key] for key in KEYS}
    out["on_event"] = trace
    return json.loads(json.dumps(out, ensure_ascii=False))


def main() -> None:
    mode, folder = sys.argv[1], Path(sys.argv[2])
    n = int(sys.argv[3]) if len(sys.argv) > 3 else 30
    seed0 = int(sys.argv[4]) if len(sys.argv) > 4 else 1
    via_steps = len(sys.argv) > 5 and sys.argv[5] == "steps"
    folder.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    bad = 0
    events = decisions = calls = 0
    for g in range(n):
        seed = seed0 + g
        rec = play(seed, via_steps)
        events += len(rec["events"])
        decisions += len(rec["decisions"])
        calls += len(rec["on_event"])
        path = folder / f"seed_{seed}.json"
        if mode == "save":
            path.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
            continue
        old = json.loads(path.read_text(encoding="utf-8"))
        diff = [k for k in sorted(set(old) | set(rec)) if old.get(k) != rec.get(k)]
        if diff:
            bad += 1
            print(f"seed={seed}: ずれ {diff}")
    dt = time.perf_counter() - t0
    if mode == "save":
        print(f"{n} 半荘を保存（通知 {events}、判断 {decisions}、on_event {calls} 回）、{dt:.1f} 秒")
    else:
        print(f"{n} 半荘を比べた: 一致 {n - bad}、ずれ {bad}（通知 {events}、判断 {decisions}、on_event {calls} 回）、{dt:.1f} 秒")
        if bad:
            sys.exit(1)


if __name__ == "__main__":
    main()
