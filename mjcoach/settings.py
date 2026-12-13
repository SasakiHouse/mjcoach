"""設定（config\\settings.json）。画面の「設定」から変えられる。直す入口はこのファイルの DEFAULTS。"""
from __future__ import annotations

import copy
import json

from . import SETTINGS_PATH  # 置き場所は mjcoach\__init__.py（確認用のサーバーは別のフォルダ）

DEFAULTS: dict = {
    # 指摘の出し方: "instant" = その場で指摘 / "after" = 対局後にまとめて振り返り
    "mode": "instant",
    # 打つ前に Mortal の推奨を見せるか（初期はオフ）
    "hint": False,
    # 悪手とみなす評価値の差。自分の手と Mortal の推奨の差がこれ以上なら指摘する。
    # 目安（利用者の実戦 1 半荘・判断 183 回を採点した結果、2026-12-10）:
    #   1.0 以上 = 36 回、1.5 以上 = 26 回、2.0 以上 = 17 回、3.0 以上 = 7 回
    "threshold": 2.0,
    # 悪手の指摘が出たら、「OK」を押すまで対局を止めるか
    "pause_on_bad": True,
    # 相手が打つ速さ（1.0 が標準。小さいほど速い）
    "speed": 1.0,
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
