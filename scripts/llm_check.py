"""M5 の確認: 保存した牌譜の悪手の指摘を、ローカル LLM（Ollama）で解説文にしてみる。

使い方:  python scripts\\llm_check.py [牌譜の id（省くと一番新しいもの）] [件数=5] [モデル名]

見るもの: 解説文が返ること、かかった時間、渡していない数字や牌が文に入っていないこと
（入っていたら、その解説は捨てられて「不採用」と出る）。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJ))

from mjcoach import llm, settings as settings_mod  # noqa: E402


def main() -> None:
    games = PROJ / "logs" / "games"
    gid = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] != "-" else None
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    cfg = dict(settings_mod.load()["llm"])
    if len(sys.argv) > 3:
        cfg["model"] = sys.argv[3]
    path = games / f"{gid}.json" if gid else max(
        (p for p in games.glob("*.json") if not p.name.endswith(".meta.json")), key=lambda p: p.stat().st_mtime)
    rec = json.loads(path.read_text(encoding="utf-8"))
    st = llm.status(cfg)
    print("LLM の状態:", st["text"])
    if not st["ok"]:
        sys.exit(1)
    bad = sorted((r for r in rec.get("coach") or [] if r["bad"]), key=lambda r: -r["diff"])[:n]
    ok = 0
    for r in bad:
        src = llm.facts_text(r)
        t0 = time.perf_counter()
        text = llm.explain(r, cfg)
        dt = time.perf_counter() - t0
        print("-" * 70)
        print(src)
        print(f"→ 解説（{dt:.1f} 秒）: {text if text else '不採用（返事なし、または渡していない数字・牌が入っていた）'}")
        ok += bool(text)
    print("-" * 70)
    print(f"{len(bad)} 件のうち {ok} 件で解説が採用された（{path.name}、モデル {cfg['model']}）")


if __name__ == "__main__":
    main()
