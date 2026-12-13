"""席に座るもの（Mortal のボット、テスト用のでたらめ打ち）。

卓（game.py）からの呼ばれ方:
    start(seat)          対局の始め
    post(event, legal)   通知を 1 つ渡す。legal はその通知のあと自分ができる手（無ければ None）
    collect()            直前の post への返事を返す（Mjai の形。何もしないなら {"type":"none"}）
    close()              対局の終わり
post を 4 席ぶん先に呼んでから collect するので、ボットは同時に考えられる。
"""
from __future__ import annotations

import json
import os
import queue
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import MORTAL_CFG, MORTAL_PY_DIR, PROJ
from .table import NONE, dumps


class Agent:
    name = "?"

    def start(self, seat: int) -> None:
        self.seat = seat

    def post(self, event: dict, legal: dict | None) -> None:
        raise NotImplementedError

    def collect(self) -> dict:
        raise NotImplementedError

    def close(self) -> None:
        pass


_logs_cleaned = False


def _remove_old_logs(log_dir: Path, keep_seconds: float = 3600.0) -> None:
    """1 時間より古いボットのログを消す（プロセスごとに 1 回だけ）。

    止めた直後は消せない: venv の python.exe は中継役で、本体のプロセスは少し遅れて終わり、
    それまでログのファイルをつかんでいる（止めて 4 秒後には残っていないことを確認済み）。
    """
    global _logs_cleaned
    if _logs_cleaned:
        return
    _logs_cleaned = True
    now = time.time()
    for p in log_dir.glob("*.log"):
        try:
            if now - p.stat().st_mtime > keep_seconds:
                p.unlink()
        except OSError:
            pass


class MortalProcess:
    """Mortal のボット 1 体（子プロセス）。標準入出力で Mjai の JSON を 1 行ずつやり取りする。

    必ずレビュー用モード（MORTAL_REVIEW_MODE=1）で起動する。どの通知にも 1 行返り、評価値（meta）が付く。
    終わる時は入力を閉じずにプロセスを止める（閉じると Mortal が別のモデルを読みに行って失敗する）。
    venv の python.exe は中継役で、止めると本体のプロセスも一緒に終わる（少し遅れる）。
    """

    def __init__(self, seat: int, threads: int = 4, tag: str = "bot", timeout: float = 120.0) -> None:
        self.seat = seat
        self.timeout = timeout
        env = dict(os.environ)
        env["MORTAL_CFG"] = str(MORTAL_CFG)
        env["MORTAL_REVIEW_MODE"] = "1"
        env["OMP_NUM_THREADS"] = str(threads)
        env["MKL_NUM_THREADS"] = str(threads)
        env["RAYON_NUM_THREADS"] = str(threads)
        log_dir = PROJ / "logs" / "bots"
        log_dir.mkdir(parents=True, exist_ok=True)
        _remove_old_logs(log_dir)
        self._err_path = log_dir / f"{tag}_{os.getpid()}_{seat}.log"
        self._err = open(self._err_path, "w", encoding="utf-8")
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        # exe から起こされたサーバーは pythonw（窓なし）で動いている。ボットは標準入出力を使うので python で起こす
        exe = sys.executable
        if exe.lower().endswith("pythonw.exe"):
            exe = exe[: -len("pythonw.exe")] + "python.exe"
        self.proc = subprocess.Popen(
            # -X utf8: 配布用の同梱 Python は環境変数 PYTHONUTF8 を読まないので、引数で渡す
            [exe, "-X", "utf8", "mortal.py", str(seat)],
            cwd=MORTAL_PY_DIR,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._err,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=flags,
        )
        self._q: queue.Queue[str | None] = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        try:
            for line in self.proc.stdout:
                self._q.put(line)
        finally:
            self._q.put(None)

    def send(self, event: dict) -> None:
        try:
            self.proc.stdin.write(dumps(event) + "\n")
            self.proc.stdin.flush()
        except OSError as ex:
            raise RuntimeError(f"Mortal（{self.seat} 番）に送れない: {ex}\n{self._err_tail()}") from ex

    def recv(self) -> dict:
        try:
            line = self._q.get(timeout=self.timeout)
        except queue.Empty:
            raise RuntimeError(f"Mortal（{self.seat} 番）が {self.timeout} 秒返事をしない\n{self._err_tail()}") from None
        if line is None:
            raise RuntimeError(f"Mortal（{self.seat} 番）が終了した\n{self._err_tail()}")
        return json.loads(line)

    def _err_tail(self) -> str:
        try:
            self._err.flush()
            return Path(self._err_path).read_text(encoding="utf-8", errors="replace")[-2000:]
        except OSError:
            return ""

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        try:
            self.proc.stdin.close()   # 念のため。本体のプロセスが残っていても、入力が閉じれば終わる
        except OSError:
            pass
        try:
            self._err.close()
        except OSError:
            pass


class MortalAgent(Agent):
    """対戦相手としての Mortal。"""

    def __init__(self, name: str = "Mortal", threads: int = 4) -> None:
        self.name = name
        self.threads = threads
        self.bot: MortalProcess | None = None

    def start(self, seat: int) -> None:
        self.seat = seat
        self.bot = MortalProcess(seat, threads=self.threads, tag="opp")

    def post(self, event: dict, legal: dict | None) -> None:
        self.bot.send(event)

    def collect(self) -> dict:
        return self.bot.recv()

    def close(self) -> None:
        if self.bot:
            self.bot.kill()
            self.bot = None


class RandomAgent(Agent):
    """できる手からでたらめに選ぶ（卓エンジンのテスト用。Mortal を使わないので速い）。

    和了できる時は必ず和了し、鳴き・槓・リーチは確率で選ぶ。
    """

    def __init__(self, seed: int = 0, name: str = "Random", call_rate: float = 0.5) -> None:
        self.name = name
        self.rng = random.Random(seed)
        self.call_rate = call_rate
        self._legal: dict | None = None

    def post(self, event: dict, legal: dict | None) -> None:
        self._legal = legal

    def collect(self) -> dict:
        lg = self._legal
        if lg is None:
            return NONE
        r = self.rng
        if lg["hora"]:
            return lg["hora"]
        if lg["ryukyoku"] and r.random() < 0.5:
            return lg["ryukyoku"]
        if lg["reach"] and r.random() < 0.8:
            return lg["reach"]
        calls = lg["kan"] + lg["pon"] + lg["chi"]
        if calls and r.random() < self.call_rate:
            return r.choice(calls)
        if lg["discards"]:
            pai = r.choice(lg["discards"])
            return {"type": "dahai", "actor": lg["seat"], "pai": pai, "tsumogiri": pai == lg["tsumo_pai"] and r.random() < 0.5}
        return NONE
