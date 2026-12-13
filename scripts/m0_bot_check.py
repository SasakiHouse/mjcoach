"""M0 の確認: Mortal のボット 1 体を子プロセスで起動し、Mjai の JSON を流して返事を見る。

使い方（プロジェクトのフォルダで）:
    . .\\scripts\\env.ps1
    python scripts\\m0_bot_check.py

確かめること
  1. レビュー用モード（MORTAL_REVIEW_MODE=1）: どの通知にも必ず 1 行返る。打牌には meta が付く。
  2. meta の読み方: q_values の個数 = mask_bits で立っているビットの数。
  3. ふつうのモード: 返事が要らない通知には何も返さない（最初に返るのは打牌）。
  4. 1 手あたりの時間。
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
MORTAL_DIR = PROJ / "vendor" / "Mortal" / "mortal"
MORTAL_CFG = PROJ / "config" / "mortal.toml"

# 行動番号（libriichi/src/consts.rs と agent/mortal.rs で確認した並び）
TILES = (
    [f"{n}m" for n in range(1, 10)]
    + [f"{n}p" for n in range(1, 10)]
    + [f"{n}s" for n in range(1, 10)]
    + ["E", "S", "W", "N", "P", "F", "C"]
    + ["5mr", "5pr", "5sr"]
)
ACTION_NAMES = TILES + ["リーチ", "チー(低)", "チー(中)", "チー(高)", "ポン", "カン", "和了", "九種九牌", "パス"]
assert len(ACTION_NAMES) == 46


def decode_meta(meta: dict) -> list[tuple[str, float]]:
    """mask_bits と q_values から (行動名, 評価値) を評価値の高い順に返す。"""
    mask = meta["mask_bits"]
    labels = [i for i in range(46) if (mask >> i) & 1]
    q = meta.get("q_values", [])
    assert len(q) == len(labels), f"q_values {len(q)} 個 / 合法手 {len(labels)} 個で数が合わない"
    return sorted(((ACTION_NAMES[i], v) for i, v in zip(labels, q)), key=lambda x: -x[1])


def make_wall(seed: int) -> list[str]:
    wall = []
    for t in TILES[:34]:
        wall += [t] * 4
    for aka, base in (("5mr", "5m"), ("5pr", "5p"), ("5sr", "5s")):
        wall[wall.index(base)] = aka
    assert len(wall) == 136
    random.Random(seed).shuffle(wall)
    return wall


class Bot:
    def __init__(self, player_id: int, review_mode: bool):
        env = dict(os.environ)
        env["MORTAL_CFG"] = str(MORTAL_CFG)
        env["MORTAL_REVIEW_MODE"] = "1" if review_mode else "0"
        t0 = time.perf_counter()
        self.proc = subprocess.Popen(
            [sys.executable, "mortal.py", str(player_id)],
            cwd=MORTAL_DIR,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        self.started_at = t0

    def send(self, ev: dict) -> None:
        self.proc.stdin.write(json.dumps(ev, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def recv(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read()
            raise RuntimeError("ボットが返事をせずに終わった:\n" + err)
        return json.loads(line)

    def kill(self) -> None:
        # レビュー用モードは入力を閉じると別のモデル（GRP）を読みに行って失敗するので、閉じずに止める
        self.proc.kill()
        self.proc.wait()


def start_events(wall: list[str], me: int):
    """配牌までの通知を作る。自分以外の手牌は見えないので "?"。"""
    hands = [wall[i * 13:(i + 1) * 13] for i in range(4)]
    rest = wall[52:]
    dora_marker = rest.pop()
    tehais = [hands[i] if i == me else ["?"] * 13 for i in range(4)]
    evs = [
        {"type": "start_game", "names": ["A", "B", "C", "D"]},
        {
            "type": "start_kyoku", "bakaze": "E", "dora_marker": dora_marker, "kyoku": 1,
            "honba": 0, "kyotaku": 0, "oya": 0, "scores": [25000] * 4, "tehais": tehais,
        },
    ]
    return evs, hands, rest, dora_marker


def check_review_mode(seed: int = 1, turns: int = 8) -> None:
    print("=== 1. レビュー用モード（必ず返事が来る）===")
    me = 0
    wall = make_wall(seed)
    evs, hands, rest, dora_marker = start_events(wall, me)
    bot = Bot(me, review_mode=True)

    for ev in evs:
        bot.send(ev)
        rep = bot.recv()
        assert rep["type"] == "none", rep
    print(f"起動して配牌を受け取るまで {time.perf_counter() - bot.started_at:.1f} 秒")
    print("配牌:", " ".join(hands[me]), "/ ドラ表示:", dora_marker)

    times = []
    for turn in range(turns):
        # 自分のツモ
        pai = rest.pop(0)
        t0 = time.perf_counter()
        bot.send({"type": "tsumo", "actor": me, "pai": pai})
        rep = bot.recv()
        dt = time.perf_counter() - t0
        times.append(dt)
        meta = rep.get("meta", {})
        ranked = decode_meta(meta)
        top3 = ", ".join(f"{a} {q:+.3f}" for a, q in ranked[:3])
        print(f"{turn + 1:2d} 巡目 ツモ {pai:3s} → {rep['type']} {rep.get('pai', '')}"
              f"（{dt * 1000:.0f} ms、合法手 {len(ranked)}、シャンテン {meta.get('shanten')}）  上位: {top3}")
        if rep["type"] != "dahai":
            # リーチ・暗槓・ツモ和了などを選んだらここで確認を終える
            print("   打牌以外を選んだので、この確認はここまで")
            break
        # 選んだ打牌を卓から知らせる（返事は none のはず）
        bot.send({"type": "dahai", "actor": me, "pai": rep["pai"], "tsumogiri": rep["tsumogiri"]})
        assert bot.recv()["type"] == "none"

        # 他の 3 人はツモ切り。鳴ける時は鳴きの候補が返るが、ここでは無視して進める
        for other in (1, 2, 3):
            pai_o = rest.pop(0)
            bot.send({"type": "tsumo", "actor": other, "pai": "?"})
            assert bot.recv()["type"] == "none"
            t0 = time.perf_counter()
            bot.send({"type": "dahai", "actor": other, "pai": pai_o, "tsumogiri": True})
            rep_o = bot.recv()
            mask = rep_o.get("meta", {}).get("mask_bits", 0)
            if mask:
                ranked_o = decode_meta(rep_o["meta"])
                top = ", ".join(f"{a} {q:+.3f}" for a, q in ranked_o[:3])
                print(f"     {other} 番の打牌 {pai_o} に反応できる → {rep_o['type']}"
                      f"（{(time.perf_counter() - t0) * 1000:.0f} ms）  候補: {top}")
    bot.kill()
    if times:
        print(f"自分の番の 1 手: 初回 {times[0] * 1000:.0f} ms、2 手目以降の平均 "
              f"{(sum(times[1:]) / max(1, len(times) - 1)) * 1000:.0f} ms")


def check_normal_mode(seed: int = 1) -> None:
    print()
    print("=== 2. ふつうのモード（返事が要らない通知には返さない）===")
    me = 0
    wall = make_wall(seed)
    evs, hands, rest, _ = start_events(wall, me)
    bot = Bot(me, review_mode=False)
    for ev in evs:
        bot.send(ev)
    pai = rest.pop(0)
    bot.send({"type": "tsumo", "actor": me, "pai": pai})
    rep = bot.recv()
    print(f"start_game・start_kyoku・tsumo の 3 つを送って、最初に返ってきた行: {rep['type']} {rep.get('pai', '')}")
    assert rep["type"] == "dahai", "最初の返事が打牌ではない（＝前の通知にも返事をしている）"
    print("→ start_game と start_kyoku には返事をしていない（記事と mortal.py の通り）")
    bot.kill()


if __name__ == "__main__":
    check_review_mode()
    check_normal_mode()
    print()
    print("M0 の確認は全部通りました。")
