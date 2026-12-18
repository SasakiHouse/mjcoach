"""設定（config\\settings.json）。画面の「設定」から変えられる。直す入口はこのファイルの DEFAULTS。"""
from __future__ import annotations

import copy
import json

from . import SETTINGS_PATH  # 置き場所は mjcoach\__init__.py（確認用のサーバーは別のフォルダ）
from . import play_modes

DEFAULTS: dict = {
    # 指摘の出し方: "instant" = その場で指摘 / "after" = 対局後にまとめて振り返り
    "mode": "instant",
    # 打つ前に Miai の推奨を見せるか（初期はオフ）
    "hint": False,
    # 悪手とみなす評価値の差。自分の手と Miai の推奨の差がこれ以上なら指摘する。
    # 評価値は Miai が見積もった「この手を選んだ後の順位点の期待値」（順位点は打ち方のモードの物。単位 pt）。
    # 目安（Mortal 582500 同士の牌譜 4 半荘・東家の判断 516 回を Miai で採点、2026-12-18）:
    #   0.1 以上 = 52 回、0.2 以上 = 16 回、0.3 以上 = 8 回、0.75 以上 = 0 回（強いボットの手なので少ない）
    #   Mortal の評価値とは目盛りが違う（同じ局面の差を比べると Miai の差は Mortal の 1/10〜1/20 ほど）
    "threshold": 0.3,
    # threshold の目盛り。Mortal の頃（"mortal"）に保存した threshold は目盛りが違うので、読む時に初期値へ戻す
    "scale": "miai-pt",
    # 悪手の指摘が出たら、「OK」を押すまで対局を止めるか
    "pause_on_bad": True,
    # 相手が打つ速さ（1.0 が標準。小さいほど速い）。初期値は「とても速い」（0.15）
    "speed": 0.15,
    # speed の初期値の版。2 = 初期値が「とても速い」になった後。これが無い保存（初期値が 1.0 だった頃）の
    # speed 1.0 は、選んだのではなく初期値のままなので、読む時に新しい初期値へ替える
    "speed_v": 2,
    # AI の打ち方のモード（相手 3 人とコーチの Miai が同じモードで打つ。キーは play_modes.py）。
    # 次の対局から反映。これが無い保存（モードを選べるようになる前）は初期値の「標準」になる
    "play_mode": play_modes.DEFAULT,
    # 自分の席: "random" か 0〜3（0 が起家）
    "seat": "random",
    # 理由の文をローカル LLM で自然な文にするか（M5、任意）
    "llm": {"enabled": False, "url": "http://127.0.0.1:11434", "model": "gemma4:12b"},
}


def load() -> dict:
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return copy.deepcopy(DEFAULTS)
    return merge(data)


def merge(data: dict) -> dict:
    """保存してあった設定を初期値に重ねる（知らない項目は捨てる）。ブラウザ版（websession.py）も使う。"""
    s = copy.deepcopy(DEFAULTS)
    if data.get("scale") != DEFAULTS["scale"]:
        data = {k: v for k, v in data.items() if k != "threshold"}   # Mortal の目盛りの閾値は使えない
    data = {k: v for k, v in data.items() if k != "scale"}
    if data.get("speed_v") != DEFAULTS["speed_v"] and data.get("speed") == 1.0:
        data = {k: v for k, v in data.items() if k != "speed"}   # 前の初期値のまま → 新しい初期値
    data = {k: v for k, v in data.items() if k != "speed_v"}
    if data.get("play_mode") not in play_modes.KEYS:
        data = {k: v for k, v in data.items() if k != "play_mode"}   # 知らないモード → 初期値
    for k, v in data.items():
        if k not in s:
            continue
        if isinstance(s[k], dict) and isinstance(v, dict):
            s[k].update({kk: vv for kk, vv in v.items() if kk in s[k]})
        else:
            s[k] = v
    return s


def save(s: dict) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")


def update(cur: dict, patch: dict) -> dict:
    """画面から来た変更を、型を確かめて反映する。"""
    out = copy.deepcopy(cur)
    if patch.get("mode") in ("instant", "after"):
        out["mode"] = patch["mode"]
    for key in ("hint", "pause_on_bad"):
        if isinstance(patch.get(key), bool):
            out[key] = patch[key]
    if isinstance(patch.get("threshold"), (int, float)) and 0 < patch["threshold"] <= 50:
        out["threshold"] = float(patch["threshold"])
    if isinstance(patch.get("speed"), (int, float)) and 0 <= patch["speed"] <= 5:
        out["speed"] = float(patch["speed"])
    if patch.get("play_mode") in play_modes.KEYS:
        out["play_mode"] = patch["play_mode"]
    if patch.get("seat") in ("random", 0, 1, 2, 3):
        out["seat"] = patch["seat"]
    if isinstance(patch.get("llm"), dict):
        llm = patch["llm"]
        if isinstance(llm.get("enabled"), bool):
            out["llm"]["enabled"] = llm["enabled"]
        for key in ("url", "model"):
            if isinstance(llm.get(key), str):
                out["llm"][key] = llm[key].strip()
    return out
