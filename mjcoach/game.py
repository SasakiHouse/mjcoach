"""半荘 1 回を進める。

局の進み方（連荘・本場・西入・終了条件）は Mortal の libriichi/src/arena/game.rs と同じ:
  - 0 点未満の人が出たら終了（飛び）
  - 途中流局は本場 +1 で同じ局
  - 親の和了か、荒牌流局で親がテンパイなら連荘。ただしオーラス以降で親が 30000 点以上のトップなら終了
  - 南 4 局が終わって誰も 30000 点に届かなければ西入。西 4 局まで
  - 西入後は、誰かが 30000 点以上になった局で終了（親の連荘中は続ける）
  - 終了時に残った供託はトップへ

進め方は 2 通り（中身は同じ）:
  - Game.run()   … 席に座るもの（agents.py）に post／collect して最後まで回す（PC 版。止まって待つ）
  - Game.steps() … ジェネレーター。通知を 1 つ配るたびに (通知, 4 席の合法手) を外に渡して止まり、
                   外から 4 席の返事を send してもらって続ける。終わると記録（run() と同じ dict）を返す。
                   待てない所（ブラウザの中の asyncio、websession.py）から使う。
"""
from __future__ import annotations

import json
import random
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Generator

from . import GAMES_DIR
from .kyoku import Kyoku, Wall
from .legal import is_legal, legal_actions
from .table import IN_GAME, NONE, TableState, mask_event

if TYPE_CHECKING:   # agents.py は子プロセスを使うので、ブラウザ用（websession.py）では読み込まない
    from .agents import Agent

# steps() が外に渡すもの: (通知, 4 席それぞれの合法手（できる事が無い席は None）)
Step = tuple[dict, list]

HANCHAN = 8   # 東 1〜南 4


def top_seat(scores: list[int]) -> int:
    """トップの席。同点なら起家に近い方。"""
    return max(range(4), key=lambda i: (scores[i], -i))


def ranks(scores: list[int]) -> list[int]:
    """各席の順位（1〜4）。同点は起家に近い方が上。"""
    order = sorted(range(4), key=lambda i: (-scores[i], i))
    out = [0] * 4
    for r, i in enumerate(order):
        out[i] = r + 1
    return out


def kyoku_name(kyoku: int, honba: int = 0) -> str:
    s = "東南西"[kyoku // 4] + f"{kyoku % 4 + 1}局"
    return s + (f" {honba}本場" if honba else "")


def next_step(kyoku: int, honba: int, k: Kyoku, length: int = HANCHAN) -> tuple[bool, int, int, bool]:
    """終わった局 k から、次の (終了か, kyoku, honba, 連荘中か) を決める（game.rs と同じ）。"""
    scores = k.scores
    if any(s < 0 for s in scores):
        return True, kyoku, honba, False
    if k.has_abortive_ryukyoku:
        return False, kyoku, honba + 1, False
    if not k.can_renchan:
        return False, kyoku + 1, (0 if k.has_hora else honba + 1), False
    oya = kyoku % 4
    if kyoku >= length - 1 and scores[oya] >= 30000 and top_seat(scores) == oya:
        return True, kyoku, honba, False
    return False, kyoku, honba + 1, True


def should_end_before(kyoku: int, scores: list[int], in_renchan: bool, length: int = HANCHAN) -> bool:
    """次の局を始める前の終了判定（game.rs と同じ）。"""
    if kyoku >= length + 4:
        return True
    return kyoku >= length and not in_renchan and any(s >= 30000 for s in scores)


class Game:
    def __init__(
        self,
        agents: list[Agent],
        seed: int | None = None,
        length: int = HANCHAN,
        init_scores: list[int] | None = None,
        strict: bool = False,
        on_event: Callable[[dict, TableState | None, Kyoku | None], None] | None = None,
        human_seat: int | None = None,
        track_view: bool = False,
    ) -> None:
        """agents: 4 席。run() は start／post／collect／close を使う。steps() だけで回す時は name があればよい。
        track_view: on_event が無くても、画面用の卓の状態（self.view）を通知ごとに進めておく。"""
        self.view: TableState | None = None
        assert len(agents) == 4
        self.agents = agents
        self.seed = seed if seed is not None else random.SystemRandom().randrange(1 << 48)
        self.length = length
        self.scores = list(init_scores or [25000] * 4)
        self.strict = strict          # ボットの返事の合法手（mask_bits。libriichi の PlayerState）と卓の合法手を毎回突き合わせる
        self.on_event = on_event
        self.human_seat = human_seat
        self.events: list[dict] = []   # 牌譜（Mjai 形式、全員の手が見える）
        self.kyokus: list[dict] = []
        self.decisions: list[dict] = []
        self.stats = {"decisions": 0, "mask_checks": 0, "events": 0}
        self.stop_requested = False
        self.kyoku_obj: Kyoku | None = None
        self.track_view = track_view
        self.step_kyoku: Kyoku | None = None   # 今配っている通知の局（on_event の 3 つ目と同じ。局の外では None）
        self.started: datetime | None = None
        self._t0 = 0.0

    # ------------------------------------------------------------------
    def _broadcast(self, ev: dict, k: Kyoku | None, ask: bool) -> Generator[Step, list, list[dict]]:
        """通知を 1 つ記録して外に渡し（yield）、4 席の返事を受け取る。ask が真なら、できる席の返事を使う。"""
        self.events.append(ev)
        self.stats["events"] += 1
        if self.on_event or self.track_view:
            # 画面用に、通知を 1 つずつ当てはめた状態を別に持つ（k は先まで進んでいるため）
            if ev["type"] == "start_kyoku":
                self.view = TableState()
            if ev["type"] in IN_GAME:
                self.view.apply(ev)
        self.step_kyoku = k
        if self.on_event:
            self.on_event(ev, self.view, k)
        legals = [None] * 4
        if ask and k is not None:
            legals = [legal_actions(k, s) for s in range(4)]
        replies = yield ev, legals

        reactions = [NONE] * 4
        for s, rep in enumerate(replies):
            meta = rep.get("meta") if isinstance(rep, dict) else None
            if self.strict and meta is not None and "mask_bits" in meta:
                want = legals[s]["mask_bits"] if legals[s] else 0
                self.stats["mask_checks"] += 1
                if meta["mask_bits"] != want:
                    raise RuntimeError(
                        f"合法手がずれた（{s} 番、通知 {ev}）: ボット {meta['mask_bits']:#x} / 卓 {want:#x}"
                    )
            if legals[s] is None:
                continue
            r = {key: v for key, v in rep.items() if key != "meta"}
            if not is_legal(legals[s], r):
                raise RuntimeError(f"{s} 番（{self.agents[s].name}）の手ができない手: {r}\nできる手: {legals[s]}")
            reactions[s] = r
            self.stats["decisions"] += 1
            self.decisions.append({"i": len(self.events) - 1, "seat": s, "reaction": r, "meta": meta})
        return reactions

    def mark_start(self) -> None:
        """対局を始めた時刻（牌譜の started_at と名前、seconds の起点）。席を起こす前に呼ぶ。"""
        self.started = datetime.now()
        self._t0 = time.perf_counter()

    def run(self) -> dict:
        """席に座るもの（agents）に配って、半荘を最後まで回す（止まって待つ形。PC 版）。"""
        self.mark_start()
        for s, a in enumerate(self.agents):
            a.start(s)
        try:
            gen = self.steps()
            try:
                ev, legals = next(gen)
                while True:
                    for s, a in enumerate(self.agents):
                        a.post(mask_event(ev, s), legals[s])
                    replies = [a.collect() for a in self.agents]
                    ev, legals = gen.send(replies)
            except StopIteration as stop:
                record = stop.value
            finally:
                gen.close()
        finally:
            for a in self.agents:
                try:
                    a.close()
                except Exception:
                    pass
        return record

    def steps(self) -> Generator[Step, list, dict]:
        """半荘を進めるジェネレーター。

        通知を 1 つ配るたびに (通知, 合法手 4 席ぶん) を yield する。通知は全員の手が見える形なので、
        席ごとに table.mask_event(通知, 席) をかけてから渡す。外からは 4 席の返事（Mjai の形の dict。
        meta 付きでもよい。できる事が無い席・何もしない席は {"type":"none"}）を send する。
        終わると記録（run() と同じ dict）を返す（StopIteration の value）。
        """
        if self.started is None:
            self.mark_start()
        started, t0 = self.started, self._t0
        names = [a.name for a in self.agents]
        yield from self._broadcast({"type": "start_game", "names": names}, None, False)
        kyoku, honba, kyotaku, in_renchan = 0, 0, 0, False
        while not should_end_before(kyoku, self.scores, in_renchan, self.length):
            if self.stop_requested:
                break
            rng = random.Random(f"{self.seed}:{kyoku}:{honba}")
            k = Kyoku(kyoku, honba, kyotaku, self.scores, Wall.shuffled(rng))
            self.kyoku_obj = k
            start_index = len(self.events)
            scores_before = list(self.scores)
            reactions = None
            while True:
                ended = k.poll(reactions)
                reactions = [NONE] * 4
                for n, ev in enumerate(k.new_events):
                    last = n == len(k.new_events) - 1
                    got = yield from self._broadcast(ev, k, ask=last and not ended)
                    if last:
                        reactions = got
                if ended:
                    break
            self.scores = list(k.scores)
            kyotaku = k.kyotaku
            self.kyokus.append({
                "index": start_index, "kyoku": kyoku, "honba": honba, "name": kyoku_name(kyoku, honba),
                "scores_before": scores_before, "scores_after": list(self.scores),
                "kyotaku_after": kyotaku, "results": k.results,
            })
            done, kyoku, honba, in_renchan = next_step(kyoku, honba, k, self.length)
            if done:
                break
        if kyotaku > 0:
            self.scores[top_seat(self.scores)] += kyotaku * 1000
        yield from self._broadcast({"type": "end_game"}, None, False)
        return {
            "version": 1,
            "started_at": started.isoformat(timespec="seconds"),
            "seconds": round(time.perf_counter() - t0, 1),
            "seed": self.seed,
            "names": names,
            "human_seat": self.human_seat,
            "rule": "天鳳ルール（Mortal の卓エンジンと同じ）・四麻・東南戦・喰いタンあり・赤あり",
            "final_scores": list(self.scores),
            "ranks": ranks(self.scores),
            "kyokus": self.kyokus,
            "events": self.events,
            "decisions": self.decisions,
            "stats": self.stats,
        }


def record_stem(record: dict) -> str:
    """牌譜の名前（ファイル名の拡張子より前。画面の牌譜の id）。例: 20261213-101500_123456789。"""
    return record["started_at"].replace(":", "").replace("-", "").replace("T", "-") + f"_{record['seed']}"


def save_record(record: dict, out_dir: Path | None = None, stem: str | None = None) -> Path:
    """牌譜を保存する。<名前>.json（全部入り）と <名前>.mjson（Mjai 形式、1 行 1 通知）。"""
    out_dir = out_dir or GAMES_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    if stem is None:
        stem = record_stem(record)
    path = out_dir / f"{stem}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    with open(out_dir / f"{stem}.mjson", "w", encoding="utf-8", newline="\n") as f:
        for ev in record["events"]:
            f.write(json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n")
    return path
