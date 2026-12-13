"""ws_autoplay.py --record で書いた 2 つの記録（受け取った文と送った文の列）を比べる。

使い方:  python scripts\\ws_record_compare.py <記録 A> <記録 B>

対局の中身でない違いだけを除いて、全部同じかを見る:
  - prompt の id（と、それに答えた act の id）は、出てきた順の番号に置き換える
  - 牌譜の名前（game_end の id）の日時の部分を消す（種の部分は残す）
  - 最初の hello の state（前に打った対局が残っている）は phase だけ見る
"""
from __future__ import annotations

import json
import re
import sys

_STEM = re.compile(r"^\d{8}-\d{6}_")


def normalize(lines: list[dict]) -> list[dict]:
    ids: dict[int, int] = {}

    def pid(x):
        if isinstance(x, int):
            ids.setdefault(x, len(ids) + 1)
            return ids[x]
        return x

    def fix(obj):
        if isinstance(obj, dict):
            out = {k: fix(v) for k, v in obj.items()}
            if out.get("t") == "prompt" and "id" in out:
                out["id"] = pid(obj["id"])
            if out.get("cmd") == "act" and "id" in out:
                out["id"] = pid(obj["id"])
            if out.get("t") == "game_end" and isinstance(out.get("id"), str):
                out["id"] = _STEM.sub("<time>_", out["id"])
            return out
        if isinstance(obj, list):
            return [fix(v) for v in obj]
        return obj

    out = []
    for n, m in enumerate(lines):
        if n == 0 and m.get("t") == "hello":
            m = dict(m, state={"phase": m["state"].get("phase")})
        out.append(fix(m))
    return out


def load(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def compare(a: list[dict], b: list[dict]) -> list[int]:
    na, nb = normalize(a), normalize(b)
    bad = [i for i, (x, y) in enumerate(zip(na, nb)) if x != y]
    if len(na) != len(nb):
        bad.append(min(len(na), len(nb)))
    return bad


def main() -> None:
    a, b = load(sys.argv[1]), load(sys.argv[2])
    bad = compare(a, b)
    kinds: dict[str, int] = {}
    for m in a:
        k = m.get("t") or ("sent:" + m["sent"].get("cmd", "?"))
        kinds[k] = kinds.get(k, 0) + 1
    print(f"A {len(a)} 文 / B {len(b)} 文、ずれ {len(bad)} 件  内訳(A): {kinds}")
    for i in bad[:5]:
        print(f"  {i}: A {json.dumps(a[i], ensure_ascii=False)[:300] if i < len(a) else '(なし)'}")
        print(f"  {i}: B {json.dumps(b[i], ensure_ascii=False)[:300] if i < len(b) else '(なし)'}")
    if bad:
        sys.exit(1)


if __name__ == "__main__":
    main()
