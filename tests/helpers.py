"""テスト用: 牌山を仕込んで、決めた通りに局を進める。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mjcoach.kyoku import Kyoku, Wall  # noqa: E402
from mjcoach.legal import legal_actions  # noqa: E402
from mjcoach.table import NONE  # noqa: E402


def parse(s) -> list[str]:
    """'123m 0p EE' → ['1m','2m','3m','5pr','E','E']（0 は赤 5）。リストならそのまま返す。"""
    if isinstance(s, list):
        return list(s)
    out: list[str] = []
    for part in s.split():
        if part[-1] in "mps":
            suit = part[-1]
            for ch in part[:-1]:
                out.append(f"5{suit}r" if ch == "0" else f"{ch}{suit}")
        else:
            out += list(part)
    return out


def rigged_wall(hands: list, draws="", rinshan="", dora="", ura="") -> Wall:
    """配牌 4 人分・ツモ順・嶺上牌・ドラ表示・裏ドラ表示を決めた牌山を作る。残りは余った牌で埋める。

    draws は取る順（親の第 1 ツモが先頭）。dora・ura・rinshan も使う順に書く。
    """
    pool = Wall.unshuffled()

    def take(tiles: list[str]) -> list[str]:
        for t in tiles:
            pool.remove(t)
        return tiles

    haipai = [take(parse(h)) for h in hands]
    assert all(len(h) == 13 for h in haipai), [len(h) for h in haipai]
    d = take(parse(draws))
    r = take(parse(rinshan))
    do = take(parse(dora))
    u = take(parse(ura))

    def fill(lst: list[str], n: int) -> list[str]:
        while len(lst) < n:
            lst.append(pool.pop(0))
        return lst

    r = fill(r, 4)
    do = fill(do, 5)
    u = fill(u, 5)
    d = fill(d, 70)
    seq = [t for h in haipai for t in h]
    seq += list(reversed(r))       # 嶺上は後ろから取る
    seq += list(reversed(do))      # ドラ表示も後ろから
    seq += u                       # 裏ドラ表示は前から
    seq += list(reversed(d))       # 山も後ろから
    return Wall(seq)


def remaining_after(hands: list) -> list[str]:
    """配牌を抜いた残りの牌。"""
    pool = Wall.unshuffled()
    for h in hands:
        for t in parse(h):
            pool.remove(t)
    return pool


class Script:
    """局を 1 手ずつ進める。"""

    def __init__(self, wall: Wall, kyoku: int = 0, honba: int = 0, kyotaku: int = 0, scores=None) -> None:
        self.k = Kyoku(kyoku, honba, kyotaku, scores or [25000] * 4, wall)
        self.ended = self.k.poll()

    def legal(self, seat: int) -> dict | None:
        return legal_actions(self.k, seat)

    def act(self, **by_seat) -> None:
        """席ごとの返事を渡して進める。例: act(s0={'type':'dahai',...})。指定しない席は none。"""
        reactions = [NONE] * 4
        for key, r in by_seat.items():
            reactions[int(key[1:])] = r
        self.ended = self.k.poll(reactions)

    def discard(self, seat: int, pai: str | None = None) -> None:
        """打牌（pai を省くとツモ切り）。誰かが鳴ける・ロンできる所で止まっていたら、先に全員見送る。"""
        while not self.ended and self.turn() is None:
            self.act()
        assert self.turn() == seat, f"{seat} 番の番ではない（今は {self.turn()} 番）"
        tsumo = self.k.last_tsumo[seat]
        p = pai or tsumo
        self.act(**{f"s{seat}": {"type": "dahai", "actor": seat, "pai": p, "tsumogiri": pai is None}})

    def turn(self) -> int | None:
        """今、打牌の番の席。"""
        return next((s for s in range(4) if self.k.cans[s] and self.k.cans[s].can_discard), None)

    def tsumogiri(self, n: int = 1) -> None:
        """手番の人がツモ切りし、誰も鳴かない、を n 回。"""
        for _ in range(n):
            if self.ended:
                return
            actor = self.turn()
            if actor is None:
                self.act()          # 鳴ける人がいたが見送り
                actor = self.turn()
                if actor is None:
                    return
            self.discard(actor)
            # 誰かが鳴ける・ロンできる状態なら見送る
            while not self.ended and self.turn() is None:
                self.act()

    def play_out(self) -> None:
        guard = 0
        while not self.ended:
            guard += 1
            assert guard < 300
            self.tsumogiri()

    def result(self, i: int = 0) -> dict:
        return self.k.results[i]

    def types(self) -> list[str]:
        return [e["type"] for e in self.k.log]
