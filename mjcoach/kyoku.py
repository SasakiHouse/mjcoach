"""1 局を進める係（牌山を持ち、各席の返事から次の通知を決める）。

Mortal の卓エンジン libriichi/src/arena/board.rs の step / poll を写したもの。
違いは 1 点だけ: 四家立直は 4 人目のリーチが成立した時点で流局にする
（board.rs は次の人に 1 枚ツモらせてから流局にするが、結果は同じ）。
"""
from __future__ import annotations

import random

from .table import NONE, TableState, dumps

INGAME = "ingame"
END = "end"

_PRIORITY = {"hora": 0, "daiminkan": 1, "pon": 1, "none": 3}


class Wall:
    """牌山。並べ方は board.rs の Board と同じ（配牌 13×4、嶺上 4、ドラ表示 5、裏ドラ表示 5、山 70）。"""

    def __init__(self, seq: list[str]) -> None:
        assert len(seq) == 136
        self.haipai = [seq[i * 13:(i + 1) * 13] for i in range(4)]
        idx = 52
        self.rinshan = seq[idx:idx + 4]; idx += 4            # 後ろから取る
        self.dora_indicators = seq[idx:idx + 5]; idx += 5    # 後ろから取る
        self.ura_indicators = seq[idx:idx + 5]; idx += 5     # 前から使う
        self.yama = seq[idx:idx + 70]                        # 後ろから取る

    @staticmethod
    def unshuffled() -> list[str]:
        seq: list[str] = []
        for suit in "mps":
            for n in range(1, 10):
                t = f"{n}{suit}"
                seq += [t + "r" if n == 5 else t, t, t, t]
        for z in ("E", "S", "W", "N", "P", "F", "C"):
            seq += [z] * 4
        return seq

    @classmethod
    def shuffled(cls, rng: random.Random) -> "Wall":
        seq = cls.unshuffled()
        rng.shuffle(seq)
        return cls(seq)


class Kyoku(TableState):
    def __init__(self, kyoku: int, honba: int, kyotaku: int, scores: list[int], wall: Wall) -> None:
        super().__init__()
        self.kyoku = kyoku      # 0 始まりの通し番号（0 = 東 1 局、7 = 南 4 局、8 = 西 1 局）
        self.oya = kyoku % 4
        self.honba = honba
        self.kyotaku = kyotaku
        self.scores = list(scores)
        self.wall = wall
        self.started = False
        self.ended = False
        self.new_events: list[dict] = []   # 直前の poll で出た通知
        self.log: list[dict] = []          # この局の通知ぜんぶ（hora・ryukyoku・end_kyoku を含む）
        self.need_new_dora_at_discard = False
        self.need_new_dora_at_tsumo = False
        self.riichi_to_be_accepted: int | None = None

    # ------------------------------------------------------------ 通知を出す
    def _emit(self, ev: dict) -> None:
        self.apply(ev)
        self.log.append(ev)
        self.new_events.append(ev)

    def _emit_raw(self, ev: dict) -> None:
        """hora・ryukyoku・end_kyoku（状態は進めない）。"""
        self.log.append(ev)
        self.new_events.append(ev)
        self.cans = [None] * 4

    def _haipai(self) -> None:
        self._emit({
            "type": "start_kyoku",
            "bakaze": "ESW"[self.kyoku // 4],
            "dora_marker": self.wall.dora_indicators.pop(),
            "kyoku": self.oya + 1,
            "honba": self.honba,
            "kyotaku": self.kyotaku,
            "oya": self.oya,
            "scores": list(self.scores),
            "tehais": [list(h) for h in self.wall.haipai],
        })
        self._emit({"type": "tsumo", "actor": self.oya, "pai": self.wall.yama.pop()})

    def _add_new_dora(self) -> None:
        if not self.wall.dora_indicators:
            raise RuntimeError("5 回目の槓はできない")
        self._emit({"type": "dora", "dora_marker": self.wall.dora_indicators.pop()})

    def _check_riichi_accepted(self) -> None:
        if self.riichi_to_be_accepted is not None:
            actor = self.riichi_to_be_accepted
            self.riichi_to_be_accepted = None
            self._emit({"type": "reach_accepted", "actor": actor})

    def _abort(self, reason: str) -> str:
        self._emit_raw(self.compute_abortive_ryukyoku(reason))
        return END

    # ------------------------------------------------------------ 進める
    def can_act(self, seat: int) -> bool:
        c = self.cans[seat]
        return bool(c is not None and c.can_act)

    def poll(self, reactions: list[dict] | None = None) -> bool:
        """誰かが何かできる所か、局の終わりまで進める。終わったら True。"""
        if self.ended:
            raise RuntimeError("この局はもう終わっている")
        self.new_events = []
        if reactions is None:
            reactions = [NONE] * 4
        while True:
            status = self._step(reactions)
            if status == INGAME:
                if any(self.can_act(i) for i in range(4)):
                    return False
            else:
                self._emit_raw({"type": "end_kyoku"})
                self.finish()
                self.ended = True
                return True
            reactions = [NONE] * 4

    def _step(self, reactions: list[dict]) -> str:
        if not self.started:
            self.started = True
            self._haipai()
            return INGAME

        if self.pending_abort == "四家立直":
            return self._abort("四家立直")

        for seat, r in enumerate(reactions):
            if r["type"] != "none" and not self.can_act(seat):
                raise RuntimeError(f"{seat} 番は今は何もできないのに返事をした: {r}")
            try:
                self.states[seat].validate_reaction(dumps(r))
            except Exception as ex:  # libriichi の検査に通らない手
                raise RuntimeError(f"{seat} 番の手がルール上できない: {r}（{ex}）") from ex

        ev = min(reactions, key=lambda r: _PRIORITY.get(r["type"], 2))
        t = ev["type"]

        if self.check_four_kan and t != "hora":
            return self._abort("四槓散了")

        if t == "none":
            if self.tiles_left == 0:
                self._emit_raw(self.compute_exhaustive_ryukyoku())
                return END
            self._check_riichi_accepted()
            if self.pending_abort == "四家立直":
                return self._abort("四家立直")
            tile = self.wall.rinshan.pop() if self.deal_from_rinshan else self.wall.yama.pop()
            # 加槓・大明槓のあとに続けて槓した時の、後からめくる槓ドラ
            if self.need_new_dora_at_tsumo:
                self.need_new_dora_at_tsumo = False
                self._add_new_dora()
            self._emit({"type": "tsumo", "actor": self.tsumo_actor, "pai": tile})

        elif t == "dahai":
            if self.need_new_dora_at_discard:
                self.need_new_dora_at_discard = False
                self._add_new_dora()
            a, pai = ev["actor"], ev["pai"]
            tsumogiri = bool(ev.get("tsumogiri"))
            if self.last_tsumo[a] == pai and self.hands[a].count(pai) == 1:
                tsumogiri = True   # その牌は今ツモった 1 枚しか無い
            self._emit({"type": "dahai", "actor": a, "pai": pai, "tsumogiri": tsumogiri})
            if self.pending_abort == "四風連打":
                return self._abort("四風連打")

        elif t in ("chi", "pon"):
            self._check_riichi_accepted()
            self._emit({"type": t, "actor": ev["actor"], "target": ev["target"], "pai": ev["pai"],
                        "consumed": list(ev["consumed"])})

        elif t == "ankan":
            if self.need_new_dora_at_discard:
                self.need_new_dora_at_discard = False
                self._add_new_dora()
            self._emit({"type": "ankan", "actor": ev["actor"], "consumed": list(ev["consumed"])})
            self._add_new_dora()   # 暗槓の槓ドラはすぐめくる

        elif t in ("daiminkan", "kakan"):
            if self.need_new_dora_at_discard:
                self.need_new_dora_at_tsumo = True
            self._check_riichi_accepted()   # 大明槓でリーチ宣言牌を鳴かれた時
            if t == "daiminkan":
                self._emit({"type": t, "actor": ev["actor"], "target": ev["target"], "pai": ev["pai"],
                            "consumed": list(ev["consumed"])})
            else:
                self._emit({"type": t, "actor": ev["actor"], "pai": ev["pai"], "consumed": list(ev["consumed"])})
            self.need_new_dora_at_discard = True   # 明槓の槓ドラは打牌の時にめくる

        elif t == "reach":
            self._emit({"type": "reach", "actor": ev["actor"]})
            self.riichi_to_be_accepted = ev["actor"]

        elif t == "hora":
            target = ev["target"]
            actors = [r["actor"] for r in reactions if r["type"] == "hora"]
            for hora_ev, _ in self.compute_hora(actors, target, self.wall.ura_indicators):
                self._emit_raw(hora_ev)
            return END

        elif t == "ryukyoku":
            return self._abort("九種九牌")

        else:
            raise RuntimeError(f"想定外の返事: {ev}")

        return INGAME
