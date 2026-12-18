"""席に座るもの（Miai のボット、テスト用のでたらめ打ち）。

卓（game.py）からの呼ばれ方:
    start(seat)          対局の始め
    post(event, legal)   通知を 1 つ渡す。legal はその通知のあと自分ができる手（無ければ None）
    collect()            直前の post への返事を返す（Mjai の形。何もしないなら {"type":"none"}）
    close()              対局の終わり
post を 4 席ぶん先に呼んでから collect するので、ボットは同時に考えられる。
"""
from __future__ import annotations

import random

from . import play_modes
from .miai import MiaiProcess
from .table import NONE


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


class MiaiAgent(Agent):
    """対戦相手としての Miai（mjcoach/miai.py）。"""

    def __init__(self, name: str = "Miai", threads: int = 4, play_mode: str = play_modes.DEFAULT) -> None:
        self.name = name
        self.threads = threads   # 使わない（昔の Mortal の子プロセスの名残。呼ぶ側を変えないため受け取る）
        self.play_mode = play_mode   # 打ち方のモード（play_modes.py）
        self.bot: MiaiProcess | None = None

    def start(self, seat: int) -> None:
        self.seat = seat
        self.bot = MiaiProcess(seat, tag="opp", play_mode=self.play_mode)

    def post(self, event: dict, legal: dict | None) -> None:
        self.bot.send(event)

    def collect(self) -> dict:
        return self.bot.recv()

    def close(self) -> None:
        if self.bot:
            self.bot.kill()
            self.bot = None


class RandomAgent(Agent):
    """できる手からでたらめに選ぶ（卓エンジンのテスト用。Miai を使わないので速い）。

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
