"""スマホ単体版のワーカー（mobile/web/mjworker.js）の中で動く Python 側。WebSession に、ボット・置き場所・送り先をつなぐ。

JavaScript とは文字列（JSON）と数だけでやり取りする。JS のオブジェクトを Python に持たせない（JsProxy の漏れを作らない）。

JS 側の物（mjworker.js が registerJsModule("mjworker_js", …) で渡す。名前はそのまま）:
    post_msg(text)                   画面へ 1 通（PC 版で WebSocket から送っていた JSON の文字列）
    post_api(id, status, body)       /api/... の答え（body は JSON の文字列）
    post_fatal(text)                 例外を画面に出す
    bot_new(seat, role, bot) -> int  Miai の 1 席（mjmiai.js の sessionNew。重みは全員で 1 つ。bot はボット ID = 打ち方のモード）
    bot_react(id, event_json)        -> Promise<Mikiri の答えの JSON>（mjmiai.js の feed。with_outcome = 1）
    bot_free(id)
    bot_push(id, event_json)         答えを待たずに通知を渡す（その席が何もできない時。失敗は次の bot_react で分かる）
    store_get_settings() / store_put_settings(json) / store_list_games() / store_get_game(id) /
    store_put_game(id, record_json, meta_json)     IndexedDB（どれも Promise。無い時は ""）

JS から呼ぶ物: start(seed)（async。WebSession を作って hello を送る）・on_msg(text)・on_api(id, path)
"""
from __future__ import annotations

import asyncio
import json
import traceback

import mjworker_js as host  # noqa: I001  mjworker.js が registerJsModule で渡した物

from mjcoach import play_modes
from mjcoach.miai import MiaiSeat
from mjcoach.websession import WebSession

_loop: asyncio.AbstractEventLoop | None = None
_ws: WebSession | None = None
_inbox: asyncio.Queue | None = None


def _dumps(x) -> str:
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def _fatal(where: str) -> None:
    """今の例外の traceback の最後の数行を画面に出す。"""
    lines = traceback.format_exc().rstrip().splitlines()
    host.post_fatal(f"{where}\n" + "\n".join(lines[-12:]))


class JsBot:
    """WebSession の make_bot が返す物（async react(event) -> dict と close()）。

    Mikiri（JS 側）の答えを、PC 版と同じ MiaiSeat で Mortal のレビュー用モードと同じ形の返事に直す。
    合法手・シャンテン数は MiaiSeat の PlayerState（libriichi の代わり = mjcore.wasm）から取る。
    """

    def __init__(self, seat: int, role: str, play_mode: str = play_modes.DEFAULT) -> None:
        self.seat = seat
        self.role = role
        mode = play_modes.get(play_mode)
        self.mine = MiaiSeat(seat, mode["key"])   # pt の直し方もモードの重みで
        self.id: int | None = int(host.bot_new(seat, role, mode["bot"]))

    async def react(self, event: dict) -> dict:
        if self.id is None:
            raise RuntimeError(f"閉じたボット（席 {self.seat}）に通知を渡した")
        if not self.mine.observe(event):
            # 何もできない通知: Miai の局面だけ進め、答えは待たない（どのみち「何もしない」。答えは使わない）。
            # 待つのは、何かできる席（相手の打牌・鳴き、自分の手番のコーチ）だけになる
            host.bot_push(self.id, _dumps(event))
            return self.mine.reply(event, "{}")
        analysis = await host.bot_react(self.id, _dumps(event))
        return self.mine.reply(event, str(analysis))

    def close(self) -> None:
        i, self.id = self.id, None
        if i is not None:
            host.bot_free(i)


class IdbStore:
    """WebSession の store（設定と牌譜）。中身は IndexedDB に JSON の文字列で置く（mjworker.js）。"""

    data_kind = "user"

    async def load_settings(self) -> dict | None:
        s = await host.store_get_settings()
        return json.loads(s) if s else None

    async def save_settings(self, settings: dict) -> None:
        await host.store_put_settings(_dumps(settings))

    async def list_games(self) -> list[dict]:
        return json.loads(await host.store_list_games())

    async def load_game(self, game_id: str) -> dict | None:
        s = await host.store_get_game(game_id)
        return json.loads(s) if s else None

    async def save_game(self, game_id: str, record: dict, meta: dict) -> None:
        await host.store_put_game(game_id, _dumps(record), _dumps(meta))


def _send(msg: dict) -> None:
    host.post_msg(json.dumps(msg, ensure_ascii=False))   # その場で文字列にする（後で書き換わっても届いた物は変わらない）


async def start(seed: int | None) -> None:
    """WebSession を作り、設定を読み、hello を送る（PC 版で画面がつながった時と同じ）。"""
    global _loop, _ws, _inbox
    _loop = asyncio.get_running_loop()
    _inbox = asyncio.Queue()
    _ws = WebSession(send=_send, make_bot=JsBot, store=IdbStore(), seed=seed, early_prompt=True)
    await _ws.open()
    _send(_ws.hello())
    _loop.create_task(_pump())


def on_msg(text: str) -> None:
    """画面からの命令（PC 版で WebSocket に来ていた JSON の文字列）。届いた順に 1 つずつ handle する。"""
    _inbox.put_nowait(str(text))


def on_api(req_id, path) -> None:
    """/api/... の問い合わせ。答えは post_api で返す（PC 版の fetch と同じ中身）。"""
    _loop.create_task(_api(int(req_id), str(path)))


async def _pump() -> None:
    while True:
        text = await _inbox.get()
        try:
            msg = json.loads(text)
        except ValueError:
            host.post_fatal(f"画面からの命令が JSON でない: {text[:200]}")
            continue
        try:
            await _ws.handle(msg)   # 中の例外は WebSession が記録する（標準エラー → mjworker.js が画面に出す）
        except Exception:
            _fatal("画面からの命令を処理できない")


async def _api(req_id: int, path: str) -> None:
    try:
        status, body = await _ws.api_response(path)
    except Exception:
        host.post_api(req_id, 500, _dumps({"error": "internal error"}))
        _fatal(f"{path} を処理できない")
        return
    host.post_api(req_id, status, _dumps(body))
