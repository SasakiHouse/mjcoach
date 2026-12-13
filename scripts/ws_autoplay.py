"""サーバーに画面の代わりにつないで、自動で半荘 1 回を打つ（ブラウザなしの通し確認）。

使い方:  先に  python -m mjcoach.server  を動かしておき、別の窓で
        python scripts\\ws_autoplay.py [乱数の種=1] [でたらめ度 0〜1 = 0.3]

自分の席は、でたらめ度の確率ででたらめに打ち、残りはコーチの推奨（ヒント）どおりに打つ。
コーチの評価・理由・局の結果・牌譜の保存まで、画面と同じやり取りを通す。

確かめる時の追加（どちらも任意）:
  --game-seed N   対局の種（牌山と席）を決める。確認用のサーバーの時だけ効く（同じ種なら同じ対局）
  --record FILE   受け取った文と送った文を 1 行ずつ FILE に書く（直す前と後の比べ用。_cache の中に置く）
"""
from __future__ import annotations

import json
import random
import sys
import time
from collections import Counter

from websockets.sync.client import connect

import os

from _guard import require_test_server

URL = f"ws://127.0.0.1:{os.environ.get('MJCOACH_PORT') or 8765}/ws"


def main() -> None:
    require_test_server()   # 設定を書き換え、対局を牌譜に残すので、確認用のサーバーが相手の時だけ動く
    pos: list[str] = []
    opts: dict[str, str] = {}
    argv = sys.argv[1:]
    while argv:
        a = argv.pop(0)
        if a in ("--game-seed", "--record"):
            opts[a] = argv.pop(0)
        else:
            pos.append(a)
    seed = int(pos[0]) if len(pos) > 0 else 1
    noise = float(pos[1]) if len(pos) > 1 else 0.3
    use_llm = len(pos) > 2 and pos[2] == "llm"
    game_seed = int(opts["--game-seed"]) if "--game-seed" in opts else None
    record: list[str] | None = [] if "--record" in opts else None
    rng = random.Random(seed)
    stats: Counter = Counter()
    samples: list[str] = []
    t0 = time.perf_counter()
    with connect(URL, max_size=None) as ws:
        def send(obj: dict) -> None:
            text = json.dumps(obj, ensure_ascii=False)
            if record is not None:
                record.append(json.dumps({"sent": obj}, ensure_ascii=False))
            ws.send(text)

        def recv(timeout: float | None = None) -> dict:
            text = ws.recv(timeout=timeout)
            if record is not None:
                record.append(text)
            return json.loads(text)

        hello = recv()
        assert hello["t"] == "hello", hello
        old = hello["settings"]
        send({"cmd": "settings", "patch": {"speed": 0, "hint": True, "mode": "instant", "pause_on_bad": True,
                                           "llm": {"enabled": use_llm}}})
        send({"cmd": "new_game"} if game_seed is None else {"cmd": "new_game", "seed": game_seed})
        llm_texts: list[str] = []
        try:
            while True:
                m = recv(timeout=180)
                t = m["t"]
                stats[t] += 1
                if t == "prompt":
                    lg, hint = m["legal"], m.get("hint")
                    action = None
                    if lg["hora"]:
                        action = {"kind": "hora"}
                    elif rng.random() >= noise and hint:
                        b = hint["best"]
                        if b["kind"] == "dahai":
                            action = {"kind": "dahai", "pai": b["tiles"][0], "tsumogiri": b["tiles"][0] == lg["tsumo_pai"]}
                        elif b["kind"] == "reach" and lg["riichi_discards"]:
                            action = {"kind": "reach", "pai": lg["riichi_discards"][0]}
                        elif b["kind"] == "pass" and lg["pass"]:
                            action = {"kind": "pass"}
                        elif b["kind"] in ("chi", "pon", "kan") and lg[b["kind"]]:
                            action = {"kind": b["kind"], "index": 0}
                        elif b["kind"] == "ryukyoku":
                            action = {"kind": "ryukyoku"}
                    if action is None:
                        calls = [("chi", i) for i in range(len(lg["chi"]))] + [("pon", i) for i in range(len(lg["pon"]))]
                        if lg["reach"] and lg["riichi_discards"] and rng.random() < 0.5:
                            action = {"kind": "reach", "pai": rng.choice(lg["riichi_discards"])}
                        elif calls and rng.random() < 0.4:
                            k, i = rng.choice(calls)
                            action = {"kind": k, "index": i}
                        elif lg["discards"]:
                            pai = rng.choice(lg["discards"])
                            action = {"kind": "dahai", "pai": pai, "tsumogiri": pai == lg["tsumo_pai"]}
                        else:
                            action = {"kind": "pass"}
                    stats["act:" + action["kind"]] += 1
                    send({"cmd": "act", "id": m["id"], "action": action})
                elif t == "review":
                    r = m["review"]
                    stats["review_bad" if r["bad"] else ("review_same" if r["same"] else "review_minor")] += 1
                    if r["bad"]:
                        if len(samples) < 12:
                            samples.append(f"  {r['kyoku']} {r['junme']}巡: {r['actual']['text']} → 推奨 {r['best']['text']}"
                                           f"（差 {r['diff']:.2f}）: " + " / ".join(r["reasons"]))
                        if any("評価値の差のみ" in x for x in r["reasons"]):
                            stats["理由なし"] += 1
                        send({"cmd": "continue"})
                elif t == "kyoku_end":
                    res = "、".join(
                        (f"和了 {x['detail']['total']}点" if x["type"] == "hora" else x["reason"]) for x in m["results"])
                    print(f"{m['name']}: {res} → {m['scores_after']}")
                    send({"cmd": "continue"})
                elif t == "review_llm":
                    stats["llm_ok" if m.get("text") else "llm_rejected"] += 1
                    if m.get("text"):
                        llm_texts.append(m["text"])
                elif t == "llm_status":
                    print("LLM:", m["text"])
                elif t == "game_end":
                    print(f"半荘終了: 点数 {m['final_scores']}、順位 {m['ranks']}（自分は {m['human']} 番）、牌譜 {m['id']}")
                    if use_llm:
                        # 残りの解説が届くのを少し待つ
                        want = stats["review_bad"]
                        end = time.time() + 60
                        while stats["llm_ok"] + stats["llm_rejected"] < want and time.time() < end:
                            try:
                                x = json.loads(ws.recv(timeout=5))
                            except TimeoutError:
                                continue
                            if x["t"] == "review_llm":
                                stats["llm_ok" if x.get("text") else "llm_rejected"] += 1
                                if x.get("text"):
                                    llm_texts.append(x["text"])
                    break
                elif t == "error":
                    print("サーバーのエラー:", m["text"])
                    sys.exit(1)
        finally:
            send({"cmd": "settings", "patch": {k: old[k] for k in ("speed", "hint", "mode", "pause_on_bad", "llm")}})
            time.sleep(0.5)
            if record is not None:
                with open(opts["--record"], "w", encoding="utf-8", newline="\n") as f:
                    f.write("\n".join(record) + "\n")
    if use_llm:
        print(f"LLM の解説: 採用 {stats['llm_ok']} 件、不採用 {stats['llm_rejected']} 件。例:")
        for x in llm_texts[:4]:
            print("  ・" + x)
    print(f"所要 {time.perf_counter() - t0:.0f} 秒")
    print("やり取り:", dict(stats))
    print("悪手の指摘の例:")
    print("\n".join(samples))


if __name__ == "__main__":
    main()
