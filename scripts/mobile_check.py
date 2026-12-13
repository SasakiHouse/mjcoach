"""スマホ単体版（dist\\mobile。scripts\\build_mobile.py が作る）を、本物のブラウザで確かめる。

使い方（プロジェクトのフォルダで。PowerShell なら先に . .\\scripts\\env.ps1）:
  python scripts\\build_mobile.py
  python scripts\\mobile_check.py              # 全部（約 5〜8 分）
  オプション: --port 8790（8790〜8799。既定は空いている所）--headed（窓を出す）--tap-seed 2468 --skip-compare

やること:
  dist\\mobile を 127.0.0.1 だけに配る小さなサーバーをこの中で起こす（python -m http.server と同じ物。
  特別なヘッダーは付けない）。窓なしの Edge で、スマホの横向きの大きさ（874×402、指で触る画面）で開く。
  (a) 読み込みが終わって「対局を始める」が押せるようになるまでの時間と内訳（済むまで押せないことも見る）
  (b) 指のタップだけで半荘 1 回を最後まで（手牌は 1 回目で選ぶ・2 回目で切る、鳴き・リーチ・和了・悪手の OK・
      局の結果の「次へ」・最後の結果）。ブラウザのエラー 0
  (c) PC 版と同じ結果になるか: 同じ種・同じ打ち方（いつもコーチの推奨どおり＝follow／いつもツモ切り＝tsumogiri）で、
      ブラウザの中の版の牌譜（IndexedDB）と、PC の WebSession＋本物の Mortal（PyTorch の子プロセス）の牌譜を比べる。
      画面に送った文の列も比べる。評価値は 1e-3 までの差は同じと見る。ずれたら最初にずれた所と中身を出す
  (d) 牌譜の一覧に出る・見直しの画面が開いて局面を送れる・読み込み直しても設定と牌譜が残る・途中でやめる／やり直す
  (e) 速さ（この PC）: 相手の 1 手、自分の番が来るまで、悪手の指摘が出るまで
全部通れば終了コード 0。結果は _cache\\mobile-check\\result_<時刻>.json、画像は _cache\\shots\\mobile\\。
PC 側の設定と牌譜は _cache\\mobile-check\\pc-data（利用者の config\\settings.json・logs\\games は使わない）。
"""
from __future__ import annotations

import argparse
import asyncio
import functools
import http.server
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import urllib.parse
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
DIST = PROJ / "dist" / "mobile"
CHECK = PROJ / "_cache" / "mobile-check"
PC_DATA = CHECK / "pc-data"
SHOTS = PROJ / "_cache" / "shots" / "mobile"
W, H = 874, 402

# 一時ファイル（playwright の使い捨てのプロファイルなど）はプロジェクトの _cache の中へ
(PROJ / "_cache" / "tmp").mkdir(parents=True, exist_ok=True)
os.environ["TEMP"] = os.environ["TMP"] = str(PROJ / "_cache" / "tmp")
# mjcoach を読み込む前に、PC 版の設定と牌譜の置き場所を確認用のフォルダへ向ける
os.environ["MJCOACH_DATA"] = str(PC_DATA)
sys.path[:0] = [str(PROJ), str(PROJ / "scripts")]
import mjcoach  # noqa: E402,F401  （ここで置き場所が決まる）

# (c) の打ち方と設定
COMPARE = {
    "follow": {"seed": 1101, "settings": {"speed": 0, "hint": True, "mode": "instant", "pause_on_bad": True,
                                          "seat": "random", "threshold": 2.0}},
    "tsumogiri": {"seed": 3303, "settings": {"speed": 0, "hint": False, "mode": "instant", "pause_on_bad": True,
                                             "seat": "random", "threshold": 2.0}},
}
FLOAT_TOL = 1e-3
IGNORE_KEYS = {"started_at", "seconds", "eval_time_ns"}
_STEM = re.compile(r"\d{8}-\d{6}_")
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")


# ---------------------------------------------------------------- 自分の打ち方
class TsumogiriPlayer:
    """いつもツモ切り（鳴かない・和了らない・リーチしない）。悪手の OK と局の結果は続ける。"""

    def respond(self, m: dict) -> list[dict]:
        t = m["t"]
        if t == "prompt":
            lg = m["legal"]
            if lg["discards"]:
                pai = lg["tsumo_pai"] if lg["tsumo_pai"] in lg["discards"] else lg["discards"][-1]
                a = {"kind": "dahai", "pai": pai, "tsumogiri": pai == lg["tsumo_pai"]}
            else:
                a = {"kind": "pass"}
            return [{"cmd": "act", "id": m["id"], "action": a}]
        if t == "review" and m["review"]["bad"]:
            return [{"cmd": "continue"}]
        if t == "kyoku_end":
            return [{"cmd": "continue"}]
        return []


def make_player(policy: str, seed: int):
    if policy == "tsumogiri":
        return TsumogiriPlayer()
    from websession_check import Player   # follow = ヒントの最善手（scripts\websession_check.py と同じ）
    return Player(policy, seed)


# ---------------------------------------------------------------- 比べる
def norm_str(s: str) -> str:
    return _ISO.sub("<iso>", _STEM.sub("<time>_", s))


class Diff:
    def __init__(self) -> None:
        self.floats = 0
        self.max_float = 0.0

    def first(self, a, b, path: str = ""):
        """最初にずれた所 (場所, PC, ブラウザ)。同じなら None。浮動小数は FLOAT_TOL まで同じと見る。"""
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(set(a) | set(b), key=str):
                if k in IGNORE_KEYS:
                    continue
                if k not in a or k not in b:
                    return f"{path}.{k}", a.get(k, "(無い)"), b.get(k, "(無い)")
                d = self.first(a[k], b[k], f"{path}.{k}")
                if d:
                    return d
            return None
        if isinstance(a, list) and isinstance(b, list):
            for i, (x, y) in enumerate(zip(a, b)):
                d = self.first(x, y, f"{path}[{i}]")
                if d:
                    return d
            if len(a) != len(b):
                return f"{path}（長さ）", len(a), len(b)
            return None
        num = (int, float)
        if isinstance(a, num) and isinstance(b, num) and not isinstance(a, bool) and not isinstance(b, bool) \
                and (isinstance(a, float) or isinstance(b, float)):
            self.floats += 1
            d = abs(a - b)
            self.max_float = max(self.max_float, d)
            return None if d <= FLOAT_TOL + 1e-9 else (path, a, b)
        if isinstance(a, str) and isinstance(b, str):
            return None if norm_str(a) == norm_str(b) else (path, a, b)
        return None if a == b and type(a) is type(b) else (path, a, b)


def short(x, n: int = 600) -> str:
    s = json.dumps(x, ensure_ascii=False) if not isinstance(x, str) else x
    return s if len(s) <= n else s[:n] + "…"


# ---------------------------------------------------------------- PC 側（WebSession＋本物の Mortal）
async def pc_game(policy: str, seed: int, settings: dict) -> dict:
    from mjcoach.websession import DirStore, WebSession
    from websession_check import ProcBot

    log: list[dict] = []
    q: asyncio.Queue = asyncio.Queue()

    def send(msg: dict) -> None:
        m = json.loads(json.dumps(msg, ensure_ascii=False))
        log.append(m)
        q.put_nowait(m)

    async def no_sleep(sec: float) -> None:
        await asyncio.sleep(0)

    store = DirStore(PC_DATA / policy)
    ws = WebSession(send=send, make_bot=ProcBot, store=store, sleep=no_sleep, seed=seed)
    await ws.open()
    player = make_player(policy, seed)
    await ws.handle({"cmd": "settings", "patch": settings})
    await ws.handle({"cmd": "new_game"})
    while True:
        m = await asyncio.wait_for(q.get(), 600)
        if m["t"] in ("game_end", "error"):
            break
        for c in player.respond(m):
            await ws.handle(c)
    await ws.close()
    end = log[-1]
    if end["t"] != "game_end":
        raise RuntimeError(f"PC 側の半荘が終わらない: {short(end)}")
    record = store.load_game(end["id"])
    return {"log": log, "record": record}


def run_pc_side() -> dict:
    if PC_DATA.exists():
        shutil.rmtree(PC_DATA)
    out = {}
    for policy, g in COMPARE.items():
        t0 = time.time()
        r = asyncio.run(pc_game(policy, g["seed"], g["settings"]))
        r["seconds"] = round(time.time() - t0, 1)
        out[policy] = r
        print(f"  PC 側 {policy}（種 {g['seed']}）: 半荘 1 回 {r['seconds']} 秒、文 {len(r['log'])} 個、"
              f"局 {len(r['record']['kyokus'])}・判断 {len(r['record']['decisions'])}", flush=True)
    return out


# ---------------------------------------------------------------- 配るサーバー（python -m http.server と同じ物）
# 環境変数 MJ_CHECK_PREFIX=mjcoach で、http://127.0.0.1:PORT/mjcoach/ の下で配る（GitHub Pages のように、サイトの
# 一番上ではなくサブフォルダーの下に置いた時も動くかの確認）。その時、フォルダーの外への要求は 404 にする
# （「/sw.js」のように一番上から書いた URL が残っていれば、ここで失敗として数に出る）。
PREFIX = os.environ.get("MJ_CHECK_PREFIX", "").strip("/")


class Server:
    def __init__(self, port: int | None) -> None:
        self.requests: list[tuple[str, int]] = []
        reqs = self.requests

        class Handler(http.server.SimpleHTTPRequestHandler):
            def translate_path(self, path):  # noqa: ANN001
                if PREFIX:
                    pre = "/" + PREFIX
                    if path == pre or path.startswith((pre + "/", pre + "?")):
                        path = path[len(pre):] or "/"
                    else:
                        return str(DIST / "__outside_the_prefix__")   # 無いファイル → 404
                return super().translate_path(path)

            def log_request(self, code="-", size="-"):  # noqa: ANN001
                path = urllib.parse.unquote(self.path.split("?")[0])   # 日本語の名前は %XX の形で届く
                if PREFIX and path.startswith("/" + PREFIX + "/"):
                    path = path[len(PREFIX) + 1:]                      # 記録はフォルダーの中の名前（/sw.js など）でそろえる
                try:
                    reqs.append((path, int(code)))
                except (TypeError, ValueError):
                    reqs.append((path, 0))

            def log_message(self, fmt, *args):  # noqa: ANN001
                pass

        self.port = port or self._free_port()
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port),
                                                     functools.partial(Handler, directory=str(DIST)))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @staticmethod
    def _free_port() -> int:
        for p in range(8790, 8800):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", p)) != 0:
                    return p
        raise SystemExit("8790〜8799 が全部使われている")

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)


# ---------------------------------------------------------------- ページの中を読む
STATE_JS = """() => {
  const q = s => document.querySelector(s);
  const hand = [...document.querySelectorAll('#myseat .hand .tile')];
  const r = e => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; };
  const p = live.prompt;
  return {
    can: hand.map((t, i) => t.classList.contains('can') ? i : -1).filter(i => i >= 0),
    hintIdx: hand.findIndex(t => t.classList.contains('hint')),
    sel: hand.findIndex(t => t.classList.contains('sel')),
    n: hand.length,
    actions: [...document.querySelectorAll('#actions button')].map(b => ({ text: b.textContent, rect: r(b) })),
    ok: !!q('#btn-review-ok'),
    sideOpen: document.documentElement.classList.contains('side-open'),
    modal: !q('#modal').hidden,
    phase: live.phase,
    prompt: !!p,
    pid: p ? p.id : null,
    hint: p && p.hint ? p.hint.best.kind : null,
    riichi: riichiMode,
    hora: p ? p.legal.hora : null,
  };
}"""

HOOK_JS = """() => {
  if (window.__mj) return;
  const rec = { msgs: [], sent: [] };
  window.__mj = rec;
  const origOn = window.onMessage, origSend = window.send;
  window.onMessage = (m) => { rec.msgs.push({ at: performance.now(), m }); return origOn(m); };
  window.send = (obj) => { rec.sent.push({ at: performance.now(), obj }); return origSend(obj); };
}"""

IDB_GET_JS = """async (id) => {
  const db = await new Promise((res, rej) => { const r = indexedDB.open('mjcoach'); r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
  try {
    return await new Promise((res, rej) => {
      const r = db.transaction(['games'], 'readonly').objectStore('games').get(id);
      r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
    });
  } finally { db.close(); }
}"""


class Browser:
    def __init__(self, pw, port: int, headed: bool) -> None:
        self.base = f"http://127.0.0.1:{port}/" + (PREFIX + "/" if PREFIX else "")
        self.errors: list[str] = []
        self.b = pw.chromium.launch(channel="msedge", headless=not headed)
        self.ctx = self.b.new_context(viewport={"width": W, "height": H}, device_scale_factor=3, is_mobile=True,
                                      has_touch=True)

    def new_page(self, label: str):
        page = self.ctx.new_page()
        page.on("console", lambda m: self.errors.append(f"[{label}] console.{m.type}: {m.text}")
                if m.type == "error" else None)
        page.on("pageerror", lambda e: self.errors.append(f"[{label}] pageerror: {e}"))

        def on_dialog(d) -> None:  # noqa: ANN001
            self.errors.append(f"[{label}] dialog: {d.message}")
            d.dismiss()
        page.on("dialog", on_dialog)
        return page

    def wait_ready(self, page, timeout: float = 180.0) -> tuple[float, list[str]]:
        """「準備完了」になるまで待つ。戻り値: (秒, 途中に出た #conn の文)"""
        t0 = time.time()
        seen: list[str] = []
        while time.time() - t0 < timeout:
            c = page.evaluate("document.querySelector('#conn').textContent")
            if not seen or seen[-1] != c:
                seen.append(c)
            if c == "準備完了":
                return time.time() - t0, seen
            if "失敗" in c:
                raise RuntimeError("読み込みに失敗: " + page.evaluate("document.querySelector('#start-note').textContent"))
            page.wait_for_timeout(50)
        raise RuntimeError(f"{timeout} 秒たっても準備完了にならない（{seen[-3:]}）")

    def close(self) -> None:
        self.b.close()


def stats_of(page) -> dict:
    return page.evaluate("apiGet('/local/stats')")


# ---------------------------------------------------------------- (b) 指のタップだけで半荘 1 回
TAP_NEED = ["discard", "reach", "hora", "call", "bad_ok", "kyoku_next", "final_result"]
TAP_MAX_GAMES = 3      # 1 回の半荘で出なかった場面（和了・鳴きは牌山しだい）があれば、「新しい対局」から続けて 3 回まで


def tap_missing(seen: dict[str, int]) -> list[str]:
    calls = sum(v for k, v in seen.items() if k.startswith("call:"))
    return [k for k in TAP_NEED if not (calls if k == "call" else seen.get(k))]


def tap_game(br: Browser, page, problems: list[str]) -> dict:
    seen: dict[str, int] = {}

    def count(k: str) -> None:
        seen[k] = seen.get(k, 0) + 1

    def shot(key: str) -> None:
        count("shot:" + key)
        if seen["shot:" + key] <= 2:
            page.screenshot(path=str(SHOTS / f"tap_{key}_{seen['shot:' + key]}.png"))

    page.evaluate("send({ cmd: 'settings', patch: { speed: 0, hint: true, mode: 'instant', pause_on_bad: true, threshold: 2.0 } })")
    page.wait_for_timeout(300)
    shot("start")
    page.tap("#btn-start")
    n_turn = 0
    stuck = {"pid": None, "n": 0}
    t0 = time.time()
    idle = 0
    while time.time() - t0 < 1200:
        page.wait_for_timeout(60)
        st = page.evaluate(STATE_JS)
        if st["modal"]:
            page.wait_for_timeout(250)
            if st["phase"] == "game_end":
                count("final_result")
                shot("game_end")
                if tap_missing(seen) and seen["final_result"] < TAP_MAX_GAMES:
                    page.locator("#modal-box .foot button", has_text="新しい対局").tap()   # 足りない場面があるので続ける
                    count("again")
                    page.wait_for_timeout(300)
                    continue
                break
            btn = page.locator("#modal-box .foot button").last
            bb = btn.bounding_box()
            if not bb or bb["y"] < 0 or bb["y"] + bb["height"] > H:
                problems.append(f"結果の窓の「次へ」が画面の外: {bb}")
            shot("kyoku_end")
            btn.tap()
            count("kyoku_next")
            idle = 0
            continue
        if st["ok"]:
            page.wait_for_timeout(300)
            st = page.evaluate(STATE_JS)
            shot("bad")
            if st["sideOpen"] and seen.get("bad_ok", 0) % 2 == 1:
                page.tap("#side-close")       # 自分で閉じて、右下の OK で続ける
                page.wait_for_timeout(300)
                page.tap("#mini-ok")
                count("bad_ok_mini")
            elif st["sideOpen"]:
                page.tap("#btn-review-ok")
            else:
                problems.append("悪手で止まったのに引き出しが開いていない")
                page.tap("#mini-ok")
            count("bad_ok")
            page.wait_for_timeout(300)
            idle = 0
            continue
        if not st["prompt"]:
            idle += 1
            if idle > 2000:
                problems.append("自分の番が来ないまま止まった")
                break
            continue
        idle = 0
        if stuck["pid"] == st["pid"]:
            stuck["n"] += 1
            if stuck["n"] > 40:
                problems.append(f"同じ問い（id {st['pid']}）から進まない: {st}")
                break
        else:
            stuck = {"pid": st["pid"], "n": 0}
        n_turn += 1
        # 悪手の OK を 4 回見るまでは 4 回に 1 回わざと別の手。その後はコーチの推奨どおり（和了まで行きやすく）
        follow = n_turn % 4 != 0 or seen.get("bad_ok", 0) >= 4
        texts = [a["text"] for a in st["actions"]]
        buttons = page.locator("#actions button")

        def tap_button(prefix: str) -> bool:
            for i, t in enumerate(texts):
                if t.startswith(prefix):
                    buttons.nth(i).tap()
                    return True
            return False

        if st["hora"]:
            shot("hora")
            if tap_button("ツモ") or tap_button("ロン"):
                count("hora")
                continue
        if st["riichi"] and st["can"]:
            # リーチの宣言の後: 切れる牌（リーチできる牌）を選んで切る
            discard_by_taps(page, st["can"][0], problems, n_turn)
            count("reach_discard")
            continue
        if "リーチ" in texts and ((follow and st["hint"] == "reach") or not seen.get("reach")):
            # 推奨どおりのリーチ。まだ一度もリーチしていなければ推奨に関係なく（リーチのボタンを確かめる）
            shot("reach")
            tap_button("リーチ")
            count("reach")
            continue
        if st["can"]:
            if follow and st["hint"] == "kan" and tap_button("カン"):
                count("call:kan")
                continue
            if follow and st["hint"] == "ryukyoku" and tap_button("九種九牌"):
                count("ryukyoku")
                continue
            if follow and st["hint"] == "dahai" and st["hintIdx"] in st["can"]:
                target = st["hintIdx"]
            else:
                others = [i for i in st["can"] if i != st["hintIdx"]] or st["can"]
                target = others[n_turn % len(others)]
            other = st["can"][(n_turn + 1) % len(st["can"])]
            if other != target and n_turn % 5 == 0:
                # 1 回目は別の牌を選び、選び直してから切る（選び直しができるか）
                page.locator("#myseat .hand .tile").nth(other).tap()
                page.wait_for_timeout(60)
                s1 = page.evaluate(STATE_JS)
                if s1["sel"] != other or not s1["prompt"]:
                    problems.append(f"{n_turn}: 1 回目のタップで選ばれていない／切られた")
                count("reselect")
            discard_by_taps(page, target, problems, n_turn)
            count("discard")
            continue
        # 鳴くか聞かれている
        if texts:
            shot("call")
            count("call_prompt")
            if follow and st["hint"] in ("chi", "pon", "kan"):
                if tap_button({"chi": "チー", "pon": "ポン", "kan": "カン"}[st["hint"]]):
                    count("call:" + st["hint"])
                    continue
            if not any(k.startswith("call:") for k in seen) and seen["call_prompt"] % 3 == 0:
                # まだ一度も鳴いていなければ、3 回に 1 回は推奨に関係なく鳴く（鳴きのボタンを確かめる）
                kinds = {"チー": "chi", "ポン": "pon", "カン": "kan"}
                pick = next((t for t in texts if t[:2] in kinds), None)
                if pick and tap_button(pick):
                    count("call:" + kinds[pick[:2]] + ":forced")
                    continue
            if tap_button("パス"):
                count("pass")
                continue
            buttons.last.tap()
            count("call:other")
    else:
        problems.append("20 分で半荘が終わらなかった")
    seen["turns"] = n_turn
    seen["seconds"] = round(time.time() - t0, 1)
    return seen


def discard_by_taps(page, idx: int, problems: list[str], n_turn: int) -> None:
    tiles = page.locator("#myseat .hand .tile")
    before = page.evaluate(STATE_JS)
    tiles.nth(idx).tap()                      # 1 回目: 選ぶだけ
    page.wait_for_timeout(60)
    s2 = page.evaluate(STATE_JS)
    if s2["sel"] != idx or not s2["prompt"]:
        problems.append(f"{n_turn}: 1 回目のタップで選ばれていない／切られた (sel={s2['sel']}, want={idx})")
        return
    tiles.nth(idx).tap()                      # 2 回目: 切る
    page.wait_for_timeout(80)
    s3 = page.evaluate(STATE_JS)
    if s3["prompt"] and s3["pid"] == before["pid"]:
        problems.append(f"{n_turn}: 2 回目のタップで切られていない")


# ---------------------------------------------------------------- (c) ブラウザの中で、同じ打ち方で半荘 1 回
def browser_game(br: Browser, policy: str, seed: int, settings: dict) -> dict:
    page = br.new_page(f"c:{policy}")
    page.goto(f"{br.base}?seed={seed}")
    br.wait_ready(page)
    page.evaluate(HOOK_JS)
    player = make_player(policy, seed)
    page.evaluate("(p) => send({ cmd: 'settings', patch: p })", settings)
    page.evaluate("send({ cmd: 'new_game' })")
    k = 0
    msgs: list[dict] = []
    t0 = time.time()
    end = None
    while end is None:
        if time.time() - t0 > 900:
            raise RuntimeError(f"{policy}: 15 分で半荘が終わらない（最後 {short(msgs[-1] if msgs else None, 200)}）")
        new = page.evaluate("(k) => window.__mj.msgs.slice(k)", k)
        if not new:
            page.wait_for_timeout(8)
            continue
        k += len(new)
        for item in new:
            m = item["m"]
            msgs.append(item)
            if m["t"] in ("game_end", "error"):
                end = m
                break
            for c in player.respond(m):
                page.evaluate("(c) => send(c)", c)
    seconds = time.time() - t0
    sent = page.evaluate("window.__mj.sent")
    if end["t"] != "game_end":
        raise RuntimeError(f"{policy}: 対局が止まった: {short(end)}")
    rec_text = page.evaluate(IDB_GET_JS, end["id"])
    stats = stats_of(page)
    page.close()
    return {"msgs": msgs, "sent": sent, "record": json.loads(rec_text) if rec_text else None, "id": end["id"],
            "seconds": round(seconds, 1), "stats": stats}


def compare_game(policy: str, pc: dict, web: dict) -> dict:
    d = Diff()
    rec_pc, rec_web = pc["record"], web["record"]
    out = {"policy": policy, "decisions": len(rec_pc["decisions"]), "events": len(rec_pc["events"]),
           "kyokus": len(rec_pc["kyokus"]), "coach": len(rec_pc.get("coach") or []), "mismatches": []}
    if rec_web is None:
        out["mismatches"].append("ブラウザの牌譜が IndexedDB に無い")
        return out
    for key in ("events", "kyokus", "final_scores", "decisions", "coach", "names", "human_seat", "seed", "ranks",
                "settings", "stats"):
        diff = d.first(rec_pc.get(key), rec_web.get(key), key)
        if diff:
            out["mismatches"].append(f"牌譜の {diff[0]}: PC {short(diff[1])} / ブラウザ {short(diff[2])}")
    rest = d.first({k: v for k, v in rec_pc.items() if k not in ("events", "kyokus", "decisions", "coach")},
                   {k: v for k, v in rec_web.items() if k not in ("events", "kyokus", "decisions", "coach")}, "record")
    if rest and not out["mismatches"]:
        out["mismatches"].append(f"牌譜の {rest[0]}: PC {short(rest[1])} / ブラウザ {short(rest[2])}")
    # 画面に送った文の列（ブラウザは設定の返事から。hello は数えない）
    web_log = [x["m"] for x in web["msgs"]]
    diff = d.first(pc["log"], web_log, "文")
    if diff:
        out["mismatches"].append(f"画面に送った文 {diff[0]}: PC {short(diff[1])} / ブラウザ {short(diff[2])}")
    out["messages"] = len(pc["log"])
    out["floats"] = d.floats
    out["max_float_diff"] = d.max_float
    # 推奨の手と自分の手（コーチの評価）が同じか、数だけ数える
    co_pc, co_web = rec_pc.get("coach") or [], rec_web.get("coach") or []
    out["coach_same_actual_best"] = sum(1 for a, b in zip(co_pc, co_web)
                                        if a["actual"]["label"] == b["actual"]["label"]
                                        and a["best"]["label"] == b["best"]["label"])
    out["final_scores"] = rec_web["final_scores"]
    return out


# ---------------------------------------------------------------- (e) 速さ
def pct(a: list[float]) -> dict | None:
    if not a:
        return None
    b = sorted(a)
    q = lambda p: round(b[min(len(b) - 1, int(p * len(b)))], 1)  # noqa: E731
    return {"n": len(b), "median": q(0.5), "p90": q(0.9), "max": round(b[-1], 1), "mean": round(sum(b) / len(b), 1)}


def timings(web: dict) -> dict:
    msgs = web["msgs"]
    human = next((x["m"]["human"] for x in msgs if x["m"]["t"] == "starting"), None)
    opp_move, after_opp, my_turn, bad_review, any_review = [], [], [], [], []
    last_snap = None
    prev = None
    sends = sorted(web["sent"], key=lambda s: s["at"])
    for x in msgs:
        m = x["m"]
        if m["t"] == "snapshot":
            ev = m.get("ev") or {}
            if prev and prev["m"]["t"] == "snapshot":
                pev = prev["m"].get("ev") or {}
                if (ev.get("type") == "dahai" and pev.get("type") == "tsumo" and ev.get("actor") == pev.get("actor")
                        and ev.get("actor") != human):
                    opp_move.append(x["at"] - prev["at"])
                if pev.get("type") == "dahai" and pev.get("actor") != human:
                    after_opp.append(x["at"] - prev["at"])
            last_snap = x
        elif m["t"] == "prompt" and last_snap is not None:
            my_turn.append(x["at"] - last_snap["at"])
        elif m["t"] == "review":
            acts = [s for s in sends if s["obj"].get("cmd") == "act" and s["at"] <= x["at"]]
            if acts:
                dt = x["at"] - acts[-1]["at"]
                any_review.append(dt)
                if m["review"]["bad"]:
                    bad_review.append(dt)
        prev = x
    return {"opp_tsumo_to_dahai_ms": pct(opp_move), "after_opp_dahai_ms": pct(after_opp),
            "until_my_turn_ms": pct(my_turn), "until_bad_review_ms": pct(bad_review),
            "until_any_review_ms": pct(any_review)}


# ---------------------------------------------------------------- (d) 牌譜の一覧・見直し・読み込み直し・途中でやめる
def check_viewer(br: Browser, page, problems: list[str]) -> dict:
    out: dict = {}
    # 最後の結果の窓の「牌譜で見直す」
    page.locator("#modal-box .foot button").first.tap()
    page.wait_for_function("!document.querySelector('#viewer').hidden && document.querySelector('#v-pos').textContent.includes('/')",
                           timeout=20000)
    page.wait_for_timeout(400)
    pos0 = page.evaluate("document.querySelector('#v-pos').textContent")
    page.screenshot(path=str(SHOTS / "view_open.png"))
    if not page.evaluate("document.documentElement.classList.contains('side-open')"):
        problems.append("牌譜で見直す: 引き出しが開いていない")
    page.tap("#v-next")
    page.wait_for_timeout(200)
    page.tap("#v-next")
    page.wait_for_timeout(200)
    pos1 = page.evaluate("document.querySelector('#v-pos').textContent")
    # 引き出しを閉じて、右下のボタン（#mini-nav の ▶）で送る
    page.tap("#side-close")
    page.wait_for_timeout(400)
    page.locator("#mini-nav button", has_text="▶").tap()
    page.wait_for_timeout(250)
    pos2 = page.evaluate("document.querySelector('#v-pos').textContent")
    page.screenshot(path=str(SHOTS / "view_step.png"))
    out["view_pos"] = [pos0, pos1, pos2]
    n = lambda s: int(s.split("/")[0])  # noqa: E731
    if not (pos0.startswith("1 /") and n(pos1) == 3 and n(pos2) == 4):
        problems.append(f"見直しで局面を送れない: {out['view_pos']}")
    # 一覧
    page.locator("#mini-coach .more").tap()
    page.wait_for_timeout(300)
    page.tap("#v-back")
    page.wait_for_timeout(500)
    out["list_items"] = page.evaluate("document.querySelectorAll('#games-list .game-item').length")
    if out["list_items"] < 1:
        problems.append("牌譜の一覧に出ていない")
    page.tap("#side-close")
    return out


def check_reload(br: Browser, page, problems: list[str]) -> dict:
    out: dict = {}
    games_before = page.evaluate("apiGet('/api/games')")
    page.evaluate("send({ cmd: 'settings', patch: { threshold: 1.35, mode: 'after', hint: false } })")
    page.wait_for_function("settings && settings.threshold === 1.35", timeout=10000)
    page.wait_for_timeout(300)
    t0 = time.time()
    page.reload()
    sec, _ = br.wait_ready(page)
    out["reload_seconds"] = round(time.time() - t0, 2)
    out["reload_stats"] = stats_of(page)["load"]
    s = page.evaluate("({ th: settings.threshold, mode: settings.mode, hint: settings.hint, "
                      "form: document.querySelector('#set-threshold').value })")
    games_after = page.evaluate("apiGet('/api/games')")
    out["settings_after_reload"] = s
    out["games_before"] = len(games_before)
    out["games_after"] = len(games_after)
    if not (s["th"] == 1.35 and s["mode"] == "after" and s["hint"] is False and s["form"] == "1.35"):
        problems.append(f"読み込み直したら設定が戻らない: {s}")
    if [g["id"] for g in games_before] != [g["id"] for g in games_after] or not games_after:
        problems.append(f"読み込み直したら牌譜の一覧が変わった: {len(games_before)} → {len(games_after)}")
    # 設定を戻す（次の確かめに残さない）
    page.evaluate("send({ cmd: 'settings', patch: { threshold: 2.0, mode: 'instant' } })")
    return out


def check_stop_restart(br: Browser, problems: list[str]) -> dict:
    """対局の途中でやめる・やり直す（相手が考えている最中も）。止まらない・エラーが出ないこと。"""
    page = br.new_page("d:stop")
    page.goto(br.base + "?seed=777")
    br.wait_ready(page)
    page.evaluate(HOOK_JS)
    page.evaluate("send({ cmd: 'settings', patch: { speed: 0, hint: false, seat: 2 } })")
    kinds = lambda: page.evaluate("window.__mj.msgs.map(x => x.m.t)")  # noqa: E731

    def wait_for(pred, what: str, timeout: float = 60.0) -> None:
        t0 = time.time()
        while time.time() - t0 < timeout:
            if pred(kinds()):
                return
            page.wait_for_timeout(20)
        raise RuntimeError(f"途中でやめる確かめ: {what} が来ない")

    page.evaluate("send({ cmd: 'new_game' })")
    wait_for(lambda k: "prompt" in k, "最初の問い")
    page.evaluate("send({ cmd: 'stop' })")
    wait_for(lambda k: "stopped" in k, "stopped")
    n0 = len(kinds())
    # やり直し: 相手（席 2 以外）が考えている最中に new_game を 2 回
    page.evaluate("send({ cmd: 'new_game' })")
    wait_for(lambda k: k[n0:].count("snapshot") >= 3, "やり直した対局の通知")
    page.evaluate("send({ cmd: 'new_game' })")
    n1 = len(kinds())
    wait_for(lambda k: "starting" in k[n1:] and "prompt" in k[n1:], "2 回目のやり直しの問い")
    page.evaluate("send({ cmd: 'stop' })")
    wait_for(lambda k: k[-1] == "stopped", "最後の stopped")
    page.wait_for_timeout(1500)
    k = kinds()
    last_stop = len(k) - 1 - k[::-1].index("stopped")
    stats = stats_of(page)
    page.close()
    out = {"messages": len(k), "after_stop": len(k) - 1 - last_stop, "starting": k.count("starting"),
           "stopped": k.count("stopped"), "errors": k.count("error")}
    if out["errors"] or out["after_stop"]:
        problems.append(f"途中でやめる・やり直すで問題: {out}")
    out["bots"] = {r: s["calls"] for r, s in (stats.get("bots") or {}).items()}
    return out


# ---------------------------------------------------------------- 全体
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--tap-seed", type=int, default=2468)
    ap.add_argument("--skip-compare", action="store_true")
    a = ap.parse_args()
    if a.port is not None and not 8790 <= a.port <= 8799:
        raise SystemExit("--port は 8790〜8799")
    if not (DIST / "index.html").exists():
        raise SystemExit("dist\\mobile がありません。先に python scripts\\build_mobile.py")
    SHOTS.mkdir(parents=True, exist_ok=True)
    CHECK.mkdir(parents=True, exist_ok=True)
    result: dict = {}
    problems: list[str] = []
    t_all = time.time()

    pc = None
    if not a.skip_compare:
        print("(c) の準備: PC の WebSession＋本物の Mortal で、同じ種・同じ打ち方の半荘を作る", flush=True)
        pc = run_pc_side()

    from playwright.sync_api import sync_playwright

    srv = Server(a.port)
    print(f"配るサーバー: http://127.0.0.1:{srv.port}/（dist\\mobile、この中のスレッド）", flush=True)
    try:
        with sync_playwright() as pw:
            br = Browser(pw, srv.port, a.headed)
            try:
                # (a) 読み込み
                page = br.new_page("a+b")
                t0 = time.time()
                page.goto(f"{br.base}?seed={a.tap_seed}")
                disabled_early = page.evaluate("document.querySelector('#btn-start').disabled")
                sec, seen = br.wait_ready(page)
                st = stats_of(page)
                load = {"seconds_to_ready": round(time.time() - t0, 2), "start_disabled_before_ready": disabled_early,
                        "start_enabled_after": not page.evaluate("document.querySelector('#btn-start').disabled"),
                        "conn_texts": seen, "worker": st["load"], "info": st["info"]}
                result["a"] = load
                if not disabled_early or not load["start_enabled_after"]:
                    problems.append(f"(a) 準備の前後で「対局を始める」の押せる・押せないが違う: {load}")
                if not any("MB" in s for s in seen):
                    problems.append(f"(a) 読み込みの進み具合が出ていない: {seen}")
                print(f"(a) 読み込み {load['seconds_to_ready']} 秒（ワーカーの内訳 {st['load']}）", flush=True)
                print(f"    表示: {' → '.join(seen)}", flush=True)

                # (b) 指のタップだけで半荘 1 回
                pb: list[str] = []
                b = tap_game(br, page, pb)
                result["b"] = b
                missing = tap_missing(b)
                errs_b = list(br.errors)
                print(f"(b) タップだけで半荘 {b.get('final_result', 0)} 回: {b['seconds']} 秒・自分の番 {b['turns']} 回。"
                      f"{ {k: v for k, v in b.items() if not k.startswith('shot:') and k not in ('seconds', 'turns')} }",
                      flush=True)
                if missing:
                    pb.append(f"(b) 通らなかった場面: {missing}")
                problems += pb
                for p in pb:
                    print("    問題:", p, flush=True)
                print(f"    ブラウザのエラー {len(errs_b)} 個", flush=True)

                # (d) 見直し・一覧・読み込み直し・途中でやめる
                pd: list[str] = []
                d = {}
                if b.get("final_result"):
                    d.update(check_viewer(br, page, pd))
                d.update(check_reload(br, page, pd))
                page.close()
                d["stop_restart"] = check_stop_restart(br, pd)
                result["d"] = d
                problems += pd
                print(f"(d) 見直し {d.get('view_pos')}・一覧 {d.get('list_items')} 件・読み込み直し "
                      f"{d['reload_seconds']} 秒で設定 {d['settings_after_reload']}・牌譜 {d['games_before']} → "
                      f"{d['games_after']} 件・途中でやめる {d['stop_restart']}", flush=True)
                for p in pd:
                    print("    問題:", p, flush=True)

                # (c) PC 版と同じか ＋ (e) 速さ
                if pc is not None:
                    result["c"] = {}
                    result["e"] = {}
                    for policy, g in COMPARE.items():
                        web = browser_game(br, policy, g["seed"], g["settings"])
                        cmp = compare_game(policy, pc[policy], web)
                        cmp["browser_seconds"] = web["seconds"]
                        cmp["pc_seconds"] = pc[policy]["seconds"]
                        result["c"][policy] = cmp
                        result["e"][policy] = {**timings(web), "bots": web["stats"]["bots"]}
                        ok = not cmp["mismatches"]
                        print(f"(c) {policy}（種 {g['seed']}）: {'同じ' if ok else 'ずれた'}。局 {cmp['kyokus']}・"
                              f"通知 {cmp['events']}・判断 {cmp['decisions']}・コーチの評価 {cmp['coach']}・文 "
                              f"{cmp['messages']}、浮動小数 {cmp['floats']} 個（最大の差 {cmp['max_float_diff']:.2e}）、"
                              f"最後の点 {cmp['final_scores']}。ブラウザ {web['seconds']} 秒／PC {pc[policy]['seconds']} 秒",
                              flush=True)
                        for mm in cmp["mismatches"][:5]:
                            print("    ずれ:", mm, flush=True)
                            problems.append(f"(c) {policy}: {mm}")
                        e = result["e"][policy]
                        print(f"(e) {policy}: 相手の 1 手（ツモ→打牌）{e['opp_tsumo_to_dahai_ms']}、"
                              f"相手の打牌の後 {e['after_opp_dahai_ms']}、自分の番が来るまで {e['until_my_turn_ms']}、"
                              f"悪手の指摘まで {e['until_bad_review_ms']}（評価全部 {e['until_any_review_ms']}）", flush=True)
                        print(f"    ワーカーの中のボット（ミリ秒）: {json.dumps(e['bots'], ensure_ascii=False)}", flush=True)
                result["browser_errors"] = list(br.errors)
            finally:
                br.close()
    finally:
        srv.stop()
        print("配るサーバーを止めました", flush=True)

    # 配ったファイル: 404 が無いこと、使われなかったファイル
    bad_req = sorted({p for p, c in srv.requests if c >= 400})
    served = {p.lstrip("/") for p, c in srv.requests if c < 400}
    files = sorted(f.relative_to(DIST).as_posix() for f in DIST.rglob("*") if f.is_file())
    unused = [f for f in files if f not in served and not (f == "index.html" and "" in served)]
    result["requests"] = {"count": len(srv.requests), "errors": bad_req, "unused_files": unused}
    if bad_req:
        problems.append(f"見つからない・失敗したファイル: {bad_req}")
    if result.get("browser_errors"):
        problems.append(f"ブラウザのエラー {len(result['browser_errors'])} 個")
    print(f"配ったファイル: 要求 {len(srv.requests)} 回、失敗 {bad_req or 'なし'}。"
          f"一度も読まれなかったファイル: {unused}", flush=True)
    for e in (result.get("browser_errors") or [])[:20]:
        print("  ブラウザのエラー:", e[:500], flush=True)
    result["problems"] = problems
    result["seconds"] = round(time.time() - t_all, 1)
    out = CHECK / f"result_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"全部で {result['seconds']} 秒。結果: {out}", flush=True)
    if problems:
        print("MOBILE CHECK FAILED")
        for p in problems:
            print("  -", p[:800])
        return 1
    print("MOBILE CHECK PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
