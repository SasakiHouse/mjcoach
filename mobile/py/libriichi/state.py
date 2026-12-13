"""libriichi.state の代わり（Pyodide 用）。PlayerState と ActionCandidate。

本物（Mortal の libriichi、pyo3）と同じ名前・同じ型で返す:
  PlayerState(player_id)            範囲外の席は PanicException（本物と同じく BaseException の子）
  .update(mjai_json) -> ActionCandidate   ルール違反・読めない通知は RuntimeError（文言も本物と同じ）
  .validate_reaction(mjai_json) -> None   できない手は RuntimeError
  .encode_obs(version, at_kan_select) -> (obs, mask)
        numpy があれば本物と同じ numpy 配列（float32 (行数, 34) と bool (46,)）。
        無ければ（Pyodide の最小構成）obs は memoryview（形式 'f'、形 (行数, 34)）、mask は list[bool]
  getter: player_id kyoku honba kyotaku at_turn shanten (int) / is_oya can_w_riichi self_riichi_declared
          self_riichi_accepted at_furiten (bool) / tehai chis pons minkans ankans (bytes) /
          akas_in_hand waits (list[bool]) / last_cans (ActionCandidate)
  メソッド: last_self_tsumo() last_kawa_tile() (str | None) / ankan_candidates() kakan_candidates() (list[str]) /
          brief_info() (str)
  ActionCandidate: can_discard … can_ryukyoku (bool)・target_actor (int)・can_chi can_kan can_agari can_pass
          can_act (bool)。読むだけ。repr は本物と同じ Rust の書き方。

違い: 本物の PlayerState は捨てると Rust の中身も消える。ここでは __del__ で wasm の中の物を返す
（CPython の参照カウントで、ふつうはすぐ呼ばれる）。
"""
from __future__ import annotations

import json
import operator

from . import core as _core

try:  # Pyodide の最小構成には numpy が無い
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None

__all__ = ["PlayerState", "ActionCandidate", "PanicException"]

COLS = 34


class PanicException(BaseException):
    """pyo3_runtime.PanicException の代わり（Rust の panic。本物と同じく Exception ではなく BaseException の子）。"""


PanicException.__module__ = "pyo3_runtime"


def _unwrap(r: str) -> str:
    """JS の橋渡し役の答え（先頭 1 文字が結果の種類）をほどく。"""
    kind, body = r[0], r[1:]
    if kind == "0":
        return body
    if kind == "1":
        raise RuntimeError(body)
    raise PanicException(body)


_FIELDS = (
    "can_discard", "can_chi_low", "can_chi_mid", "can_chi_high", "can_pon", "can_daiminkan", "can_kakan",
    "can_ankan", "can_riichi", "can_tsumo_agari", "can_ron_agari", "can_ryukyoku", "target_actor",
)
_COMPUTED = ("can_chi", "can_kan", "can_agari", "can_pass", "can_act")
_ALL = _FIELDS + _COMPUTED


class ActionCandidate:
    """update の答え。本物と同じく読むだけで、Python からは作れない。"""

    __slots__ = ("_v",)

    def __new__(cls, *args, **kwargs):
        raise TypeError("No constructor defined for ActionCandidate")

    @classmethod
    def _from_dict(cls, d: dict) -> "ActionCandidate":
        obj = object.__new__(cls)
        object.__setattr__(obj, "_v", tuple(d[n] for n in _ALL))
        return obj

    def __setattr__(self, name, value):
        raise AttributeError(f"attribute '{name}' of 'builtins.ActionCandidate' objects is not writable")

    def __repr__(self) -> str:
        # 本物の __repr__ は Rust の Debug 表示（#[derive(Debug)]）
        parts = []
        for i, n in enumerate(_FIELDS):
            v = self._v[i]
            parts.append(f"{n}: {('true' if v else 'false') if isinstance(v, bool) else v}")
        return "ActionCandidate { " + ", ".join(parts) + " }"


def _field(i: int, name: str) -> property:
    return property(lambda self: self._v[i], doc=name)


for _i, _n in enumerate(_ALL):
    setattr(ActionCandidate, _n, _field(_i, _n))
del _i, _n


def _need_str(v, name: str) -> str:
    if not isinstance(v, str):
        raise TypeError(f"argument '{name}': '{type(v).__name__}' object cannot be converted to 'PyString'")
    return v


class PlayerState:
    """libriichi.state.PlayerState の代わり。1 人の席から見た局の状態。"""

    __slots__ = ("_id", "__weakref__")

    def __init__(self, player_id: int) -> None:
        pid = operator.index(player_id)
        # 本物（pyo3 の u8 への変換）と同じ文言
        if pid < 0:
            raise OverflowError("number too small to fit in target type")
        if pid > 255:
            raise OverflowError("number too large to fit in target type")
        self._id = int(_unwrap(_core().ps_new(pid)))

    def __del__(self) -> None:
        i = getattr(self, "_id", None)
        if i is not None:
            try:
                _core().ps_free(i)
            except Exception:  # 終わりぎわ（JS 側がもう無い）などは黙って捨てる
                pass

    # ------------------------------------------------------------ 通知とチェック
    def update(self, mjai_json: str) -> ActionCandidate:
        r = _unwrap(_core().ps_update(self._id, _need_str(mjai_json, "mjai_json")))
        return ActionCandidate._from_dict(json.loads(r))

    def validate_reaction(self, mjai_json: str) -> None:
        _unwrap(_core().ps_query(self._id, "validate_reaction", json.dumps([_need_str(mjai_json, "mjai_json")])))

    def encode_obs(self, version: int, at_kan_select: bool):
        b = _core()
        _unwrap(b.ps_encode(self._id, operator.index(version), bool(at_kan_select)))
        obs_b = b.obs_bytes().to_bytes()
        mask_b = b.mask_bytes().to_bytes()
        rows = len(obs_b) // (4 * COLS)
        if _np is not None:
            obs = _np.frombuffer(bytearray(obs_b), dtype=_np.float32).reshape(rows, COLS)
            mask = _np.frombuffer(bytearray(mask_b), dtype=_np.bool_)
            return obs, mask
        return memoryview(obs_b).cast("f", (rows, COLS)), [x != 0 for x in mask_b]

    # ------------------------------------------------------------ 中を読む
    def _q(self, name: str):
        return json.loads(_unwrap(_core().ps_query(self._id, name, "")))

    @property
    def player_id(self) -> int:
        return self._q("player_id")

    @property
    def kyoku(self) -> int:
        return self._q("kyoku")

    @property
    def honba(self) -> int:
        return self._q("honba")

    @property
    def kyotaku(self) -> int:
        return self._q("kyotaku")

    @property
    def is_oya(self) -> bool:
        return self._q("is_oya")

    @property
    def tehai(self) -> bytes:
        return bytes(self._q("tehai"))

    @property
    def akas_in_hand(self) -> list:
        return self._q("akas_in_hand")

    @property
    def chis(self) -> bytes:
        return bytes(self._q("chis"))

    @property
    def pons(self) -> bytes:
        return bytes(self._q("pons"))

    @property
    def minkans(self) -> bytes:
        return bytes(self._q("minkans"))

    @property
    def ankans(self) -> bytes:
        return bytes(self._q("ankans"))

    @property
    def at_turn(self) -> int:
        return self._q("at_turn")

    @property
    def shanten(self) -> int:
        return self._q("shanten")

    @property
    def waits(self) -> list:
        return self._q("waits")

    @property
    def last_cans(self) -> ActionCandidate:
        return ActionCandidate._from_dict(self._q("last_cans"))

    @property
    def can_w_riichi(self) -> bool:
        return self._q("can_w_riichi")

    @property
    def self_riichi_declared(self) -> bool:
        return self._q("self_riichi_declared")

    @property
    def self_riichi_accepted(self) -> bool:
        return self._q("self_riichi_accepted")

    @property
    def at_furiten(self) -> bool:
        return self._q("at_furiten")

    def last_self_tsumo(self):
        return self._q("last_self_tsumo")

    def last_kawa_tile(self):
        return self._q("last_kawa_tile")

    def ankan_candidates(self) -> list:
        return self._q("ankan_candidates")

    def kakan_candidates(self) -> list:
        return self._q("kakan_candidates")

    def brief_info(self) -> str:
        return self._q("brief_info")
