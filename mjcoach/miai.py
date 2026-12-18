"""Miai（麻雀 AI）を、相手の席とコーチに使うためのつなぎ。

Miai は nanomena さんの麻雀 AI（https://riichi.miai.moe/）。推論エンジン Mikiri（MIT）に、
Miai のモデル（Miai Model License 1.0）を読ませて動かす。

ここでやること:
  Mikiri の答え（その席の視点の MJAI 通知 1 つごとの分析。手ごとの方策の logit、局面の評価、温度）を、
  これまで使っていた Mortal のレビュー用モードと同じ形の返事にする:
      {"type": ..., (手の中身), "meta": {"mask_bits", "q_values", "kan_select"?, "shanten", "at_furiten", ...}}
  こうすると、卓（game.py）・コーチ（coach.py）・画面は今のまま使える。

評価値（q）の作り方（Miai の viewer の review.py の _options と同じ式）:
  手 a の報酬 = 局面の評価 V + 温度 T × (log π(a) − Σ π log π)
  V は value_probs を value_support の上に均等に並べた平均。T は「報酬 1 あたり、logit 1 の重さ」。
  これをボット C の pt に直す（× pt_per_unit）。2 つの手の差 = T × (logit の差) × pt_per_unit [pt]。
  pt は、天鳳段位戦のように順位点を含めた、半荘の終わりの点（素点 1 万点 = 1 pt）。

ボット C（mikiri.json の [3, 3, 9, 1]）を使う理由: 順位の重みが 2 : 1 : 0 : −3 で、天鳳の段位戦と同じ形
（4 着が特に重い）。Miai のボット ID は観測の一部で、選んだ ID でモデルの打ち方が変わる。

合法手（mask_bits）・シャンテン数・フリテンは、卓と同じ libriichi の PlayerState から取る
（Mortal の返事と同じ物。卓の合法手と食い違わない）。Mikiri は合法手の評価だけに使う。

リーチ: Mikiri はリーチと切る牌を 1 つの手（reach_dahai）として選ぶ。
  ・リーチできる場面: リーチ（行動番号 37）の評価値 = reach_dahai の中でいちばん高い物。
    切る牌の評価値は、リーチしない打牌（dahai）だけから取る（Mortal と同じ意味）。
  ・自分がリーチを宣言した後の打牌: Mikiri はもう一度考えずに、選んであった牌を返すことがある。
    その時は、宣言の前に見た reach_dahai の評価値を、切る牌ごとの評価値として使う。

PC 版は Mikiri の共有ライブラリ（libmikiri_c.so / libmikiri_c.dll）を ctypes で直接呼ぶ（MiaiEngine）。
モデルは 1 回だけ読み、4 席ぶんの session を作る。スマホ版は mobile/web/mjmiai.js が同じ C の窓口を
WebAssembly で呼び、分析の JSON を Python（MiaiSeat.reply）に渡す。
"""
from __future__ import annotations

import ctypes
import json
import math
import os
import sys
import threading
from pathlib import Path

from .legal import A_AGARI, A_KAN, A_PASS, A_RIICHI, kan_label, reaction_label

# ---------------------------------------------------------------- 定数（riichi-4p-2612 のモデルとボット C）
BOT = "C"
BOT_WEIGHTS = (3, 3, 9, 1)          # mikiri.json の "4" の "C"（MiaiEngine が読み込み時に突き合わせる）
VALUE_SUPPORT = (-6.0, 9.0)         # モデルの outcome.value_support（同上）
VALUE_BINS = 64                     # モデルの outcome.value_bins（同上）
TOP_K = 128                         # 合法手は多くても 50 個ほど。全部の logit をもらう
MODEL_FILE = "riichi-4p-2612.safetensors"
NONE_REPLY = {"type": "none", "meta": {"mask_bits": 0}}   # Mortal のレビュー用モードの「何もしない」


def pt_per_unit(weights: tuple[int, ...] = BOT_WEIGHTS) -> float:
    """モデルの報酬 1 が何 pt か（Mikiri の mikiri_bot_scoring_v2 と同じ式。四麻）。"""
    unit = 12500.0 / weights[3]
    return unit * sum(weights) / (1.5 * 10000)


PT_PER_UNIT = pt_per_unit()


def option_rewards(logits: list[float], value_probs: list[float] | None, temperature: float | None) -> list[float]:
    """手ごとの報酬（モデルの単位）。評価が無い時（value_probs が無い）は logit をそのまま返す。"""
    if not logits:
        return []
    m = max(logits)
    ws = [math.exp(x - m) for x in logits]
    z = sum(ws)
    logp = [x - m - math.log(z) for x in logits]
    if value_probs is None or temperature is None:
        return list(logits)
    ent = sum(math.exp(lp) * lp for lp in logp)
    lo, hi = VALUE_SUPPORT
    n = len(value_probs)
    support = [lo + (hi - lo) * i / (n - 1) for i in range(n)] if n > 1 else [lo]
    v = sum(p * s for p, s in zip(value_probs, support))
    return [v + temperature * (lp - ent) for lp in logp]


def _mask_bits(mask) -> int:
    bits = 0
    for i, m in enumerate(mask):
        if m:
            bits |= 1 << i
    return bits


def _labels(bits: int) -> list[int]:
    return [i for i in range(46) if (bits >> i) & 1]


class MiaiSeat:
    """1 つの席の Miai。通知を 1 つずつ受け取り、Mortal のレビュー用モードと同じ形の返事を作る。

    使い方（どちらの版も同じ順）:
        seat = MiaiSeat(s)
        can_act = seat.observe(event)       # 卓と同じ PlayerState を進める（Mikiri に渡す前でも後でもよい）
        analysis = (Mikiri にその通知を渡した答え。dict か JSON の文字列)
        reply = seat.reply(event, analysis)
    """

    def __init__(self, seat: int) -> None:
        from libriichi.state import PlayerState

        self.seat = seat
        self.state = PlayerState(seat)
        self.cans = None
        self._riichi: dict[int, float] = {}   # リーチ宣言の前に見た、切る牌（行動番号）ごとの評価値 [pt]
        self.missing = 0                      # Mikiri の答えに無かった合法手の数（確かめる用）

    def observe(self, event: dict) -> bool:
        self.cans = self.state.update(json.dumps(event, separators=(",", ":"), ensure_ascii=False))
        if event.get("type") in ("start_kyoku", "end_kyoku"):
            self._riichi = {}
        return bool(self.cans is not None and self.cans.can_act)

    # ------------------------------------------------------------
    def reply(self, event: dict, analysis) -> dict:
        if isinstance(analysis, str):
            analysis = json.loads(analysis)
        if self.cans is None or not self.cans.can_act:
            return dict(NONE_REPLY, meta=dict(NONE_REPLY["meta"]))
        _, mask = self.state.encode_obs(4, False)
        bits = _mask_bits(mask)
        legal = _labels(bits)

        opts = analysis.get("top_k") or []
        rewards = option_rewards([float(o["logit"]) for o in opts], analysis.get("value_probs"),
                                 analysis.get("temperature"))
        q: dict[int, float] = {}
        q_riichi: dict[int, float] = {}
        kan: dict[int, tuple[float, dict]] = {}
        for o, r in zip(opts, rewards):
            pt = r * PT_PER_UNIT
            mj = o.get("mjai") or {}
            t = mj.get("type")
            if t == "reach_dahai":
                lab = reaction_label({"type": "dahai", "pai": mj["pai"]})
                q_riichi[lab] = max(pt, q_riichi.get(lab, -math.inf))
                q[A_RIICHI] = max(pt, q.get(A_RIICHI, -math.inf))
                continue
            lab = reaction_label(mj if t else {"type": "none"})
            q[lab] = max(pt, q.get(lab, -math.inf))
            if lab == A_KAN:
                kt = kan_label(mj)
                if kt is not None and (kt not in kan or pt > kan[kt][0]):
                    kan[kt] = (pt, mj)

        own_reach = event.get("type") == "reach" and event.get("actor") == self.seat
        if own_reach and not any(lab < 37 for lab in q) and self._riichi:
            q = {lab: v for lab, v in self._riichi.items() if lab in legal}   # 宣言の前に選んであった牌
        if q_riichi and not own_reach:
            self._riichi = q_riichi

        missing = [lab for lab in legal if lab not in q]
        if missing:
            self.missing += len(missing)
            low = min(q.values(), default=0.0) - 1.0
            for lab in missing:
                q[lab] = low   # Mikiri が評価しなかった合法手は、いちばん下に置く（ふつうは起きない）

        meta: dict = {
            "q_values": [round(q[lab], 4) for lab in legal],
            "mask_bits": bits,
            "is_greedy": True,
            "shanten": int(self.state.shanten),
            "at_furiten": bool(self.state.at_furiten),
            "engine": "miai",
        }
        if len(kan) > 1:
            ks = sorted(kan)
            meta["kan_select"] = {"mask_bits": sum(1 << k for k in ks), "q_values": [round(kan[k][0], 4) for k in ks]}
        if analysis.get("value_probs") is not None:
            meta["value"] = round(option_rewards([0.0], analysis["value_probs"], analysis.get("temperature"))[0]
                                  * PT_PER_UNIT, 4)

        action = self._choose(analysis, legal, q)
        out = dict(action)
        out["meta"] = meta
        return out

    def _choose(self, analysis: dict, legal: list[int], q: dict[int, float]) -> dict:
        """Mikiri が選んだ手。合法でなければ（ふつうは起きない）、評価値のいちばん高い合法手。"""
        r = analysis.get("reply")
        if isinstance(r, dict) and r.get("type"):
            if r["type"] == "reach_dahai":
                r = {"type": "reach", "actor": self.seat}
            if reaction_label(r) in legal:
                return r
        best = max(legal, key=lambda lab: q.get(lab, -math.inf))
        return self._action_for(best)

    def _action_for(self, label: int) -> dict:
        from .tiles import MJAI_TILES

        if label < 37:
            pai = MJAI_TILES[label]
            return {"type": "dahai", "actor": self.seat, "pai": pai, "tsumogiri": pai == self.state.last_self_tsumo()}
        if label == A_RIICHI:
            return {"type": "reach", "actor": self.seat}
        if label == A_AGARI:
            target = self.cans.target_actor if self.cans is not None else self.seat
            return {"type": "hora", "actor": self.seat, "target": target}
        if label == A_PASS:
            return {"type": "none"}
        raise RuntimeError(f"Miai（{self.seat} 番）の手を決められない（行動番号 {label}）")


# ---------------------------------------------------------------- PC 版: 共有ライブラリを ctypes で呼ぶ
def _lib_name() -> str:
    if sys.platform == "win32":
        return "libmikiri_c.dll"   # 公式の Mikiri-2612-win-x64.zip の名前
    if sys.platform == "darwin":
        return "libmikiri_c.dylib"
    return "libmikiri_c.so"


class MiaiEngine:
    """Mikiri の共有ライブラリとモデル（プロセスに 1 つ）。session は席ごとに作る。

    ctypes は C の関数を呼んでいる間 GIL を外すので、4 席の推論は別のスレッドで同時に流せる。
    """

    _lock = threading.Lock()
    _shared: "MiaiEngine | None" = None

    @classmethod
    def shared(cls) -> "MiaiEngine":
        with cls._lock:
            if cls._shared is None:
                from . import MIAI_MODEL, MIKIRI_DIR
                cls._shared = cls(Path(os.environ.get("MJCOACH_MIKIRI_DIR") or MIKIRI_DIR),
                                  Path(os.environ.get("MJCOACH_MIAI_MODEL") or MIAI_MODEL))
            return cls._shared

    def __init__(self, lib_dir: Path, model_path: Path) -> None:
        lib_path = lib_dir / _lib_name()
        if not lib_path.exists():
            raise RuntimeError(f"Mikiri のライブラリが無い: {lib_path}（README の「作り直す」の表を見て取ってくる）")
        if not model_path.exists():
            raise RuntimeError(f"Miai のモデルが無い: {model_path}（README の「作り直す」の表を見て取ってくる）")
        check_bot_config(lib_dir / "mikiri.json")
        check_model(model_path)
        lib = ctypes.CDLL(str(lib_path))
        lib.mikiri_last_error.restype = ctypes.c_char_p
        lib.mikiri_load_bots.restype = ctypes.c_int32
        lib.mikiri_model_load_bytes.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
        lib.mikiri_model_load_bytes.restype = ctypes.c_void_p
        lib.mikiri_model_destroy.argtypes = [ctypes.c_void_p]
        lib.mikiri_session_create_v2.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_int32, ctypes.c_char_p,
                                                 ctypes.c_int32]
        lib.mikiri_session_create_v2.restype = ctypes.c_void_p
        lib.mikiri_session_destroy.argtypes = [ctypes.c_void_p]
        lib.mikiri_session_feed_json.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int32]
        lib.mikiri_session_feed_json.restype = ctypes.c_char_p
        self.lib = lib
        if lib.mikiri_load_bots() != 0:
            raise RuntimeError(f"mikiri.json を読めない: {self.error()}")
        # ファイル名ではなく中身を渡す（Windows で、フォルダの名前に日本語がある時も読めるように。中で写される）
        data = model_path.read_bytes()
        self.model = lib.mikiri_model_load_bytes(data, len(data))
        del data
        if not self.model:
            raise RuntimeError(f"Miai のモデルを読めない: {self.error()}")

    def error(self) -> str:
        e = self.lib.mikiri_last_error()
        return e.decode("utf-8", "replace") if e else ""

    def new_session(self, seat: int, bot: str = BOT, east_only: bool = False) -> int:
        s = self.lib.mikiri_session_create_v2(self.model, seat, 1 if east_only else 0, bot.encode(), TOP_K)
        if not s:
            raise RuntimeError(f"Miai（{seat} 番）を作れない: {self.error()}")
        return s

    def feed(self, session: int, event_json: str, outcome: bool = True) -> str:
        """outcome: 順位の見込み（value_probs）も出させるか。コーチは要る。相手は手を選ぶだけなので要らない（約 2 割速い）"""
        out = self.lib.mikiri_session_feed_json(session, event_json.encode("utf-8"), 1 if outcome else 0)
        if out is None:
            raise RuntimeError(f"Miai が通知を読めない: {self.error()}\n通知: {event_json[:300]}")
        return out.decode("utf-8")

    def free_session(self, session: int) -> None:
        self.lib.mikiri_session_destroy(session)


def read_manifest(model_path: Path) -> dict:
    """safetensors の頭にある Mikiri の説明（__metadata__.mikiri）。"""
    with open(model_path, "rb") as f:
        n = int.from_bytes(f.read(8), "little")
        head = json.loads(f.read(n))
    return json.loads(head["__metadata__"]["mikiri"])


def check_model(model_path: Path) -> None:
    m = read_manifest(model_path)
    oc = m.get("outcome") or {}
    if m.get("encoding") != "riichi-4p-2612" or tuple(oc.get("value_support", ())) != VALUE_SUPPORT \
            or oc.get("value_bins") != VALUE_BINS:
        raise RuntimeError(f"このモデルは使えない（riichi-4p-2612 で評価の部品がある物のはず）: {model_path}")


def check_bot_config(path: Path) -> None:
    try:
        w = json.loads(path.read_text(encoding="utf-8"))["4"][BOT]
    except (OSError, ValueError, KeyError) as ex:
        raise RuntimeError(f"Mikiri の {path} にボット {BOT} が無い: {ex}") from None
    if tuple(w) != BOT_WEIGHTS:
        raise RuntimeError(f"{path} のボット {BOT} が {w}（{list(BOT_WEIGHTS)} のはず。miai.py の pt の計算が合わなくなる）")


class MiaiProcess:
    """PC 版の Miai 1 体（コーチか相手の 1 席）。昔の MortalProcess と同じ使い方:
    send(event) で通知を渡し（裏のスレッドで考え始める）、recv() で返事（Mortal のレビュー用モードと同じ形）。
    """

    def __init__(self, seat: int, tag: str = "bot", engine: MiaiEngine | None = None) -> None:
        self.seat = seat
        self.tag = tag
        self.outcome = tag != "opp"   # 相手は評価値を誰も見ないので、順位の見込みを出させない（速い）
        self.engine = engine or MiaiEngine.shared()
        self.session = self.engine.new_session(seat)
        self.mine = MiaiSeat(seat)
        self._thread: threading.Thread | None = None
        self._result: tuple[dict, object] | None = None

    def send(self, event: dict) -> None:
        if self.session is None:
            raise RuntimeError(f"止めた Miai（{self.seat} 番）に通知を渡した")
        self.join()
        self._result = None
        text = json.dumps(event, separators=(",", ":"), ensure_ascii=False)

        def work() -> None:
            try:
                self.mine.observe(event)
                self._result = (event, self.engine.feed(self.session, text, self.outcome))
            except BaseException as ex:   # noqa: BLE001  recv で投げ直す
                self._result = (event, ex)

        self._thread = threading.Thread(target=work, daemon=True)
        self._thread.start()

    def join(self) -> None:
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def recv(self) -> dict:
        self.join()
        if self._result is None:
            raise RuntimeError(f"Miai（{self.seat} 番）に通知を渡していない")
        event, res = self._result
        if isinstance(res, BaseException):
            raise RuntimeError(f"Miai（{self.seat} 番）が止まった: {res}") from res
        return self.mine.reply(event, res)

    def kill(self) -> None:
        self.join()
        if self.session is not None:
            self.engine.free_session(self.session)
            self.session = None
