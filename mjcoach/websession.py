"""ブラウザの中の Python（Pyodide）で動くセッション。スレッドなし・止まって待たない（asyncio で await する）。

PC 版の server.Session と同じ文（JSON）を同じ順で画面に送る。画面のコード（web\\app.js）は共用。
何を送るか・どう判断するかは session_core.py（PC 版と同じ関数）。ここにあるのは await で待つ所だけ。

外の物は全部注入する:

    ws = WebSession(
        send=send,            # send(msg: dict)。画面へ送る（PC 版の WebSocket と同じ JSON）。その場で JSON にすること
        make_bot=make_bot,    # make_bot(seat, role, play_mode) -> bot。role は "opp"（相手 3 体）か "coach"（自分の席のコーチ）。
                              #   play_mode は打ち方のモード（play_modes.py のキー。4 体とも同じ。ボット ID と pt の直し方が決まる）。
                              #   bot は  async react(event: dict) -> dict  と  close()  を持つ。
                              #   react はいつも 1 つ返す（何もできない時は {"type":"none"}。できる時は手と meta）。
                              #   = PC 版の MiaiProcess と同じ（Mortal のレビュー用モードの形）。event は席ごとに見えない牌を "?" にした物
        store=store,          # 設定と牌譜の置き場所（下の MemoryStore・DirStore と同じ形。同期でも async でもよい）
        sleep=asyncio.sleep,  # 間（秒）。既定は asyncio.sleep
        seed=None,            # テスト用: 対局の種（牌山と、設定が "random" の時の席）を固定する
    )
    await ws.open()           # 設定を store から読む（store が async の時は、hello の前に必ず呼ぶ）
    send(ws.hello())          # 画面がつながった時に送る物（PC 版と同じ）
    await ws.handle(msg)      # 画面から来た命令（new_game / stop / act / continue / settings / llm_status）
    await ws.api(path)        # /api/games, /api/games/{id}, /api/games/{id}/kyoku/{n}?reveal=0|1, /api/status の JSON
    await ws.close()          # 対局を止めてボットを閉じる（ページを閉じる時）

PC 版との違い（わざと）:
  - ローカル LLM の解説は無い。設定の llm.enabled はいつも False、llm_status には「使えない」を返す。
  - /api/status の screens は self.screens（既定 1）、data は store.data_kind（既定 "user"）。
  - 対局を止める（stop・対局中の new_game）は、スレッドの join ではなく、対局のタスクを cancel して待つ。
"""
from __future__ import annotations

import asyncio
import inspect
import json
import traceback
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import play_modes
from . import session_core as core
from . import settings as settings_mod
from .game import Game, record_stem, save_record
from .table import IN_GAME, NONE, mask_event

LLM_UNAVAILABLE = {"ok": False, "text": "スマホ版では、ローカル LLM の解説は使えません"}


async def _maybe_await(x):
    """同期の戻り値でも、await できる物（コルーチン・JavaScript の Promise）でも受ける。"""
    if inspect.isawaitable(x):
        return await x
    return x


def _plain(x):
    """JSON にして戻した写し（画面に届く物と同じ形。後から書き換わっても影響しない）。"""
    return json.loads(json.dumps(x, ensure_ascii=False))


def _no_llm(s: dict) -> dict:
    s["llm"]["enabled"] = False
    return s


class _Seat:
    """Game に渡す席（steps() で回すので、名前だけあればよい）。"""

    def __init__(self, name: str) -> None:
        self.name = name


class WebSession:
    def __init__(self, send, make_bot, store, sleep=None, seed: int | None = None,
                 early_prompt: bool = False) -> None:
        self._send_fn = send
        self.make_bot = make_bot
        self.store = store
        self._sleep_fn = sleep or asyncio.sleep
        self.seed = seed
        # True: 自分の番は、コーチ（Miai）の計算を待たずにすぐ聞く（prompt の hint は None と hint_pending、
        # 計算が済んだら {"t": "hint"} を送る）。打った手の採点は、打った後でコーチの答えを待って作る
        self.early_prompt = early_prompt
        self.settings: dict = _no_llm(settings_mod.merge({}))
        self._loaded = False
        self.task: asyncio.Task | None = None
        self.game: Game | None = None
        self.bots: list = [None] * 4
        self._gen = None                 # 今の対局のジェネレーター（止めた時に閉じたかを確かめる用）
        self.answers: asyncio.Queue = asyncio.Queue()
        self.continue_ev = asyncio.Event()
        self.prompt_id = 0
        self.human_seat = 0
        self.names = ["", "", "", ""]
        self.play_mode = play_modes.DEFAULT   # 今の対局の打ち方のモード（対局の始めに設定から決める）
        self.reviews: list[dict] = []
        self._pending_review: dict | None = None
        self._after_reach: dict | None = None
        self.peeking = False             # 画面で相手の手牌を見ているか（「手牌」ボタン）
        self._peeked_turn = False        # 今の自分の番のあいだに、一度でも見たか
        # 画面をつなぎ直した時に送り直すもの
        self.state: dict = {"phase": "idle"}
        self.screens = 1
        # store が同期なら、ここで設定を読んでおく（async なら open() で）
        if not inspect.iscoroutinefunction(getattr(store, "load_settings", None)):
            res = store.load_settings()
            if not inspect.isawaitable(res):
                self._apply_loaded(res)

    # ------------------------------------------------------------ 始めと終わり
    def _apply_loaded(self, data) -> None:
        self.settings = _no_llm(settings_mod.merge(data) if isinstance(data, dict) else settings_mod.merge({}))
        self._loaded = True

    async def open(self) -> None:
        """設定を store から読む（2 回目からは何もしない）。"""
        if self._loaded:
            return
        self._apply_loaded(await _maybe_await(self.store.load_settings()))

    async def close(self) -> None:
        """対局を止めて、ボットを閉じる。"""
        await self.stop_game()

    @property
    def data_kind(self) -> str:
        return getattr(self.store, "data_kind", "user")

    # ------------------------------------------------------------ 画面へ送る
    def send(self, msg: dict) -> None:
        res = self._send_fn(msg)
        if inspect.isawaitable(res):
            asyncio.ensure_future(res)

    def hello(self) -> dict:
        return _plain({"t": "hello", "settings": self.settings, "state": self.state, "play_modes": play_modes.ui_table()})

    # ------------------------------------------------------------ 画面から来る
    async def handle(self, msg: dict) -> None:
        """画面から来た命令（PC 版の Session.handle と同じ）。例外は記録して止めない（PC 版の WebSocket と同じ）。"""
        try:
            await self._handle(msg)
        except Exception:
            traceback.print_exc()

    async def _handle(self, msg: dict) -> None:
        await self.open()
        cmd = msg.get("cmd")
        if cmd == "new_game":
            await self.start_game(self.seed)
        elif cmd == "stop":
            await self.stop_game()
            self.state = {"phase": "idle"}
            self.send({"t": "stopped"})
        elif cmd == "act":
            self.answers.put_nowait(msg)
        elif cmd == "continue":
            self.continue_ev.set()
        elif cmd == "peek":
            self.set_peek(bool(msg.get("on")))
        elif cmd == "settings":
            self.settings = _no_llm(settings_mod.update(self.settings, msg.get("patch") or {}))
            await _maybe_await(self.store.save_settings(self.settings))
            self.send({"t": "settings", "settings": self.settings})
        elif cmd == "llm_status":
            self.send({"t": "llm_status", **LLM_UNAVAILABLE})

    # ------------------------------------------------------------ 対局
    async def start_game(self, seed: int | None = None) -> None:
        await self.stop_game()
        self.reviews = []
        self._pending_review = None
        self._after_reach = None
        self.answers = asyncio.Queue()
        seat = core.pick_seat(self.settings["seat"], seed)
        self.human_seat = seat
        self.play_mode = self.settings["play_mode"]   # 対局の途中で設定を変えても、この対局はこのまま
        self.names = core.seat_names(seat)
        self.state = {"phase": "starting"}
        self.send(core.starting_msg(self.names, seat))
        self.task = asyncio.ensure_future(self._run(seed, seat))

    async def stop_game(self) -> None:
        t, self.task = self.task, None
        if t is None or t.done() or t is asyncio.current_task():
            return
        t.cancel()
        try:
            await t
        except (asyncio.CancelledError, Exception):
            pass

    async def _run(self, seed: int | None, seat: int) -> None:
        game = Game([_Seat(n) for n in self.names], seed=seed, human_seat=seat, track_view=True)
        self.game = game
        self._gen = None
        game.mark_start()
        bots: list = []
        try:
            try:
                for s in range(4):   # PC 版と同じく席の順に起こす
                    bots.append(await _maybe_await(self.make_bot(s, "coach" if s == seat else "opp", self.play_mode)))
                self.bots = bots
                record = await self._drive(game, bots, seat)
            finally:
                if self._gen is not None:
                    self._gen.close()
                for b in bots:
                    try:
                        await _maybe_await(b.close())
                    except Exception:
                        pass
                self.bots = [None] * 4
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            traceback.print_exc()
            self.state = {"phase": "error", "text": str(ex)}
            self.send({"t": "error", "text": f"対局が止まりました: {ex}"})
            return
        try:
            core.finish_record(record, self.reviews, self.settings, self.play_mode)
            game_id = record_stem(record)
            await _maybe_await(self.store.save_game(game_id, record, core.make_meta(game_id, record)))
            payload = core.game_end_msg(game_id, self.names, seat, record, self.reviews)
            self.state = {"phase": "game_end", "game_end": payload}
            self.send(payload)
        except Exception:
            traceback.print_exc()   # PC 版も、保存に失敗した時は記録だけ（画面には何も送らない）

    async def _drive(self, game: Game, bots: list, seat: int) -> dict:
        """Game.steps() を回す: 通知ごとに画面へ出し、4 体に配って返事を集め、自分の番なら画面に聞く。"""
        gen = self._gen = game.steps()
        try:
            ev, legals = next(gen)
            while True:
                # 4 体の計算は、画面に出す前の間（_on_event の sleep）と同時に進める。順番に足さない
                tasks = [asyncio.ensure_future(_maybe_await(bots[s].react(mask_event(ev, s)))) for s in range(4)]
                try:
                    await self._on_event(ev, game.view, game.step_kyoku)
                    if legals[seat] is not None and self.early_prompt:
                        # 自分の番: コーチの計算と、人が考える時間を重ねる（答えは採点とヒントに使う）
                        mine = await self._human_turn(legals[seat], tasks[seat])
                        replies = list(await asyncio.gather(*tasks))
                        replies[seat] = mine
                    else:
                        replies = list(await asyncio.gather(*tasks))
                        coach_reply = replies[seat]
                        replies[seat] = NONE if legals[seat] is None else await self._human_turn(legals[seat],
                                                                                                coach_reply)
                except BaseException:
                    for t in tasks:
                        t.cancel()
                    raise
                ev, legals = gen.send(replies)
        except StopIteration as stop:
            return stop.value

    # ------------------------------------------------------------ 卓からの通知
    async def _sleep(self, sec: float) -> None:
        await self._sleep_fn(sec)

    async def _wait_continue(self) -> None:
        self.continue_ev.clear()
        await self.continue_ev.wait()

    async def _on_event(self, ev: dict, view, k) -> None:
        t = ev["type"]
        if t in IN_GAME:
            delay = core.event_delay(ev, self.human_seat, float(self.settings["speed"]))
            if delay is not None:
                await self._sleep(delay)
            msg = core.snapshot_msg(ev, view, self.human_seat, self.names)
            self.state = {"phase": "playing", "snapshot": msg}
            self.send(msg)
            await self._flush_review()
        elif t == "end_kyoku":
            await self._flush_review()
            payload = core.kyoku_end_msg(view, k, self.names, self.human_seat)
            self.state = {"phase": "kyoku_end", "kyoku_end": payload, "snapshot": self.state.get("snapshot")}
            self.send(payload)
            await self._wait_continue()

    async def _flush_review(self) -> None:
        r = self._pending_review
        if r is None:
            return
        self._pending_review = None
        if not core.shows_review_now(self.settings):
            return
        self.send(core.review_msg(r))
        if core.pauses_on(r, self.settings):
            self.state = dict(self.state, review=core.slim_review(r), waiting="review")
            await self._wait_continue()
            self.state.pop("waiting", None)

    # ------------------------------------------------------------ 自分の番
    def set_peek(self, on: bool) -> None:
        self.peeking = on
        if on:
            self._peeked_turn = True

    async def _human_turn(self, legal: dict, coach) -> dict:
        """coach: コーチの答え（dict）か、それを待つ Future（early_prompt の時）。"""
        view = self.game.view
        self._peeked_turn = self.peeking
        reaction = None
        if self._after_reach is not None:
            queued, self._after_reach = self._after_reach, None
            reaction = core.reach_discard(queued, legal)
        if reaction is None:
            forced = core.forced_tsumogiri(view, legal)
            if forced is not None:
                await self._sleep(core.FORCED_DISCARD_DELAY * float(self.settings["speed"]))
                reaction = forced
        if reaction is None:
            reaction = await self._ask(legal, coach, view)
        coach_reply = await coach if isinstance(coach, asyncio.Future) else coach
        threshold = play_modes.judge_threshold(float(self.settings["threshold"]), self.play_mode)
        review = core.make_review(legal, coach_reply, reaction, threshold, view,
                                  len(self.game.events), self.names)
        core.mark_peeked(review, self._peeked_turn or self.peeking)
        if review is not None:
            self.reviews.append(review)
            self._pending_review = review
        return reaction

    async def _ask(self, legal: dict, coach, view) -> dict:
        prompt = core.build_prompt(legal, view)
        hint_task = None
        while True:
            pending = isinstance(coach, asyncio.Future) and not coach.done()
            hint_data = None if pending else core.hint_data(
                legal, coach.result() if isinstance(coach, asyncio.Future) else coach, self.settings)
            self.prompt_id += 1
            pid = self.prompt_id
            msg = core.prompt_msg(pid, prompt, hint_data)
            if pending:
                msg["hint_pending"] = True
                if hint_task is None:
                    hint_task = asyncio.ensure_future(self._send_hint_later(legal, coach))
            self.state = dict(self.state, phase="playing", prompt=msg)
            self.send(msg)
            try:
                ans = await self._wait_answer(pid)
            except BaseException:
                if hint_task is not None:
                    hint_task.cancel()
                raise
            self.state.pop("prompt", None)
            reaction, after_reach = core.resolve_action(legal, prompt, ans.get("action") or {})
            if reaction is not None:
                if after_reach is not None:
                    self._after_reach = after_reach
                return reaction
            self.send(dict(core.NOTICE_CANNOT))

    async def _send_hint_later(self, legal: dict, coach: asyncio.Future) -> None:
        """early_prompt: コーチの答えが出たら、今の問い（state の prompt）にヒントを足して送る。"""
        try:
            reply = await asyncio.shield(coach)
        except BaseException:
            return   # 失敗は採点の側（_human_turn の await）で出る
        hint = core.hint_data(legal, reply, self.settings)
        p = self.state.get("prompt")
        if not p:
            return   # もう打った
        self.state = dict(self.state, prompt=dict(p, hint=hint, hint_pending=False))
        self.send({"t": "hint", "id": p["id"], "hint": hint})

    async def _wait_answer(self, pid: int) -> dict:
        while True:
            msg = await self.answers.get()
            if msg.get("id") == pid:
                return msg

    # ------------------------------------------------------------ 牌譜と状態（PC 版の /api/...）
    async def api(self, path: str):
        """PC 版の /api/... と同じ JSON（見つからない時は {"error": "not found"}）。"""
        return (await self.api_response(path))[1]

    async def api_response(self, path: str) -> tuple[int, object]:
        """(HTTP の状態番号, JSON)。fetch の代わりに Response を作る時用。"""
        await self.open()
        parts = urlsplit(path)
        segs = [unquote(s) for s in parts.path.split("/") if s]
        query = parse_qs(parts.query)
        if segs == ["api", "status"]:
            return 200, core.status_body(self.state, self.screens, self.data_kind)
        if segs == ["api", "games"]:
            metas = await _maybe_await(self.store.list_games())
            return 200, core.sort_game_metas(list(metas))
        if segs == ["api", "trends"]:
            from .trends import analyze

            metas = core.sort_game_metas(list(await _maybe_await(self.store.list_games())))
            recs = []
            for m in metas[:core.TRENDS_READ]:
                rec = await self._load_record(str(m.get("id", "")))
                if rec is not None:
                    recs.append((m["id"], rec))
            return 200, analyze(recs, core.trends_mode(query.get("mode", ["all"])[-1]))
        if len(segs) == 3 and segs[:2] == ["api", "games"]:
            rec = await self._load_record(segs[2])
            if rec is None:
                return 404, {"error": "not found"}
            return 200, core.game_detail(segs[2], rec)
        if len(segs) == 5 and segs[:2] == ["api", "games"] and segs[3] == "kyoku":
            try:
                n = int(segs[4])
                reveal = int(query.get("reveal", ["0"])[-1])
            except ValueError:
                return 422, {"detail": "n と reveal は整数"}
            rec = await self._load_record(segs[2])
            body = None if rec is None else core.kyoku_steps(rec, n, reveal)
            if body is None:
                return 404, {"error": "not found"}
            return 200, body
        return 404, {"detail": "Not Found"}

    async def _load_record(self, game_id: str) -> dict | None:
        if not core.valid_game_id(game_id):
            return None
        return await _maybe_await(self.store.load_game(game_id))


# ---------------------------------------------------------------- 置き場所（store）
class MemoryStore:
    """メモリの中だけ（テスト用）。入れた物は JSON にして持つ（ファイルに書いて読み直すのと同じ形で返す）。

    ブラウザ用の store（IndexedDB）を作る時は、この 5 つを同じ形で（async でもよい）:
      load_settings() -> dict | None      保存した設定（無ければ None）
      save_settings(settings: dict)
      list_games() -> list[dict]          牌譜の一覧（make_meta の形。並びは何でもよい。WebSession が並べる）
      load_game(game_id) -> dict | None   牌譜 1 件（無ければ None）
      save_game(game_id, record, meta)    牌譜（record）と一覧用の中身（meta）を保存
    """

    data_kind = "test"

    def __init__(self) -> None:
        self._settings: str | None = None
        self._games: dict[str, str] = {}
        self._metas: dict[str, str] = {}

    def load_settings(self) -> dict | None:
        return None if self._settings is None else json.loads(self._settings)

    def save_settings(self, settings: dict) -> None:
        self._settings = json.dumps(settings, ensure_ascii=False)

    def list_games(self) -> list[dict]:
        return [json.loads(m) for m in self._metas.values()]

    def load_game(self, game_id: str) -> dict | None:
        s = self._games.get(game_id)
        return None if s is None else json.loads(s)

    def save_game(self, game_id: str, record: dict, meta: dict) -> None:
        self._games[game_id] = json.dumps(record, ensure_ascii=False)
        self._metas[game_id] = json.dumps(meta, ensure_ascii=False)


class DirStore:
    """フォルダに置く（PC で確かめる用）。中の形は PC 版と同じ: <root>\\settings.json と <root>\\games\\<id>.json・.mjson・.meta.json。
    利用者の config\\settings.json・logs\\games を指さないこと（確認用のフォルダを渡す）。"""

    def __init__(self, root: Path | str, data_kind: str = "test") -> None:
        self.root = Path(root)
        self.games_dir = self.root / "games"
        self.data_kind = data_kind

    def load_settings(self) -> dict | None:
        try:
            return json.loads((self.root / "settings.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save_settings(self, settings: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "settings.json").write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_games(self) -> list[dict]:
        return core.read_game_metas(self.games_dir)

    def load_game(self, game_id: str) -> dict | None:
        return core.read_record(self.games_dir, game_id)

    def save_game(self, game_id: str, record: dict, meta: dict) -> None:
        path = save_record(record, self.games_dir, stem=game_id)
        path.with_suffix(".meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
