"""1 局の卓の状態。Mjai の通知を順に当てはめて進める。

対局（kyoku.py）と、牌譜の再生（テスト・振り返り）の両方で同じものを使う。
中身は Mortal の卓エンジン libriichi/src/arena/board.rs の BoardState を写したもの。
「何ができるか」は libriichi の PlayerState に聞く（自作しない）。
"""
from __future__ import annotations

import json

from libriichi.state import PlayerState

from .scoring import HoraDetail, MeldInfo, calc_hora
from .tiles import WINDS, deaka, idx34, is_jihai, is_yaochu

NONE = {"type": "none"}
# 局の途中の通知（TableState.apply に渡せるもの）
IN_GAME = frozenset({
    "start_kyoku", "tsumo", "dahai", "chi", "pon", "daiminkan", "ankan", "kakan", "dora", "reach", "reach_accepted",
})


def dumps(ev: dict) -> str:
    return json.dumps(ev, ensure_ascii=False, separators=(",", ":"))


class TableState:
    def __init__(self) -> None:
        self.states = [PlayerState(i) for i in range(4)]
        self.cans = [None, None, None, None]   # 最後の通知のあと、各席が何をできるか
        self.events: list[dict] = []           # この局の通知（全員の手が見える形）

        self.bakaze = "E"
        self.kyoku_num = 1      # 1〜4
        self.honba = 0
        self.kyotaku = 0
        self.oya = 0
        self.scores = [25000] * 4

        self.hands: list[list[str]] = [[], [], [], []]
        self.melds: list[list[MeldInfo]] = [[], [], [], []]
        self.kawa: list[list[dict]] = [[], [], [], []]
        self.dora_markers: list[str] = []
        self.last_tsumo: list[str | None] = [None] * 4
        self.last_pai: str | None = None     # 最後の打牌か加槓の牌（ロンの和了牌）
        self.last_actor: int | None = None
        self.last_type: str | None = None

        self.riichi_declared = [False] * 4
        self.riichi_accepted = [False] * 4
        self.double_riichi = [False] * 4
        self.ippatsu = [False] * 4
        self.at_rinshan = [False] * 4
        self._kakan_ippatsu_pending = False

        # ここから下は board.rs の BoardState と同じ名前
        self.tiles_left = 70
        self.tsumo_actor = 0
        self.deal_from_rinshan = False
        self.can_nagashi_mangan = [True] * 4
        self.can_four_wind = True
        self.four_wind_tile: str | None = None
        self.accepted_riichis = 0
        self.kans = 0
        self.kan_count = [0] * 4
        self.check_four_kan = False
        self.paos: list[int | None] = [None] * 4

        self.pending_abort: str | None = None   # 途中流局になる理由（四風連打・四家立直）
        self.kyoku_deltas = [0] * 4
        self.can_renchan = False
        self.has_hora = False
        self.has_abortive_ryukyoku = False
        self.results: list[dict] = []           # 和了・流局の中身（画面と記録用）

    # ------------------------------------------------------------------ 基本
    def jikaze(self, seat: int) -> str:
        return WINDS[(seat - self.oya) % 4]

    def _remove(self, seat: int, tiles: list[str]) -> None:
        hand = self.hands[seat]
        for t in tiles:
            if t in hand:
                hand.remove(t)
            elif "?" in hand:
                hand.remove("?")   # 他人の手が伏せてある牌譜（1 人の視点の記録）
            else:
                raise ValueError(f"{seat} 番の手に {t} が無い: {hand}")

    def apply(self, ev: dict) -> None:
        """通知を 1 つ当てはめる。start_kyoku〜reach_accepted が対象。"""
        t = ev["type"]
        if self._kakan_ippatsu_pending:
            # 加槓のあと槍槓が無かった → 一発が消える
            self.ippatsu = [False] * 4
            self._kakan_ippatsu_pending = False

        post = None
        if t == "start_kyoku":
            self.bakaze = ev["bakaze"]
            self.kyoku_num = ev["kyoku"]
            self.honba = ev["honba"]
            self.kyotaku = ev["kyotaku"]
            self.oya = ev["oya"]
            self.scores = list(ev["scores"])
            self.hands = [list(h) for h in ev["tehais"]]
            self.dora_markers = [ev["dora_marker"]]
            self.tsumo_actor = self.oya

        elif t == "tsumo":
            a = ev["actor"]
            self.tiles_left -= 1
            self.hands[a].append(ev["pai"])
            self.last_tsumo[a] = ev["pai"]
            self.at_rinshan[a] = self.deal_from_rinshan
            self.deal_from_rinshan = False

        elif t == "dahai":
            a, pai = ev["actor"], ev["pai"]
            self._remove(a, [pai])
            is_riichi = self.riichi_declared[a] and not self.riichi_accepted[a]
            self.kawa[a].append({"pai": pai, "tsumogiri": ev["tsumogiri"], "riichi": is_riichi, "called": False})
            self.last_pai = pai
            self.last_tsumo[a] = None
            self.ippatsu[a] = False
            self.at_rinshan[a] = False
            self.tsumo_actor = (a + 1) % 4
            if not is_yaochu(pai):
                self.can_nagashi_mangan[a] = False
            post = "dahai"

        elif t in ("chi", "pon", "daiminkan"):
            a, target, pai = ev["actor"], ev["target"], ev["pai"]
            self._remove(a, ev["consumed"])
            self.melds[a].append(MeldInfo(t, list(ev["consumed"]) + [pai], pai, target))
            self.kawa[target][-1]["called"] = True
            self.last_tsumo[a] = None
            self.ippatsu = [False] * 4
            self.can_nagashi_mangan[target] = False
            self.can_four_wind = False
            if t == "daiminkan":
                self.deal_from_rinshan = True
                self.kans += 1
                self.kan_count[a] += 1
                self.tsumo_actor = a
            post = "pao"

        elif t == "ankan":
            a = ev["actor"]
            self._remove(a, ev["consumed"])
            self.melds[a].append(MeldInfo("ankan", list(ev["consumed"])))
            self.last_tsumo[a] = None
            self.ippatsu = [False] * 4
            self.can_four_wind = False
            self.deal_from_rinshan = True
            self.kans += 1
            self.kan_count[a] += 1
            self.tsumo_actor = a

        elif t == "kakan":
            a, pai = ev["actor"], ev["pai"]
            self._remove(a, [pai])
            for m in self.melds[a]:
                if m.type == "pon" and deaka(m.tiles[0]) == deaka(pai):
                    m.type = "kakan"
                    m.tiles.append(pai)
                    break
            else:
                raise ValueError(f"加槓の元のポンが無い: {ev}")
            self.last_pai = pai
            self.last_tsumo[a] = None
            self._kakan_ippatsu_pending = True
            self.deal_from_rinshan = True
            self.kans += 1
            self.kan_count[a] += 1
            self.tsumo_actor = a

        elif t == "dora":
            self.dora_markers.append(ev["dora_marker"])

        elif t == "reach":
            a = ev["actor"]
            self.riichi_declared[a] = True
            # 第 1 ツモで、それまでに鳴きが無ければダブル立直
            self.double_riichi[a] = bool(self.states[a].can_w_riichi)

        elif t == "reach_accepted":
            a = ev["actor"]
            self.riichi_accepted[a] = True
            self.ippatsu[a] = True
            self.scores[a] -= 1000
            self.kyotaku += 1
            self.accepted_riichis += 1
            if self.accepted_riichis == 4:
                self.pending_abort = "四家立直"

        else:
            raise ValueError(f"apply できない通知: {ev}")

        line = dumps(ev)
        self.cans = [s.update(line) for s in self.states]
        self.events.append(ev)
        self.last_type = t
        if "actor" in ev:
            self.last_actor = ev["actor"]

        if post == "dahai":
            if self.can_four_wind and self._check_four_wind(ev["pai"]):
                self.pending_abort = "四風連打"
            if self.kans == 4 and all(c < 4 for c in self.kan_count):
                self.check_four_kan = True
        elif post == "pao":
            self._update_paos(ev)

    def _check_four_wind(self, pai: str) -> bool:
        if pai not in WINDS:
            self.can_four_wind = False
        elif self.states[self.tsumo_actor].can_w_riichi:
            if self.four_wind_tile is not None:
                self.can_four_wind = self.four_wind_tile == pai
            else:
                self.four_wind_tile = pai
        elif self.four_wind_tile is not None:
            if self.four_wind_tile == pai:
                return True
            self.can_four_wind = False
        else:
            raise RuntimeError("四風連打の判定で想定外の状態")
        return False

    def _update_paos(self, ev: dict) -> None:
        pai = ev["pai"]
        if ev["type"] not in ("pon", "daiminkan") or not is_jihai(pai):
            return
        a = ev["actor"]
        jihais = 0
        for m in self.melds[a]:
            if m.type in ("pon", "daiminkan", "kakan"):
                i = idx34(m.tiles[0])
                if i >= 27:
                    jihais |= 1 << (i - 27)
        daisangen = (jihais & 0b1110000) == 0b1110000
        daisuushi = (jihais & 0b0001111) == 0b0001111
        if (daisangen and pai in ("P", "F", "C")) or (daisuushi and pai in WINDS):
            self.paos[a] = ev["target"]

    # ------------------------------------------------------------------ 和了
    def hora_detail(self, actor: int, target: int, ura_markers: list[str]) -> HoraDetail:
        is_ron = actor != target
        riichi = self.riichi_accepted[actor]
        if is_ron:
            win_tile = self.last_pai
        else:
            win_tile = self.last_tsumo[actor]
        if win_tile is None:
            raise RuntimeError("和了牌が分からない")
        rinshan = (not is_ron) and self.at_rinshan[actor]
        return calc_hora(
            concealed=list(self.hands[actor]),
            melds=self.melds[actor],
            win_tile=win_tile,
            is_ron=is_ron,
            is_oya=actor == self.oya,
            bakaze=self.bakaze,
            jikaze=self.jikaze(actor),
            dora_markers=self.dora_markers,
            ura_markers=ura_markers if riichi else [],
            riichi=riichi,
            double_riichi=riichi and self.double_riichi[actor],
            ippatsu=riichi and self.ippatsu[actor],
            rinshan=rinshan,
            chankan=is_ron and self.last_type == "kakan",
            haitei=(not is_ron) and self.tiles_left == 0 and not rinshan,
            houtei=is_ron and self.tiles_left == 0,
            tenhou=(not is_ron) and bool(self.states[actor].can_w_riichi),
        )

    def compute_hora(self, hora_actors: list[int], target: int, ura_full: list[str]) -> list[tuple[dict, HoraDetail]]:
        """和了の点の移動を計算する（board.rs の handle_hora と同じ）。

        hora_actors: 和了した席（ロンなら複数ありうる）。target: 放銃した席（ツモなら和了者自身）。
        ura_full: 裏ドラ表示牌 5 枚（めくれている表ドラの枚数だけ使う）。
        戻り値は (hora の通知, 中身) を、放銃者の下家から順に並べたもの。
        """
        self.has_hora = True
        ura = list(ura_full[: len(self.dora_markers)])
        honba_left = self.honba
        kyotaku_point = self.kyotaku * 1000
        self.kyotaku = 0
        out: list[tuple[dict, HoraDetail]] = []

        is_ron = hora_actors[0] != target
        if is_ron:
            order = [(target + k) % 4 for k in (1, 2, 3)]
            for actor in order:
                if actor not in hora_actors:
                    continue
                if actor == self.oya:
                    self.can_renchan = True
                d = self.hora_detail(actor, target, ura)
                deltas = [0] * 4
                pao = self.paos[actor]
                if pao is not None:
                    # 天鳳ルール: 包はツモ＝全額、ロン＝折半。積み棒は包の人が払う
                    deltas[pao] = -d.ron // 2 - honba_left * 300
                    deltas[target] -= d.ron // 2
                else:
                    deltas[target] = -d.ron - honba_left * 300
                deltas[actor] = d.ron + kyotaku_point + honba_left * 300
                kyotaku_point = 0
                honba_left = 0
                ev = {
                    "type": "hora", "actor": actor, "target": target, "deltas": deltas,
                    "ura_markers": ura if self.riichi_accepted[actor] else [],
                }
                out.append((ev, d))
        else:
            actor = hora_actors[0]
            if actor == self.oya:
                self.can_renchan = True
            d = self.hora_detail(actor, target, ura)
            deltas = [0] * 4
            pao = self.paos[actor]
            if pao is not None:
                deltas[pao] = -d.tsumo_total - honba_left * 300
            else:
                deltas = [-d.tsumo_ko - honba_left * 100] * 4
                if actor != self.oya:
                    deltas[self.oya] = -d.tsumo_oya - honba_left * 100
            deltas[actor] = d.tsumo_total + kyotaku_point + honba_left * 300
            ev = {
                "type": "hora", "actor": actor, "target": target, "deltas": deltas,
                "ura_markers": ura if self.riichi_accepted[actor] else [],
            }
            out.append((ev, d))

        for ev, d in out:
            for i in range(4):
                self.kyoku_deltas[i] += ev["deltas"][i]
            a = ev["actor"]
            self.results.append({
                "type": "hora", "actor": a, "target": ev["target"], "deltas": ev["deltas"],
                "hand": list(self.hands[a]), "melds": [m.to_json() for m in self.melds[a]],
                "win_tile": self.last_pai if a != ev["target"] else self.last_tsumo[a],
                "dora_markers": list(self.dora_markers), "ura_markers": ev["ura_markers"],
                "pao": self.paos[a], "detail": d.to_json(),
            })
        return out

    # ------------------------------------------------------------------ 流局
    def tenpai_flags(self) -> list[bool]:
        return [s.shanten == 0 for s in self.states]

    def compute_exhaustive_ryukyoku(self) -> dict:
        """荒牌流局（board.rs の exhaustive_ryukyoku と同じ）。流し満貫があればノーテン罰符は無い。"""
        deltas = [0] * 4
        tenpai = self.tenpai_flags()
        self.can_renchan = tenpai[self.oya]

        nagashi = [i for i in range(4) if self.can_nagashi_mangan[i]]
        for i in nagashi:
            if i == self.oya:
                dod = [-4000] * 4
                dod[i] = 12000
            else:
                dod = [-2000] * 4
                dod[i] = 8000
                dod[self.oya] = -4000
            deltas = [x + y for x, y in zip(deltas, dod)]

        if not nagashi:
            n = sum(tenpai)
            plus, minus = {1: (3000, -1000), 2: (1500, -1500), 3: (1000, -3000)}.get(n, (0, 0))
            if plus > 0:
                deltas = [plus if tenpai[i] else minus for i in range(4)]

        for i in range(4):
            self.kyoku_deltas[i] += deltas[i]
        self.results.append({
            "type": "ryukyoku", "reason": "流し満貫" if nagashi else "荒牌流局", "deltas": deltas,
            "tenpai": tenpai, "nagashi": nagashi,
            "hands": [list(self.hands[i]) if tenpai[i] else None for i in range(4)],
        })
        return {"type": "ryukyoku", "deltas": deltas}

    def compute_abortive_ryukyoku(self, reason: str) -> dict:
        self.has_abortive_ryukyoku = True
        self.results.append({"type": "ryukyoku", "reason": reason, "deltas": [0] * 4})
        return {"type": "ryukyoku", "deltas": [0] * 4}

    def finish(self) -> None:
        """局の終わり。点の移動を点数に足す。途中流局は親の連荘。"""
        self.scores = [s + d for s, d in zip(self.scores, self.kyoku_deltas)]
        if self.has_abortive_ryukyoku:
            self.can_renchan = True


def mask_event(ev: dict, seat: int) -> dict:
    """席 seat に見せる形にする（他人の配牌とツモ牌を隠す）。"""
    t = ev["type"]
    if t == "start_kyoku":
        out = dict(ev)
        out["tehais"] = [h if i == seat else ["?"] * 13 for i, h in enumerate(ev["tehais"])]
        return out
    if t == "tsumo" and ev["actor"] != seat:
        return {"type": "tsumo", "actor": ev["actor"], "pai": "?"}
    return ev
