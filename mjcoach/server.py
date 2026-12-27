"""ブラウザで打つためのサーバー（FastAPI + WebSocket）。このパソコンの中（127.0.0.1）だけで待つ。

起動:  python -m mjcoach.server   → http://127.0.0.1:8765 を開く

作り:
  - 対局は別スレッドで進む（game.py の Game.run() は同期）。自分の番になると、画面に聞いて返事を待つ
  - 相手 3 体とコーチ 1 体は Miai（同じプロセスの中で、1 つの重みを 4 席で使い回す）
  - 画面へは、通知 1 つごとに卓の状態をまるごと送る（ブラウザ側は描くだけ）
  - 何を送るか・どう判断するかは session_core.py（スマホ単体版の websession.py と共有）。
    ここに残るのは、止まって待つ所（間・自分の番の返事・続行）と、スレッド・子プロセス・WebSocket
"""
from __future__ import annotations

import asyncio
import json
import os
import queue
import threading
import time
import traceback
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import GAMES_DIR, PROJ, TEST_DATA, llm, play_modes, settings as settings_mod
from . import session_core as core
from .agents import Agent, MiaiAgent
from .miai import MiaiProcess
from .game import Game, save_record
# DELAYS・slim_cand・slim_review・write_meta は session_core に移した。ほかのスクリプトがここから読むので残す
from .session_core import DELAYS, slim_cand, slim_review, write_meta  # noqa: F401
from .table import IN_GAME, NONE, TableState

WEB_DIR = PROJ / "web"
# ポートは環境変数 MJCOACH_PORT で変えられる（8765 を別のソフトが使っている時や、2 つ目を試しに動かす時）
HOST, PORT = "127.0.0.1", int(os.environ.get("MJCOACH_PORT") or 8765)


class GameAborted(Exception):
    pass


class HumanAgent(Agent):
    """自分の席。コーチ（同じ席の視点の Miai）を横に付ける。"""

    name = core.HUMAN_NAME

    def __init__(self, session: "Session", play_mode: str = play_modes.DEFAULT) -> None:
        self.session = session
        self.play_mode = play_mode
        self.coach: MiaiProcess | None = None
        self._legal: dict | None = None

    def start(self, seat: int) -> None:
        self.seat = seat
        self.coach = MiaiProcess(seat, tag="coach", play_mode=self.play_mode)

    def post(self, event: dict, legal: dict | None) -> None:
        self._legal = legal
        self.coach.send(event)

    def collect(self) -> dict:
        reply = self.coach.recv()
        if self._legal is None:
            return NONE
        return self.session.human_turn(self._legal, reply)

    def close(self) -> None:
        if self.coach:
            self.coach.kill()
            self.coach = None


class Session:
    """対局 1 つと、つながっている画面。使うのは 1 人なので 1 つだけ。"""

    def __init__(self) -> None:
        self.settings = settings_mod.load()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.outs: list[asyncio.Queue] = []   # つながっている画面ごとの送信待ち
        self.thread: threading.Thread | None = None
        self.game: Game | None = None
        self.abort = False
        self.answers: queue.Queue = queue.Queue()
        self.continue_ev = threading.Event()
        self.prompt_id = 0
        self.human_seat = 0
        self.names = ["", "", "", ""]
        self.play_mode = play_modes.DEFAULT   # 今の対局の打ち方のモード（対局の始めに設定から決める）
        self.reviews: list[dict] = []
        self._pending_review: dict | None = None
        self._after_reach: dict | None = None
        # 画面をつなぎ直した時に送り直すもの
        self.state: dict = {"phase": "idle"}
        self.lock = threading.Lock()
        # ローカル LLM の解説は、対局を止めないよう別スレッドで 1 つずつ作る
        self.llm_q: queue.Queue = queue.Queue()
        threading.Thread(target=self._llm_worker, daemon=True, name="llm").start()

    # ------------------------------------------------------------ ローカル LLM（任意）
    def _llm_worker(self) -> None:
        while True:
            job = self.llm_q.get()
            try:
                if job[0] == "explain":
                    r = job[1]
                    text = llm.explain(r, self.settings["llm"]) if self.settings["llm"]["enabled"] else None
                    r.pop("llm_pending", None)
                    r["llm"] = text
                    self.send({"t": "review_llm", "i": r.get("i"), "text": text})
                elif job[0] == "resave":
                    path, record = job[1], job[2]
                    save_record(record, GAMES_DIR, stem=path.stem)
                elif job[0] == "status":
                    self.send({"t": "llm_status", **llm.status(self.settings["llm"])})
            except Exception:
                traceback.print_exc()

    def _queue_llm(self, r: dict) -> None:
        if not self.settings["llm"]["enabled"] or r.get("llm") or r.get("llm_pending"):
            return
        r["llm_pending"] = True
        self.llm_q.put(("explain", r))

    # ------------------------------------------------------------ 画面へ送る
    def send(self, msg: dict) -> None:
        """つながっている画面ぜんぶに送る（タブを 2 つ開いても、どちらも同じ卓を映す）。"""
        if self.loop is None:
            return
        for q in list(self.outs):
            self.loop.call_soon_threadsafe(q.put_nowait, msg)

    def hello(self) -> dict:
        return {"t": "hello", "settings": self.settings, "state": self.state, "play_modes": play_modes.ui_table()}

    # ------------------------------------------------------------ 画面から来る
    def handle(self, msg: dict) -> None:
        cmd = msg.get("cmd")
        if cmd == "new_game":
            # 対局の種は確かめる時だけ（確認用のサーバー）。ふだんは毎回でたらめ
            seed = msg.get("seed")
            ok = TEST_DATA and isinstance(seed, int) and not isinstance(seed, bool)
            self.start_game(seed=seed if ok else None)
        elif cmd == "stop":
            self.stop_game()
            self.state = {"phase": "idle"}
            self.send({"t": "stopped"})
        elif cmd == "act":
            self.answers.put(msg)
        elif cmd == "continue":
            self.continue_ev.set()
        elif cmd == "peek":
            self.peeking = bool(msg.get("on"))
            if self.peeking:
                self._peeked_turn = True
        elif cmd == "settings":
            self.settings = settings_mod.update(self.settings, msg.get("patch") or {})
            settings_mod.save(self.settings)
            self.send({"t": "settings", "settings": self.settings})
            if "llm" in (msg.get("patch") or {}) and self.settings["llm"]["enabled"]:
                self.llm_q.put(("status",))
        elif cmd == "llm_status":
            self.llm_q.put(("status",))

    # ------------------------------------------------------------ 対局
    def start_game(self, seed: int | None = None) -> None:
        """seed は確かめる時だけ（同じ種なら同じ牌山・同じ席。ふだんは None = 毎回でたらめ）。"""
        self.stop_game()
        self.abort = False
        self.reviews = []
        self._pending_review = None
        self._after_reach = None
        self._peeked_turn = getattr(self, "peeking", False)
        self.answers = queue.Queue()
        self.thread = threading.Thread(target=self._run, args=(seed,), daemon=True, name="game")
        self.thread.start()

    def stop_game(self) -> None:
        self.abort = True
        self.continue_ev.set()
        t = self.thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=20)
        self.thread = None

    def _run(self, seed: int | None = None) -> None:
        seat = core.pick_seat(self.settings["seat"], seed)
        self.human_seat = seat
        play_mode = self.play_mode = self.settings["play_mode"]   # 対局の途中で設定を変えても、この対局はこのまま
        names = core.seat_names(seat)
        human = HumanAgent(self, play_mode)
        agents: list[Agent] = [human if s == seat else MiaiAgent(names[s], play_mode=play_mode) for s in range(4)]
        self.names = [a.name for a in agents]
        self.state = {"phase": "starting"}
        self.send(core.starting_msg(self.names, seat))
        game = Game(agents, seed=seed, on_event=self.on_event, human_seat=seat)
        self.game = game
        try:
            record = game.run()
        except GameAborted:
            return
        except Exception as ex:
            traceback.print_exc()
            self.state = {"phase": "error", "text": str(ex)}
            self.send({"t": "error", "text": f"対局が止まりました: {ex}"})
            return
        core.finish_record(record, self.reviews, self.settings, play_mode)
        path = save_record(record, GAMES_DIR)
        write_meta(path, record)
        # 解説がまだ無い悪手は、これから作って牌譜に書き足す
        if self.settings["llm"]["enabled"]:
            for r in self.reviews:
                if r["bad"]:
                    self._queue_llm(r)
            self.llm_q.put(("resave", path, record))
        payload = core.game_end_msg(path.stem, self.names, seat, record, self.reviews)
        self.state = {"phase": "game_end", "game_end": payload}
        self.send(payload)

    # ------------------------------------------------------------ 卓からの通知
    def _sleep(self, sec: float) -> None:
        end = time.monotonic() + sec
        while time.monotonic() < end:
            if self.abort:
                raise GameAborted()
            time.sleep(min(0.05, max(0.0, end - time.monotonic())))

    def _wait_continue(self) -> None:
        self.continue_ev.clear()
        while not self.continue_ev.wait(0.2):
            if self.abort:
                raise GameAborted()
        if self.abort:
            raise GameAborted()

    def on_event(self, ev: dict, view: TableState | None, k) -> None:
        if self.abort:
            raise GameAborted()
        t = ev["type"]
        if t in IN_GAME:
            delay = core.event_delay(ev, self.human_seat, float(self.settings["speed"]))
            if delay is not None:
                self._sleep(delay)
            msg = core.snapshot_msg(ev, view, self.human_seat, self.names)
            self.state = {"phase": "playing", "snapshot": msg}
            self.send(msg)
            self._flush_review()
        elif t == "end_kyoku":
            self._flush_review()
            payload = core.kyoku_end_msg(view, k, self.names, self.human_seat)
            self.state = {"phase": "kyoku_end", "kyoku_end": payload, "snapshot": self.state.get("snapshot")}
            self.send(payload)
            self._wait_continue()

    def _flush_review(self) -> None:
        """直前の自分の手の評価を画面に出す（即時指摘の時）。悪手なら、設定により OK を待つ。"""
        r = self._pending_review
        if r is None:
            return
        self._pending_review = None
        if not core.shows_review_now(self.settings):
            return
        if r["bad"]:
            self._queue_llm(r)
        self.send(core.review_msg(r))
        if core.pauses_on(r, self.settings):
            self.state = dict(self.state, review=slim_review(r), waiting="review")
            self._wait_continue()
            self.state.pop("waiting", None)

    # ------------------------------------------------------------ 自分の番
    def human_turn(self, legal: dict, coach_reply: dict) -> dict:
        view = self.game.view
        reaction = None
        self._peeked_turn = getattr(self, "peeking", False)   # 画面で相手の手牌を見ているか（「手牌」ボタン）
        if self._after_reach is not None:
            # リーチを宣言した時に選んでおいた牌を切る
            queued, self._after_reach = self._after_reach, None
            reaction = core.reach_discard(queued, legal)
        if reaction is None:
            # リーチ後で、ツモ切りしかできない時は聞かずに切る
            forced = core.forced_tsumogiri(view, legal)
            if forced is not None:
                self._sleep(core.FORCED_DISCARD_DELAY * float(self.settings["speed"]))
                reaction = forced
        if reaction is None:
            reaction = self._ask(legal, coach_reply, view)

        threshold = play_modes.judge_threshold(float(self.settings["threshold"]), self.play_mode)
        review = core.make_review(legal, coach_reply, reaction, threshold, view,
                                  len(self.game.events), self.names)
        core.mark_peeked(review, self._peeked_turn or getattr(self, "peeking", False))
        if review is not None:
            self.reviews.append(review)
            self._pending_review = review
        return reaction

    def _ask(self, legal: dict, coach_reply: dict, view: TableState) -> dict:
        prompt = core.build_prompt(legal, view)
        hint_data = core.hint_data(legal, coach_reply, self.settings)
        while True:
            self.prompt_id += 1
            pid = self.prompt_id
            msg = core.prompt_msg(pid, prompt, hint_data)
            self.state = dict(self.state, phase="playing", prompt=msg)
            self.send(msg)
            ans = self._wait_answer(pid)
            self.state.pop("prompt", None)
            reaction, after_reach = core.resolve_action(legal, prompt, ans.get("action") or {})
            if reaction is not None:
                if after_reach is not None:
                    self._after_reach = after_reach
                return reaction
            self.send(dict(core.NOTICE_CANNOT))

    def _wait_answer(self, pid: int) -> dict:
        while True:
            try:
                msg = self.answers.get(timeout=0.2)
            except queue.Empty:
                if self.abort:
                    raise GameAborted() from None
                continue
            if msg.get("id") == pid:
                return msg


# ---------------------------------------------------------------- FastAPI
app = FastAPI(title="mahjong-coach")
session = Session()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/games")
def list_games() -> JSONResponse:
    return JSONResponse(core.read_game_metas(GAMES_DIR))


def _load_record(game_id: str) -> dict | None:
    return core.read_record(GAMES_DIR, game_id)


@app.get("/api/trends")
def get_trends(mode: str = "all") -> JSONResponse:
    """たまった牌譜から、Miai とずれやすい場面をまとめる（傾向のタブ）。mode: 打ち方のモード（"all" はすべて）。"""
    from .trends import analyze

    recs = []
    for m in core.read_game_metas(GAMES_DIR)[:core.TRENDS_READ]:
        rec = _load_record(str(m.get("id", "")))
        if rec is not None:
            recs.append((m["id"], rec))
    return JSONResponse(analyze(recs, core.trends_mode(mode)))


@app.get("/api/games/{game_id}")
def get_game(game_id: str) -> JSONResponse:
    rec = _load_record(game_id)
    if rec is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse(core.game_detail(game_id, rec))


@app.get("/api/games/{game_id}/kyoku/{n}")
def get_kyoku_steps(game_id: str, n: int, reveal: int = 0) -> JSONResponse:
    """保存した牌譜の n 局目を、通知 1 つごとの卓の状態にして返す（見直し用）。"""
    rec = _load_record(game_id)
    body = None if rec is None else core.kyoku_steps(rec, n, reveal)
    if body is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse(body)


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    session.loop = asyncio.get_running_loop()
    out: asyncio.Queue = asyncio.Queue()
    await ws.send_text(json.dumps(session.hello(), ensure_ascii=False))
    session.outs.append(out)

    async def writer() -> None:
        while True:
            msg = await out.get()
            await ws.send_text(json.dumps(msg, ensure_ascii=False))

    task = asyncio.create_task(writer())
    try:
        while True:
            data = await ws.receive_text()
            try:
                session.handle(json.loads(data))
            except Exception:
                traceback.print_exc()
    except WebSocketDisconnect:
        pass
    finally:
        task.cancel()
        if out in session.outs:
            session.outs.remove(out)


@app.get("/api/status")
def get_status() -> JSONResponse:
    """起動の確認用: 今の状態と、つながっている画面の数。"""
    # data: "user" = 利用者の設定と牌譜 / "test" = 確認用のフォルダ（確認用のスクリプトは "test" の時だけ動く）
    return JSONResponse(core.status_body(session.state, len(session.outs), "test" if TEST_DATA else "user"))


class _FreshStatic(StaticFiles):
    """画面のファイル（app.js・style.css など）を、開くたびにサーバーへ確かめさせる。

    何も付けないと、ブラウザは「前に読んだ物」をしばらく確かめずに使う事がある（最後に変えた時刻から見積もった間）。
    直した後に exe を開き直しても古い画面のまま、を無くすため（2026-12-13。変わっていなければ 304 が返るだけなので軽い）。
    """

    async def get_response(self, path, scope):  # type: ignore[override]
        resp = await super().get_response(path, scope)
        resp.headers.setdefault("Cache-Control", "no-cache")
        return resp


# 画面のファイル。「/」に付けるので、ほかの道（/api/…）より後に書く
app.mount("/", _FreshStatic(directory=WEB_DIR), name="web")


def _redirect_output_to_log() -> None:
    """exe から窓なし（pythonw）で起こされた時は、画面の代わりにファイルへ記録する。"""
    import os
    import sys

    path = os.environ.get("MJCOACH_LOG")
    if not path:
        return
    try:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and p.stat().st_size > 2_000_000:
            p.unlink()   # 大きくなりすぎたら作り直す
        f = open(p, "a", buffering=1, encoding="utf-8")
        sys.stdout = f
        sys.stderr = f
        print(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} 起動 ---")
    except OSError:
        pass


def main() -> None:
    import uvicorn

    _redirect_output_to_log()
    print(f"麻雀の練習ツール: http://{HOST}:{PORT} をブラウザで開いてください（止めるには Ctrl+C）")
    try:
        uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
    finally:
        session.stop_game()


if __name__ == "__main__":
    main()
