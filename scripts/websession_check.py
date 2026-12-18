"""ブラウザ用のセッション（mjcoach\\websession.py）が、PC 版（mjcoach\\server.py の Session）と同じに動くかを確かめる。

使い方:
  python scripts\\websession_check.py            # PC 版と比べる（Miai を使う）
  python scripts\\websession_check.py pure       # 子プロセス・スレッドなしで半荘が回るか（Miai の代わりにツモ切りの相手。約 10 秒）

PC 版と比べる時は、同じ種・同じ「自分の打ち方」で、
  (a) PC 版の Session（スレッド＋Miai。画面からの命令は handle に渡す）
  (b) WebSession（asyncio。ボットは同じ MiaiProcess を asyncio.to_thread で包んだ物）
を回し、画面に送った文の列を比べる。間（sleep）は実際には待たず、呼ばれた場所と長さを文の列に挟んで比べる。
AI の打ち方のモードは半荘ごとに変える（標準・ラス回避・2位以内狙い・素点重視）。
自分の打ち方は 4 通り（follow = ヒントの最善手 / noisy = 種つきの乱数で時々別の手・古い id・余計な continue /
call = 鳴ける時は鳴く・時々できない手 / after = まとめて振り返り・でたらめ）。ほかに、対局の途中で
やめる・やり直す・つなぎ直す（hello）場面も比べる。牌譜の保存と api（一覧・1 件・局の手順・傾向）も比べる。

設定と牌譜は _cache\\websession-check の中だけに置く（利用者の config\\settings.json・logs\\games は使わない）。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import queue
import random
import re
import shutil
import sys
import threading
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
CHECK = PROJ / "_cache" / "websession-check"
PC_DATA = CHECK / "pc-data"
WEB_DATA = CHECK / "web-data"
# mjcoach を読み込む前に、PC 版の設定と牌譜の置き場所を確認用のフォルダへ向ける
os.environ["MJCOACH_DATA"] = str(PC_DATA)
sys.path.insert(0, str(PROJ))

_STEM = re.compile(r"\d{8}-\d{6}_")                       # 牌譜の名前の日時の部分
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")   # started_at（始めた日時）


# ---------------------------------------------------------------- 自分の打ち方（同じ文の列には同じ返事）
class Player:
    def __init__(self, policy: str, seed: int) -> None:
        self.policy = policy
        self.rng = random.Random(seed)
        self.n_prompt = 0

    def respond(self, m: dict) -> list[dict]:
        t = m["t"]
        if t == "prompt":
            return self._act(m)
        if t == "review" and m["review"]["bad"]:
            return [{"cmd": "continue"}]
        if t == "kyoku_end":
            return [{"cmd": "continue"}]
        return []

    def _act(self, m: dict) -> list[dict]:
        self.n_prompt += 1
        lg, hint, pid = m["legal"], m.get("hint"), m["id"]
        p, rng = self.policy, self.rng
        out: list[dict] = []
        if p == "call" and self.n_prompt % 7 == 3:
            # できない手（「その手はできません」と聞き直しになる）
            bad = [{"kind": "dahai", "pai": "9z"}, {"kind": "chi", "index": 99}, {"kind": "bogus"},
                   {"kind": "reach", "pai": "9z"}][(self.n_prompt // 7) % 4]
            return [{"cmd": "act", "id": pid, "action": bad}]
        if p == "noisy" and self.n_prompt % 5 == 0:
            out.append({"cmd": "act", "id": pid - 1, "action": {"kind": "pass"}})   # 古い id（捨てられる）
            out.append({"cmd": "continue"})                                         # 余計な continue（次の待ちで消える）
        out.append({"cmd": "act", "id": pid, "action": self._choose(lg, hint)})
        return out

    def _choose(self, lg: dict, hint: dict | None) -> dict:
        p, rng = self.policy, self.rng
        calls = [("chi", i) for i in range(len(lg["chi"]))] + [("pon", i) for i in range(len(lg["pon"]))] + \
                [("kan", i) for i in range(len(lg["kan"]))]
        if p in ("follow", "noisy"):
            if lg["hora"]:
                return {"kind": "hora"}
            if hint and (p == "follow" or rng.random() >= 0.35):
                b = hint["best"]
                if b["kind"] == "dahai":
                    return {"kind": "dahai", "pai": b["tiles"][0], "tsumogiri": b["tiles"][0] == lg["tsumo_pai"]}
                if b["kind"] == "reach" and lg["riichi_discards"]:
                    return {"kind": "reach", "pai": lg["riichi_discards"][0]}
                if b["kind"] == "pass" and lg["pass"]:
                    return {"kind": "pass"}
                if b["kind"] in ("chi", "pon", "kan") and lg[b["kind"]]:
                    return {"kind": b["kind"], "index": 0}
                if b["kind"] == "ryukyoku" and lg["ryukyoku"]:
                    return {"kind": "ryukyoku"}
            if lg["reach"] and lg["riichi_discards"] and rng.random() < 0.5:
                return {"kind": "reach", "pai": rng.choice(lg["riichi_discards"])}
            if calls and rng.random() < 0.4:
                k, i = rng.choice(calls)
                return {"kind": k, "index": i}
            if lg["discards"]:
                pai = rng.choice(lg["discards"])
                return {"kind": "dahai", "pai": pai, "tsumogiri": pai == lg["tsumo_pai"]}
            return {"kind": "pass"}
        if p == "call":
            if lg["hora"]:
                return {"kind": "hora"}
            if calls:
                k, i = calls[0]
                return {"kind": k, "index": i}
            if lg["reach"] and lg["riichi_discards"]:
                pai = lg["riichi_discards"][-1]
                return {"kind": "reach", "pai": pai, "tsumogiri": pai == lg["tsumo_pai"]}
            if lg["ryukyoku"]:
                return {"kind": "ryukyoku"}
            if lg["discards"]:
                pai = lg["tsumo_pai"] if lg["tsumo_pai"] in lg["discards"] else lg["discards"][0]
                return {"kind": "dahai", "pai": pai, "tsumogiri": pai == lg["tsumo_pai"]}
            return {"kind": "pass"}
        # after: でたらめ（できる手の中から）
        if lg["hora"] and rng.random() < 0.7:
            return {"kind": "hora"}
        if lg["ryukyoku"] and rng.random() < 0.5:
            return {"kind": "ryukyoku"}
        if lg["reach"] and lg["riichi_discards"] and rng.random() < 0.5:
            return {"kind": "reach", "pai": rng.choice(lg["riichi_discards"]), "tsumogiri": rng.random() < 0.5}
        if calls and rng.random() < 0.3:
            k, i = rng.choice(calls)
            return {"kind": k, "index": i}
        if lg["discards"]:
            pai = rng.choice(lg["discards"])
            return {"kind": "dahai", "pai": pai, "tsumogiri": rng.random() < 0.5}
        return {"kind": "pass"}


def waits_review(m: dict, settings: dict) -> bool:
    """この review のあと、セッションが OK（continue）を待つか。"""
    return m["t"] == "review" and m["review"]["bad"] and settings.get("pause_on_bad", True)


# ---------------------------------------------------------------- 場面（対局の途中でやめる・やり直す）
# stop_at: (文の種類, 何回目) で、返事の代わりに命令を送る。then: その後の命令。
# new_game の後は、新しい対局の 2 回目の prompt で stop する。
SCENARIOS = {
    "stop_at_prompt": {"policy": "follow", "seed": 5505, "at": ("prompt", 3), "cmd": "stop"},
    "stop_at_kyoku_end": {"policy": "call", "seed": 6606, "at": ("kyoku_end", 1), "cmd": "stop"},
    "stop_at_review_wait": {"policy": "noisy", "seed": 7707, "at": ("review_bad", 1), "cmd": "stop"},
    "new_game_mid_game": {"policy": "follow", "seed": 8808, "at": ("prompt", 2), "cmd": "new_game"},
}

GAMES = {
    "follow": {"seed": 1101, "settings": {"speed": 1.0, "hint": True, "mode": "instant", "pause_on_bad": True,
                                          "seat": "random", "threshold": 2.0, "play_mode": "standard"}},
    "noisy": {"seed": 2202, "settings": {"speed": 0.5, "hint": True, "mode": "instant", "pause_on_bad": True,
                                         "seat": "random", "threshold": 1.0, "play_mode": "avoid4"}},
    "call": {"seed": 3303, "settings": {"speed": 1.0, "hint": False, "mode": "instant", "pause_on_bad": False,
                                        "seat": 2, "threshold": 2.0, "play_mode": "top2"}},
    "after": {"seed": 4404, "settings": {"speed": 2.0, "hint": False, "mode": "after", "pause_on_bad": True,
                                         "seat": "random", "threshold": 2.0, "play_mode": "raw"}},
}


class Script:
    """決まった所で返事の代わりに stop / new_game を送る。"""

    def __init__(self, scenario: dict | None) -> None:
        self.sc = scenario
        self.counts: dict[str, int] = {}
        self.done = False
        self.restarted = False
        self.prompts_after = 0

    def intercept(self, m: dict, settings: dict) -> dict | None:
        if self.sc is None:
            return None
        kind = m["t"]
        if kind == "review" and m["review"]["bad"]:
            kind = "review_bad"
        if self.restarted and m["t"] == "prompt":
            self.prompts_after += 1
            if self.prompts_after == 2:
                self.done = True
                return {"cmd": "stop"}
        if self.done or self.restarted:
            return None
        self.counts[kind] = self.counts.get(kind, 0) + 1
        want_kind, want_n = self.sc["at"]
        if kind == want_kind and self.counts[kind] == want_n:
            if self.sc["cmd"] == "stop":
                self.done = True
                return {"cmd": "stop"}
            self.restarted = True
            return {"cmd": "new_game"}
        return None


HELLO_AT = ("prompt", "kyoku_end", "game_end", "review_wait")


# ---------------------------------------------------------------- (a) PC 版
def run_pc(policy: str, seed: int, settings: dict, scenario: dict | None = None) -> dict:
    from mjcoach import server

    s = server.Session()
    log: list[str] = []
    hellos: list[str] = []
    q: queue.Queue = queue.Queue()

    def send(msg: dict) -> None:
        text = json.dumps(msg, ensure_ascii=False)
        log.append(text)
        q.put(json.loads(text))

    def rec_sleep(sec: float) -> None:
        log.append(json.dumps({"sleep": sec}))
        if s.abort:
            raise server.GameAborted()

    s.send = send
    s._sleep = rec_sleep
    player = Player(policy, seed)
    script = Script(scenario)
    s.handle({"cmd": "settings", "patch": settings})
    s.handle({"cmd": "new_game", "seed": seed})
    stopped = False
    while True:
        try:
            m = q.get(timeout=300)
        except queue.Empty:
            raise RuntimeError("PC 版から 300 秒なにも来ない")
        if m["t"] in ("prompt", "kyoku_end", "game_end"):
            hellos.append(json.dumps(s.hello(), ensure_ascii=False))
        if waits_review(m, s.settings):
            end = time.time() + 5
            while s.state.get("waiting") != "review" and time.time() < end:
                time.sleep(0.001)
            hellos.append(json.dumps(s.hello(), ensure_ascii=False))
        cmd = script.intercept(m, s.settings)
        if cmd is not None:
            s.handle(dict(cmd, seed=seed) if cmd["cmd"] == "new_game" else cmd)
            if cmd["cmd"] == "stop":
                stopped = True
            elif cmd["cmd"] == "new_game":
                player = Player(policy, seed)
            continue
        if m["t"] in ("game_end", "error"):
            break
        if m["t"] == "stopped":
            break
        for c in player.respond(m):
            s.handle(c)
    if stopped:
        time.sleep(1.0)   # 止めた後に何も来ないこと
        while not q.empty():
            q.get()
    hellos.append(json.dumps(s.hello(), ensure_ascii=False))
    thread_alive = bool(s.thread and s.thread.is_alive())
    left = []
    if s.game is not None:
        for a in s.game.agents:
            if getattr(a, "bot", None) is not None or getattr(a, "coach", None) is not None:
                left.append(a.name)
    return {"log": log, "hellos": hellos, "thread_alive": thread_alive, "agents_left": left, "session": s}


# ---------------------------------------------------------------- (b) ブラウザ版（MiaiProcess を to_thread で包む）
class ProcBot:
    made: list["ProcBot"] = []

    def __init__(self, seat: int, role: str, play_mode: str = "standard") -> None:
        from mjcoach.miai import MiaiProcess

        self.play_mode = play_mode
        self.proc = MiaiProcess(seat, tag=role, play_mode=play_mode)   # PC 版と同じ（"opp" は順位の見込みを出さない）
        self.closed = False
        ProcBot.made.append(self)

    def _call(self, event: dict) -> dict:
        self.proc.send(event)
        return self.proc.recv()

    async def react(self, event: dict) -> dict:
        return await asyncio.to_thread(self._call, event)

    def close(self) -> None:
        self.closed = True
        self.proc.kill()


async def run_web(policy: str, seed: int, settings: dict, scenario: dict | None = None,
                  real_sleep: bool = False) -> dict:
    from mjcoach.websession import DirStore, WebSession

    log: list[str] = []
    hellos: list[str] = []
    q: asyncio.Queue = asyncio.Queue()

    def send(msg: dict) -> None:
        text = json.dumps(msg, ensure_ascii=False)
        log.append(text)
        q.put_nowait(json.loads(text))

    async def rec_sleep(sec: float) -> None:
        log.append(json.dumps({"sleep": sec}))
        await asyncio.sleep(0)

    ws = WebSession(send=send, make_bot=ProcBot, store=DirStore(WEB_DATA), sleep=None if real_sleep else rec_sleep,
                    seed=seed, early_prompt=True)   # スマホ版と同じ（問いを先に送り、ヒントは後から）
    await ws.open()
    player = Player(policy, seed)
    script = Script(scenario)
    await ws.handle({"cmd": "settings", "patch": settings})
    await ws.handle({"cmd": "new_game"})
    stopped = False
    pending_prompt: dict | None = None
    while True:
        m = await asyncio.wait_for(q.get(), 300)
        # 問いが先・ヒントが後（early_prompt）: PC 版と比べられるよう、ヒントが届いてから 1 つの問いとして扱う
        if m["t"] == "prompt" and m.get("hint_pending"):
            pending_prompt = m
            continue
        if m["t"] == "hint":
            if pending_prompt is None or pending_prompt["id"] != m["id"]:
                continue
            m = dict(pending_prompt, hint=m["hint"])
            m.pop("hint_pending", None)
            pending_prompt = None
        if m["t"] in ("prompt", "kyoku_end", "game_end"):
            hellos.append(json.dumps(ws.hello(), ensure_ascii=False))
        if waits_review(m, ws.settings):
            hellos.append(json.dumps(ws.hello(), ensure_ascii=False))
        cmd = script.intercept(m, ws.settings)
        if cmd is not None:
            await ws.handle(cmd)
            if cmd["cmd"] == "stop":
                stopped = True
            elif cmd["cmd"] == "new_game":
                player = Player(policy, seed)
            continue
        if m["t"] in ("game_end", "error", "stopped"):
            break
        for c in player.respond(m):
            await ws.handle(c)
    if stopped:
        await asyncio.sleep(1.0)
        while not q.empty():
            q.get_nowait()
    hellos.append(json.dumps(ws.hello(), ensure_ascii=False))
    others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    return {"log": fold_hints(log), "hellos": hellos, "task": ws.task, "other_tasks": len(others),
            "gen_state": inspect.getgeneratorstate(ws._gen) if ws._gen is not None else None,
            "bots": list(ws.bots), "ws": ws}


# ---------------------------------------------------------------- 比べる
def fold_hints(log: list[str]) -> list[str]:
    """後から届いたヒント（{"t": "hint"}）を、その問い（prompt）に戻す。PC 版は問いにヒントが入っている。"""
    hints: dict[int, object] = {}
    for x in log:
        m = json.loads(x)
        if m.get("t") == "hint":
            hints[m["id"]] = m["hint"]
    out = []
    for x in log:
        m = json.loads(x)
        if m.get("t") == "hint":
            continue
        if m.get("t") == "prompt" and "hint_pending" in m:
            m.pop("hint_pending")
            m["hint"] = hints.get(m["id"], m.get("hint"))
            x = json.dumps(m, ensure_ascii=False)
        out.append(x)
    return out


_PENDING = re.compile(r', "hint_pending": (true|false)')


def norm(text: str) -> str:
    """対局の中身でない違い（始めた日時。後から届くヒントの印）だけを消す。"""
    return _PENDING.sub("", _ISO.sub("<iso>", _STEM.sub("<time>_", text)))


def compare_lists(a: list[str], b: list[str]) -> list[int]:
    bad = [i for i, (x, y) in enumerate(zip(a, b)) if norm(x) != norm(y)]
    if len(a) != len(b):
        bad.append(min(len(a), len(b)))
    return bad


def show(a: list[str], b: list[str], bad: list[int], label: str) -> None:
    for i in bad[:3]:
        print(f"    {label} {i}: PC  {a[i][:400] if i < len(a) else '(なし)'}")
        print(f"    {label} {i}: Web {b[i][:400] if i < len(b) else '(なし)'}")


def strip_record(rec: dict) -> dict:
    rec = dict(rec)
    rec.pop("started_at", None)
    rec.pop("seconds", None)
    rec["decisions"] = [dict(d, meta={k: v for k, v in (d["meta"] or {}).items() if k != "eval_time_ns"})
                        if d.get("meta") else d for d in rec["decisions"]]
    return rec


def kinds(log: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for x in log:
        m = json.loads(x)
        k = m.get("t") or "sleep"
        out[k] = out.get(k, 0) + 1
    return out


async def compare_api(pc_ids: list[str], web_ids: list[str], ws) -> tuple[int, int]:
    """PC 版の /api/... と WebSession.api の中身を比べる。戻り値: (比べた数, ずれ)。"""
    from mjcoach import server

    def body(resp) -> str:
        return norm(json.dumps(json.loads(resp.body), ensure_ascii=False, sort_keys=True))

    def wbody(x) -> str:
        return norm(json.dumps(x, ensure_ascii=False, sort_keys=True))

    n = bad = 0
    pairs = [(server.list_games(), await ws.api("/api/games"), "一覧")]
    for pid, wid in zip(pc_ids, web_ids):
        pairs.append((server.get_game(pid), await ws.api(f"/api/games/{wid}"), f"1 件 {wid}"))
        rec = json.loads(server.get_game(pid).body)
        for k in range(len(rec["kyokus"]) + 1):   # 最後の 1 つは範囲の外（404）
            for reveal in (0, 1):
                pairs.append((server.get_kyoku_steps(pid, k, reveal),
                              await ws.api(f"/api/games/{wid}/kyoku/{k}?reveal={reveal}"), f"局 {wid} {k} {reveal}"))
    pairs.append((server.get_trends(), await ws.api("/api/trends"), "傾向"))
    pairs.append((server.get_game("no-such-game"), await ws.api("/api/games/no-such-game"), "無い牌譜"))
    pairs.append((server.get_game("..%5Cx"), await ws.api("/api/games/..%5Cx"), "おかしい id"))
    for p, w, label in pairs:
        n += 1
        if body(p) != wbody(w):
            bad += 1
            print(f"  api ずれ（{label}）: PC {body(p)[:200]} / Web {wbody(w)[:200]}")
    return n, bad


def main_compare() -> None:
    from mjcoach import SETTINGS_PATH, GAMES_DIR
    from mjcoach.miai import MiaiProcess

    assert str(SETTINGS_PATH).startswith(str(CHECK)) and str(GAMES_DIR).startswith(str(CHECK)), "置き場所が確認用でない"
    procs: list = []
    orig_init = MiaiProcess.__init__

    def tracking_init(self, *a, **kw):
        orig_init(self, *a, **kw)
        procs.append(self)

    MiaiProcess.__init__ = tracking_init

    t0 = time.perf_counter()
    total_msgs = total_bad = total_sleeps = total_hellos = 0
    problems: list[str] = []
    pc_ids: list[str] = []
    web_ids: list[str] = []
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    last_ws = None

    for name, g in GAMES.items():
        n0 = len(procs)
        pc = run_pc(name, g["seed"], g["settings"])
        web = loop.run_until_complete(run_web(name, g["seed"], g["settings"]))
        last_ws = web["ws"]
        # 打ち方のモード: PC 版と Web 版の 8 体とも、設定のモード（ボットと pt の直し方）で作ったか
        modes = {p.mine.play_mode for p in procs[n0:]}
        if modes != {g["settings"]["play_mode"]} or len(procs) - n0 != 8:
            problems.append(f"{name}: Miai の席のモードが {modes}・{len(procs) - n0} 体（{g['settings']['play_mode']} で 8 体のはず）")
        bad = compare_lists(pc["log"], web["log"])
        hb = compare_lists(pc["hellos"], web["hellos"])
        n_sleep = sum(1 for x in pc["log"] if x.startswith('{"sleep"'))
        total_msgs += len(pc["log"]) - n_sleep
        total_sleeps += n_sleep
        total_hellos += len(pc["hellos"])
        total_bad += len(bad) + len(hb)
        end = json.loads(pc["log"][-1])
        print(f"[{name}] 種 {g['seed']}: 文 {len(pc['log']) - n_sleep} / {len(web['log']) - n_sleep}、間 {n_sleep} 回、"
              f"hello {len(pc['hellos'])} 回 → ずれ {len(bad)} 件・hello のずれ {len(hb)} 件  {kinds(pc['log'])}")
        show(pc["log"], web["log"], bad, "文")
        show(pc["hellos"], web["hellos"], hb, "hello")
        if end.get("t") != "game_end":
            problems.append(f"{name}: 半荘が終わっていない（最後 {end.get('t')}）")
            continue
        pc_ids.append(end["id"])
        web_ids.append(json.loads(web["log"][-1])["id"])

    # 牌譜（保存した物）
    rec_bad = 0
    for pid, wid in zip(pc_ids, web_ids):
        a = json.loads((PC_DATA / "games" / f"{pid}.json").read_text(encoding="utf-8"))
        b = json.loads((WEB_DATA / "games" / f"{wid}.json").read_text(encoding="utf-8"))
        if a.get("play_mode") not in {g["settings"]["play_mode"] for g in GAMES.values()}:
            problems.append(f"牌譜 {pid} の play_mode が {a.get('play_mode')}")
        if strip_record(a) != strip_record(b):
            rec_bad += 1
            diff = [k for k in sorted(set(a) | set(b)) if strip_record(a).get(k) != strip_record(b).get(k)]
            print(f"  牌譜のずれ {pid} / {wid}: {diff}")
        ma = (PC_DATA / "games" / f"{pid}.mjson").read_text(encoding="utf-8")
        mb = (WEB_DATA / "games" / f"{wid}.mjson").read_text(encoding="utf-8")
        if ma != mb:
            rec_bad += 1
            print(f"  .mjson のずれ {pid} / {wid}")
        xa = json.loads((PC_DATA / "games" / f"{pid}.meta.json").read_text(encoding="utf-8"))
        xb = json.loads((WEB_DATA / "games" / f"{wid}.meta.json").read_text(encoding="utf-8"))
        if norm(json.dumps(xa, sort_keys=True)) != norm(json.dumps(xb, sort_keys=True)):
            rec_bad += 1
            print(f"  .meta.json のずれ {pid} / {wid}")
    print(f"牌譜: {len(pc_ids)} 半荘ぶん（.json・.mjson・.meta.json）を比べて、ずれ {rec_bad} 件"
          "（除いたもの: started_at・seconds・meta の eval_time_ns）")

    n_api, api_bad = loop.run_until_complete(compare_api(pc_ids, web_ids, last_ws))
    print(f"api: {n_api} 件を比べて、ずれ {api_bad} 件（一覧・1 件・全部の局 × reveal 0/1・範囲の外・無い id・おかしい id）")

    # 途中でやめる・やり直す
    sc_bad = 0
    for name, sc in SCENARIOS.items():
        g = GAMES[sc["policy"]]
        pc = run_pc(sc["policy"], sc["seed"], g["settings"], sc)
        web = loop.run_until_complete(run_web(sc["policy"], sc["seed"], g["settings"], sc))
        bad = compare_lists(pc["log"], web["log"])
        hb = compare_lists(pc["hellos"], web["hellos"])
        last = json.loads(web["log"][-1])
        left = [b for b in ProcBot.made if not b.closed or b.proc.session is not None]
        ok_web = (web["task"] is None and web["other_tasks"] == 0 and web["gen_state"] == "GEN_CLOSED"
                  and all(b is None for b in web["bots"]) and not left and last.get("t") == "stopped")
        ok_pc = not pc["thread_alive"] and not pc["agents_left"] and json.loads(pc["log"][-1]).get("t") == "stopped"
        sc_bad += len(bad) + len(hb) + (0 if ok_web and ok_pc else 1)
        total_msgs += len(pc["log"])
        print(f"[{name}] 文 {len(pc['log'])} / {len(web['log'])} → ずれ {len(bad)}・hello のずれ {len(hb)}。"
              f"最後 {last.get('t')}。Web: タスク {web['task']}、ほかのタスク {web['other_tasks']}、"
              f"ジェネレーター {web['gen_state']}、閉じていないボット {len(left)}。PC: スレッド {pc['thread_alive']}、"
              f"閉じていない席 {pc['agents_left']}")
        show(pc["log"], web["log"], bad, "文")
        show(pc["hellos"], web["hellos"], hb, "hello")

    # Web だけ: 本物の間（asyncio.sleep）の最中にやめる
    async def stop_in_sleep() -> tuple[bool, list[str]]:
        from mjcoach.websession import DirStore, WebSession

        log: list[str] = []
        ws = WebSession(send=lambda m: log.append(json.dumps(m, ensure_ascii=False)), make_bot=ProcBot,
                        store=DirStore(WEB_DATA), seed=9909)
        await ws.handle({"cmd": "settings", "patch": {"speed": 3.0, "seat": 0, "mode": "after", "hint": False}})
        await ws.handle({"cmd": "new_game"})
        # 自分は起家。最初の prompt に答えると、相手の打牌の前の間（0.5 秒 × 3）に入る
        while not any('"t": "prompt"' in x for x in log):
            await asyncio.sleep(0.05)
        p = json.loads(next(x for x in log if '"t": "prompt"' in x))
        lg = p["legal"]
        await ws.handle({"cmd": "act", "id": p["id"], "action": {"kind": "dahai", "pai": lg["discards"][0]}})
        n_before = len(log)
        while len(log) == n_before:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.4)
        t0 = time.perf_counter()
        await ws.handle({"cmd": "stop"})
        dt = time.perf_counter() - t0
        n_stop = len(log)
        await asyncio.sleep(2.0)
        others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        left = [b for b in ProcBot.made if not b.closed or b.proc.session is not None]
        ok = (len(log) == n_stop and json.loads(log[-1])["t"] == "stopped" and not others and not left
              and ws._gen is not None and inspect.getgeneratorstate(ws._gen) == "GEN_CLOSED")
        print(f"[Web だけ: 間の最中にやめる] 止めるのにかかった {dt * 1000:.0f} ms、止めた後に来た文 {len(log) - n_stop}、"
              f"ほかのタスク {len(others)}、閉じていないボット {len(left)} → {'OK' if ok else 'NG'}")
        return ok, log

    ok_sleep, _ = loop.run_until_complete(stop_in_sleep())
    if not ok_sleep:
        sc_bad += 1

    alive = [p for p in procs if p.session is not None]
    print(f"Miai の席: 作った {len(procs)} 個、閉じていない {len(alive)} 個")
    dt = time.perf_counter() - t0
    print()
    print(f"まとめ: 半荘 {len(GAMES)} 回 × 2（PC 版と Web 版）＋途中でやめる場面 {len(SCENARIOS)} 個＋Web だけ 1 個、{dt:.0f} 秒")
    print(f"  画面に送った文 {total_msgs} 個・間 {total_sleeps} 回・hello {total_hellos} 回を比べて、ずれ {total_bad} 件")
    print(f"  牌譜のずれ {rec_bad} 件、api のずれ {api_bad} 件、途中でやめる場面の NG {sc_bad} 件")
    for p in problems:
        print("  問題:", p)
    loop.close()
    if total_bad or rec_bad or api_bad or sc_bad or alive or problems:
        print("WEBSESSION CHECK FAILED")
        sys.exit(1)
    print("WEBSESSION CHECK PASSED")


# ---------------------------------------------------------------- pure: 子プロセス・スレッドなし
class TsumogiriBot:
    """Miai の代わり（Python だけ）: 相手は自分のツモをそのまま切る。コーチと、何もできない時は none。"""

    def __init__(self, seat: int, role: str) -> None:
        self.seat, self.role, self.closed = seat, role, False

    async def react(self, ev: dict) -> dict:
        await asyncio.sleep(0)
        if self.role == "opp" and ev["type"] == "tsumo" and ev["actor"] == self.seat and ev["pai"] != "?":
            return {"type": "dahai", "actor": self.seat, "pai": ev["pai"], "tsumogiri": True}
        return {"type": "none"}

    def close(self) -> None:
        self.closed = True


def main_pure() -> None:
    import subprocess

    def no_popen(*a, **kw):
        raise AssertionError("子プロセスを起こそうとした")

    subprocess.Popen = no_popen   # websession が子プロセスを使えば、ここで止まる
    threads_before = threading.active_count()
    t0 = time.perf_counter()
    from mjcoach.websession import MemoryStore, WebSession
    t_import = time.perf_counter() - t0
    heavy = [m for m in ("fastapi", "uvicorn", "starlette", "mjcoach.agents", "mjcoach.server", "mjcoach.llm",
                         "torch", "websockets") if m in sys.modules]

    async def play() -> dict:
        msgs: list[dict] = []
        q: asyncio.Queue = asyncio.Queue()

        def send(m: dict) -> None:
            msgs.append(json.loads(json.dumps(m, ensure_ascii=False)))
            q.put_nowait(msgs[-1])

        bots: list[TsumogiriBot] = []

        def make_bot(seat: int, role: str, play_mode: str = "standard") -> TsumogiriBot:
            bots.append(TsumogiriBot(seat, role))
            return bots[-1]

        async def no_sleep(sec: float) -> None:
            await asyncio.sleep(0)

        store = MemoryStore()
        ws = WebSession(send=send, make_bot=make_bot, store=store, sleep=no_sleep, seed=12345)
        await ws.open()
        await ws.handle({"cmd": "settings", "patch": {"speed": 1.0, "hint": True, "seat": 1, "llm": {"enabled": True}}})
        await ws.handle({"cmd": "llm_status"})
        await ws.handle({"cmd": "new_game"})
        while True:
            m = await asyncio.wait_for(q.get(), 60)
            if m["t"] == "prompt":
                lg = m["legal"]
                if lg["hora"]:
                    a = {"kind": "hora"}
                elif lg["discards"]:
                    pai = lg["tsumo_pai"] if lg["tsumo_pai"] in lg["discards"] else lg["discards"][0]
                    a = {"kind": "dahai", "pai": pai, "tsumogiri": pai == lg["tsumo_pai"]}
                else:
                    a = {"kind": "pass"}
                await ws.handle({"cmd": "act", "id": m["id"], "action": a})
            elif m["t"] == "kyoku_end":
                await ws.handle({"cmd": "continue"})
            elif m["t"] in ("game_end", "error"):
                break
        games = await ws.api("/api/games")
        one = await ws.api(f"/api/games/{games[0]['id']}")
        steps = await ws.api(f"/api/games/{games[0]['id']}/kyoku/0?reveal=1")
        status = await ws.api("/api/status")
        return {"msgs": msgs, "games": games, "one": one, "steps": steps, "status": status, "bots": bots,
                "threads_in_game": threading.active_count(), "hello": ws.hello()}

    t1 = time.perf_counter()
    r = asyncio.run(play())
    dt = time.perf_counter() - t1
    counts: dict[str, int] = {}
    for m in r["msgs"]:
        counts[m["t"]] = counts.get(m["t"], 0) + 1
    last = r["msgs"][-1]
    llm = next(m for m in r["msgs"] if m["t"] == "llm_status")
    settings_msg = next(m for m in r["msgs"] if m["t"] == "settings")
    ok = (last["t"] == "game_end" and not heavy and r["threads_in_game"] == threads_before
          and threading.active_count() == threads_before and all(b.closed for b in r["bots"])
          and len(r["games"]) == 1 and r["one"]["id"] == last["id"] and r["steps"]["steps"]
          and llm["ok"] is False and settings_msg["settings"]["llm"]["enabled"] is False
          and r["hello"]["state"]["phase"] == "game_end")
    print(f"websession の読み込み {t_import * 1000:.0f} ms。読み込まれていないこと: fastapi・uvicorn・starlette・"
          f"mjcoach.agents・mjcoach.server・mjcoach.llm・torch・websockets → 読み込まれた物 {heavy or 'なし'}")
    print(f"半荘 1 回（相手はツモ切り、局 {len(r['one']['kyokus'])}）を {dt:.1f} 秒。文 {counts}。"
          f"スレッド {threads_before} → 対局中 {r['threads_in_game']} → 後 {threading.active_count()}、子プロセス 0")
    print(f"api: 一覧 {len(r['games'])} 件、局の手順 {len(r['steps']['steps'])} 手、status {r['status']}。"
          f"llm_status: {llm['text']}")
    print("PURE CHECK PASSED" if ok else "PURE CHECK FAILED")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "pure":
        main_pure()
    else:
        if CHECK.exists():
            shutil.rmtree(CHECK)
        CHECK.mkdir(parents=True)
        main_compare()
