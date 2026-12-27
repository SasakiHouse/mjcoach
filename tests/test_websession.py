"""ブラウザ用のセッション（websession.WebSession）の動き。Miai の代わりに、ツモ切りだけする相手を使う。

PC 版（server.Session）と同じ文になるかは、Miai を使う scripts\\websession_check.py で確かめる。
ここでは、止める・やり直す・つなぎ直す・できない手・置き場所（store）・間の入れ方を確かめる。
設定と牌譜はメモリの中だけ（利用者の config\\settings.json・logs\\games には触らない）。
"""
from __future__ import annotations

import asyncio
import inspect
import json

import helpers  # noqa: F401  （mjcoach を読めるようにする）

from mjcoach.facts import shanten_of
from mjcoach.settings import DEFAULTS
from mjcoach.session_core import DELAYS, FORCED_DISCARD_DELAY
from mjcoach.tiles import counts34
from mjcoach.websession import MemoryStore, WebSession


class TsumogiriBot:
    """相手: 自分のツモをそのまま切る。コーチ・何もできない時は none。"""

    def __init__(self, seat: int, role: str) -> None:
        self.seat, self.role, self.closed = seat, role, False

    async def react(self, ev: dict) -> dict:
        await asyncio.sleep(0)
        if self.role == "opp" and ev["type"] == "tsumo" and ev["actor"] == self.seat and ev["pai"] != "?":
            return {"type": "dahai", "actor": self.seat, "pai": ev["pai"], "tsumogiri": True}
        return {"type": "none"}

    def close(self) -> None:
        self.closed = True


class Harness:
    def __init__(self, store=None, seed: int = 7) -> None:
        self.log: list[dict] = []
        self.q: asyncio.Queue = asyncio.Queue()
        self.bots: list[TsumogiriBot] = []
        self.ws = WebSession(send=self._send, make_bot=self._make_bot, store=store or MemoryStore(),
                             sleep=self._sleep, seed=seed)

    def _send(self, m: dict) -> None:
        m = json.loads(json.dumps(m, ensure_ascii=False))
        self.log.append(m)
        self.q.put_nowait(m)

    def _make_bot(self, seat: int, role: str, play_mode: str) -> TsumogiriBot:
        self.bots.append(TsumogiriBot(seat, role))
        self.bots[-1].play_mode = play_mode
        return self.bots[-1]

    async def _sleep(self, sec: float) -> None:
        self.log.append({"sleep": sec})
        await asyncio.sleep(0)

    async def next(self, t: str) -> dict:
        while True:
            m = await asyncio.wait_for(self.q.get(), 30)
            if m.get("t") == t:
                return m

    async def answer(self, m: dict) -> None:
        lg = m["legal"]
        if lg["hora"]:
            a = {"kind": "hora"}
        elif lg["discards"]:
            pai = lg["tsumo_pai"] if lg["tsumo_pai"] in lg["discards"] else lg["discards"][0]
            a = {"kind": "dahai", "pai": pai, "tsumogiri": pai == lg["tsumo_pai"]}
        else:
            a = {"kind": "pass"}
        await self.ws.handle({"cmd": "act", "id": m["id"], "action": a})


def run(coro):
    return asyncio.run(coro)


def test_full_game_saves_record_and_api():
    async def main():
        h = Harness()
        await h.ws.handle({"cmd": "settings", "patch": {"speed": 1.0, "seat": 2}})
        await h.ws.handle({"cmd": "new_game"})
        while True:
            m = await asyncio.wait_for(h.q.get(), 30)
            if m["t"] == "prompt":
                await h.answer(m)
            elif m["t"] == "kyoku_end":
                await h.ws.handle({"cmd": "continue"})
            elif m["t"] in ("game_end", "error"):
                break
        assert m["t"] == "game_end" and m["human"] == 2 and m["names"][2] == "あなた"
        games = await h.ws.api("/api/games")
        assert [g["id"] for g in games] == [m["id"]]
        one = await h.ws.api(f"/api/games/{m['id']}")
        assert one["id"] == m["id"] and len(one["kyokus"]) >= 1 and one["human_seat"] == 2
        steps = await h.ws.api(f"/api/games/{m['id']}/kyoku/0?reveal=1")
        assert steps["steps"] and steps["name"] == one["kyokus"][0]["name"]
        assert await h.ws.api("/api/games/nothing") == {"error": "not found"}
        assert await h.ws.api(f"/api/games/{m['id']}/kyoku/999") == {"error": "not found"}
        assert await h.ws.api("/api/games/..%5Cx") == {"error": "not found"}
        assert (await h.ws.api_response("/api/nothing"))[0] == 404
        st = await h.ws.api("/api/status")
        assert st == {"phase": "game_end", "screens": 1, "data": "test"}
        rec = h.ws.store.load_game(m["id"])
        assert rec["settings"]["threshold"] == DEFAULTS["threshold"] and "coach" in rec and rec["seed"] == 7
        assert all(b.closed for b in h.bots) and len(h.bots) == 4
        # 間: 相手の通知の前に DELAYS × speed、自分の通知と局の始めの前には入れない
        for i, m2 in enumerate(h.log):
            if m2.get("t") != "snapshot":
                continue
            ev = m2["ev"]
            prev = h.log[i - 1]
            actor = ev.get("actor")
            if ev["type"] == "start_kyoku" or (actor == 2 and ev["type"] != "dora"):
                assert "sleep" not in prev, (i, ev)
            elif actor is not None:
                assert prev == {"sleep": DELAYS.get(ev["type"], 0.2) * 1.0}, (i, ev, prev)
        return h

    run(main())


def test_stop_mid_game_leaves_nothing():
    async def main():
        h = Harness()
        await h.ws.handle({"cmd": "settings", "patch": {"seat": 0}})
        await h.ws.handle({"cmd": "new_game"})
        await h.answer(await h.next("prompt"))
        await h.next("prompt")
        await h.ws.handle({"cmd": "stop"})
        await asyncio.sleep(0.05)
        assert h.log[-1] == {"t": "stopped"}
        assert h.ws.task is None and h.ws.state == {"phase": "idle"}
        assert inspect.getgeneratorstate(h.ws._gen) == "GEN_CLOSED"
        assert all(b.closed for b in h.bots) and h.ws.bots == [None] * 4
        others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert not others
        assert h.ws.hello()["state"] == {"phase": "idle"}

    run(main())


def test_new_game_during_game_restarts():
    async def main():
        h = Harness()
        await h.ws.handle({"cmd": "settings", "patch": {"seat": 1}})
        await h.ws.handle({"cmd": "new_game"})
        first = await h.next("prompt")
        n = len(h.log)
        await h.ws.handle({"cmd": "new_game"})
        assert h.log[n]["t"] == "starting" and "stopped" not in [m.get("t") for m in h.log[n:]]
        assert all(b.closed for b in h.bots[:4])
        second = await h.next("prompt")
        assert second["id"] == first["id"] + 1 and second["legal"] == first["legal"]   # 同じ種なら同じ配牌
        await h.ws.close()
        assert all(b.closed for b in h.bots) and len(h.bots) == 8

    run(main())


def test_invalid_and_stale_answers():
    async def main():
        h = Harness()
        await h.ws.handle({"cmd": "settings", "patch": {"seat": 0}})
        await h.ws.handle({"cmd": "new_game"})
        p = await h.next("prompt")
        hello = h.ws.hello()
        assert hello["state"]["phase"] == "playing" and hello["state"]["prompt"] == p   # つなぎ直した時に送り直す
        await h.ws.handle({"cmd": "act", "id": p["id"] - 1, "action": {"kind": "pass"}})     # 古い id は捨てる
        await h.ws.handle({"cmd": "act", "id": p["id"], "action": {"kind": "dahai", "pai": "9z"}})
        assert (await h.next("notice"))["text"] == "その手はできません"
        p2 = await h.next("prompt")
        assert p2["id"] == p["id"] + 1 and p2["legal"] == p["legal"]
        await h.ws.handle({"cmd": "act", "id": p2["id"], "action": "not a dict"})   # 壊れた返事: 対局が止まる（PC 版と同じ）
        err = await h.next("error")
        assert err["text"].startswith("対局が止まりました") and h.ws.state["phase"] == "error"
        assert all(b.closed for b in h.bots)

    run(main())


def test_settings_llm_is_always_off_and_saved():
    async def main():
        store = MemoryStore()
        h = Harness(store)
        await h.ws.handle({"cmd": "settings", "patch": {"llm": {"enabled": True}, "threshold": 3.0}})
        assert h.log[-1]["t"] == "settings" and h.log[-1]["settings"]["llm"]["enabled"] is False
        assert store.load_settings()["threshold"] == 3.0
        await h.ws.handle({"cmd": "llm_status"})
        assert h.log[-1]["t"] == "llm_status" and h.log[-1]["ok"] is False
        # 作り直しても、保存した設定を読む
        h2 = Harness(store)
        assert h2.ws.hello()["settings"]["threshold"] == 3.0

    run(main())


class AsyncStore(MemoryStore):
    """IndexedDB のように、全部 async の置き場所。"""

    async def load_settings(self):
        await asyncio.sleep(0)
        return {"seat": 3, "speed": 0.0, "llm": {"enabled": True}}

    async def save_settings(self, s):
        await asyncio.sleep(0)
        MemoryStore.save_settings(self, s)

    async def list_games(self):
        return MemoryStore.list_games(self)

    async def load_game(self, game_id):
        return MemoryStore.load_game(self, game_id)

    async def save_game(self, game_id, record, meta):
        await asyncio.sleep(0)
        MemoryStore.save_game(self, game_id, record, meta)


def test_async_store():
    async def main():
        h = Harness(AsyncStore())
        assert h.ws.hello()["settings"]["seat"] == "random"   # open() の前は初期値
        await h.ws.open()
        s = h.ws.hello()["settings"]
        assert s["seat"] == 3 and s["speed"] == 0.0 and s["llm"]["enabled"] is False
        await h.ws.handle({"cmd": "new_game"})
        p = await h.next("prompt")
        assert p["legal"] and h.log[0]["t"] == "starting" and h.log[0]["human"] == 3
        await h.ws.close()
        assert all(b.closed for b in h.bots)

    run(main())


def test_reach_then_auto_tsumogiri_with_delay():
    """リーチ（宣言牌を選ぶ）→ その牌を切る → 後はツモ切りを聞かずに、間（0.6 × speed）を入れて切る。"""
    async def main():
        h = Harness(seed=3)
        await h.ws.handle({"cmd": "settings", "patch": {"speed": 1.5, "seat": 0}})
        await h.ws.handle({"cmd": "new_game"})
        reached = None
        while True:
            m = await asyncio.wait_for(h.q.get(), 30)
            if m["t"] == "prompt":
                lg = m["legal"]
                if reached is None and lg["reach"] and lg["riichi_discards"]:
                    reached = lg["riichi_discards"][0]
                    await h.ws.handle({"cmd": "act", "id": m["id"], "action": {"kind": "reach", "pai": reached}})
                elif reached is None and lg["discards"] and not lg["hora"]:
                    # シャンテン数がいちばん小さくなる牌を切る（テンパイを目指す）
                    hand = h.ws.game.view.hands[0]

                    def after(p):
                        rest = list(hand)
                        rest.remove(p)
                        return shanten_of(counts34(rest), len(h.ws.game.view.melds[0]))

                    pai = min(lg["discards"], key=after)
                    await h.ws.handle({"cmd": "act", "id": m["id"], "action": {"kind": "dahai", "pai": pai}})
                else:
                    await h.answer(m)
            elif m["t"] == "kyoku_end":
                if reached is not None:
                    break
                await h.ws.handle({"cmd": "continue"})
            elif m["t"] in ("game_end", "error"):
                break
        assert reached is not None, "半荘の間にリーチできなかった"
        evs = [x for x in h.log if x.get("t") == "snapshot" and x["ev"].get("actor") == 0]
        assert any(x["ev"]["type"] == "reach" for x in evs)
        i = next(n for n, x in enumerate(evs) if x["ev"]["type"] == "reach")
        assert evs[i + 1]["ev"] == {"type": "dahai", "actor": 0, "pai": reached, "tsumogiri": evs[i + 1]["ev"]["tsumogiri"]}
        forced = [n for n, x in enumerate(h.log) if x == {"sleep": FORCED_DISCARD_DELAY * 1.5}]
        assert forced, "リーチ後のツモ切りの間が無い"
        for n in forced:   # 間の後は聞かずに、自分のツモ切り
            nxt = next(x for x in h.log[n + 1:] if "t" in x)
            assert nxt["t"] == "snapshot" and nxt["ev"]["type"] == "dahai" and nxt["ev"]["actor"] == 0
            assert nxt["ev"]["tsumogiri"] is True
        await h.ws.close()

    run(main())


def test_speed_default_is_very_fast():
    """相手の速さの初期値は「とても速い」。前の初期値（1.0）のまま保存してあった設定も、読む時に替える。"""
    from mjcoach import settings as settings_mod
    assert settings_mod.merge({})["speed"] == 0.15
    # 初期値が 1.0 だった頃の保存（speed_v が無い）: 1.0 は初期値のままなので新しい初期値へ
    assert settings_mod.merge({"speed": 1.0, "seat": 2})["speed"] == 0.15
    # 自分で選んだ別の速さはそのまま
    assert settings_mod.merge({"speed": 0.5})["speed"] == 0.5
    # 新しい版で「標準」を選んで保存した物はそのまま
    saved = settings_mod.update(settings_mod.merge({}), {"speed": 1.0})
    assert settings_mod.merge(saved)["speed"] == 1.0


def test_play_mode_flows_to_bots_and_record():
    """選んだモードは次の対局の 4 体に渡り、牌譜に残る。対局の途中で変えても、その対局は始めのモードのまま。"""
    from mjcoach import settings as settings_mod

    async def main():
        h = Harness()
        hello = h.ws.hello()
        assert hello["settings"]["play_mode"] == "standard"
        assert [m["key"] for m in hello["play_modes"]] == ["standard", "top", "top2", "avoid4", "raw"]
        assert all(m["label"] and m["desc"] and m["bonus"].startswith("順位ボーナス") for m in hello["play_modes"])
        await h.ws.handle({"cmd": "settings", "patch": {"play_mode": "top2", "speed": 0.0}})
        assert h.ws.store.load_settings()["play_mode"] == "top2"
        await h.ws.handle({"cmd": "new_game"})
        p = await h.next("prompt")
        assert [b.play_mode for b in h.bots] == ["top2"] * 4
        await h.ws.handle({"cmd": "settings", "patch": {"play_mode": "raw"}})   # 対局の途中で変える
        await h.answer(p)
        while True:
            m = await asyncio.wait_for(h.q.get(), 30)
            if m["t"] == "prompt":
                await h.answer(m)
            elif m["t"] == "kyoku_end":
                await h.ws.handle({"cmd": "continue"})
            elif m["t"] in ("game_end", "error"):
                break
        assert m["t"] == "game_end"
        assert h.ws.store.load_game(m["id"])["play_mode"] == "top2"
        assert (await h.ws.api("/api/games"))[0]["play_mode"] == "top2"
        assert (await h.ws.api("/api/trends?mode=top2"))["play_mode"] == "top2"
        t = await h.ws.api("/api/trends?mode=raw")
        assert t["games"] == 0 and t["mode_games"]["top2"] == 1
        assert (await h.ws.api("/api/trends"))["play_mode"] == "all"
        # 次の対局は新しいモード
        await h.ws.handle({"cmd": "new_game"})
        await h.next("prompt")
        assert [b.play_mode for b in h.bots[-4:]] == ["raw"] * 4
        await h.ws.close()

    run(main())
    assert settings_mod.merge({"speed": 0.5})["play_mode"] == "standard"


def test_peek_marks_reviews_made_while_looking():
    # 「手牌」ボタン: 入れている間に打った手の採点には peeked の印。snapshot には相手の手が peek で入る
    from mjcoach import session_core as core_mod
    orig = core_mod.make_review
    core_mod.make_review = lambda *a, **k: {"i": 0}   # 練習用のボットは評価値を出さないので、採点の代わり

    async def main():
        h = Harness()
        await h.ws.handle({"cmd": "settings", "patch": {"mode": "after"}})   # 採点は対局の後に見せる（途中で出さない）
        await h.ws.handle({"cmd": "new_game"})
        n = 0
        while n < 6:
            m = await asyncio.wait_for(h.q.get(), 30)
            if m["t"] == "snapshot" and m["s"]["human"] is not None:
                others = [p for p in m["s"]["players"] if p["seat"] != m["s"]["human"]]
                assert all("peek" in p and "tiles" not in p for p in others)
            if m["t"] == "prompt":
                await h.ws.handle({"cmd": "peek", "on": n < 3})
                await h.answer(m)
                n += 1
        await asyncio.sleep(0.05)
        marks = [bool(r.get("peeked")) for r in h.ws.reviews]
        await h.ws.stop_game()
        assert marks[:3] == [True] * 3 and not any(marks[4:]), marks

    try:
        run(main())
    finally:
        core_mod.make_review = orig
