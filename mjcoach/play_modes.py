"""AI の打ち方のモード（設定の「AI の打ち方」。相手 3 人とコーチの Miai が同じモードで打つ）。

Miai は「ボット ID」を観測の一部として受け取り、ID ごとに順位の重みが違う（mikiri.json の "4"）。
重み [w1, w2, w3, raw]: w1〜w3 は 1 着と 2 着・2 着と 3 着・3 着と 4 着の間の重み、raw は素点の重み。
モードを選ぶ = どのボット ID で Miai を動かすか。1 局の途中では変えない（対局の始めに決める）。

評価値（pt）への直し方もボットの重みで変わる（pt_per_unit）。同じ対局のコーチの評価・悪手の判定・
評価値の表示は、その対局のモードの重みで計算する（mjcoach/miai.py の MiaiSeat）。

T と S は mjcoach が mikiri.json に足したボット（公式の mikiri.json には無い。ensure_bot_config が足す）。
重みはどれも 1〜12（Mikiri がモデルに渡す埋め込みの番号の範囲）。
"""
from __future__ import annotations

import json
from pathlib import Path

# 並びは設定の画面に出す順
PLAY_MODES: list[dict] = [
    {"key": "standard", "label": "標準", "bot": "B", "weights": (6, 6, 6, 1),
     "desc": "1位を目指しつつ、最下位も避ける。迷ったらこれ。"},
    {"key": "top", "label": "1位狙い", "bot": "A", "weights": (9, 3, 3, 1),
     "desc": "1位になったときのごほうびが大きい。勝負どころでは強気に攻める。"},
    {"key": "top2", "label": "2位以内狙い", "bot": "T", "weights": (3, 9, 3, 1),
     "desc": "2位でも十分プラス。無理せず、着実に上位に入る。"},
    {"key": "avoid4", "label": "ラス回避", "bot": "C", "weights": (3, 3, 9, 1),
     "desc": "最下位がとても損。危ない牌は切らず、守りを重く見る。"},
    {"key": "raw", "label": "素点重視", "bot": "S", "weights": (1, 1, 1, 12),
     "desc": "順位は気にしない。高い手を作って、点数を増やすことに集中する。"},
]
BY_KEY = {m["key"]: m for m in PLAY_MODES}
KEYS = [m["key"] for m in PLAY_MODES]
DEFAULT = "standard"
# モードを持たない牌譜（モードを選べるようになる前）。その頃はいつもボット C（= ラス回避）で打っていた
LEGACY = "avoid4"

PLAYERS = 4


def get(key: str | None) -> dict:
    """モード（知らないキーなら初期値の「標準」）。"""
    return BY_KEY.get(key or "", BY_KEY[DEFAULT])


def pt_per_unit(weights) -> float:
    """モデルの報酬 1 が何 pt か（Mikiri の mikiri_bot_scoring_v2 と同じ式。四麻）。"""
    unit = 12500.0 / weights[PLAYERS - 1]
    return unit * sum(weights) / (1.5 * 10000)


def place_bonus(weights) -> list[float]:
    """1 着〜4 着の順位ボーナス [pt]（素点 1 万点 = 1 pt。Mikiri の mikiri_bot_scoring_v2 の places と同じ式）。"""
    unit = 12500.0 / weights[PLAYERS - 1]
    out = []
    for rank in range(PLAYERS):
        b = sum(weights[i - 1] * (PLAYERS - i if rank < i else -i) for i in range(1, PLAYERS))
        out.append(b * unit / 10000)
    return out


def _signed(x: float) -> str:
    r = round(abs(x), 1)
    if r == 0:
        return "0"
    s = f"{r:.0f}" if r == int(r) else f"{r:.1f}"
    return ("+" if x > 0 else "−") + s


def bonus_text(weights) -> str:
    """設定の画面に小さく出す一行（例: 「順位ボーナス +45 / +15 / −15 / −45」）。"""
    b = place_bonus(weights)
    body = " / ".join(_signed(x) for x in b)
    if max(abs(x) for x in b) < 1:
        return f"順位ボーナスほぼなし（{body}）"
    return f"順位ボーナス {body}"


def ui_table() -> list[dict]:
    """画面（設定と傾向）に渡す表。hello に入れて送る。"""
    return [{"key": m["key"], "label": m["label"], "desc": m["desc"], "bonus": bonus_text(m["weights"])}
            for m in PLAY_MODES]


def record_mode(rec: dict) -> str:
    """牌譜のモード。モードの無い牌譜（ボット C で打っていた頃）はラス回避。"""
    k = rec.get("play_mode")
    return k if k in BY_KEY else LEGACY


def bots_needed() -> dict[str, tuple[int, ...]]:
    """モードが使うボット ID と重み。"""
    return {m["bot"]: tuple(m["weights"]) for m in PLAY_MODES}


def check_bot_config(path: Path) -> None:
    """mikiri.json に、モードが使うボットが全部あって、重みが合っているか（合わないと pt の計算が狂う）。"""
    try:
        table = json.loads(Path(path).read_text(encoding="utf-8"))["4"]
    except (OSError, ValueError, KeyError) as ex:
        raise RuntimeError(f"Mikiri の {path} を読めない: {ex}") from None
    for bot, w in bots_needed().items():
        if bot not in table:
            raise RuntimeError(f"Mikiri の {path} にボット {bot} が無い（{list(w)} を足す）")
        if tuple(table[bot]) != w:
            raise RuntimeError(f"{path} のボット {bot} が {table[bot]}（{list(w)} のはず。pt の計算が合わなくなる）")


def ensure_bot_config(path: Path) -> bool:
    """mikiri.json の "4" に、モードが使うボット（T・S）が無ければ足して書き直す。足したら True。

    公式の Mikiri-2612-win-x64.zip の mikiri.json には T と S が無いので、PC 版を起こす時にここで足す。
    今ある物（"3" や A・B・C・H）はそのまま。重みが違うボットは直さず、check_bot_config で止める。
    """
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        table = data["4"]
    except (OSError, ValueError, KeyError) as ex:
        raise RuntimeError(f"Mikiri の {path} を読めない: {ex}") from None
    add = {bot: list(w) for bot, w in bots_needed().items() if bot not in table}
    if add:
        table.update(add)
        text = "{\n" + ",\n".join(
            f'  "{p}": {{\n' + ",\n".join(f'    "{b}": {json.dumps(w)}' for b, w in t.items()) + "\n  }"
            for p, t in data.items()) + "\n}\n"
        try:
            path.write_text(text, encoding="utf-8")
        except OSError as ex:
            raise RuntimeError(f"{path} にボット {', '.join(add)} を書き足せない: {ex}") from None
    check_bot_config(path)
    return bool(add)


def judge_threshold(threshold: float, key: str | None) -> float:
    """設定の悪手の閾値（pt。ラス回避＝今までのボット C の目盛り）を、このモードの pt の目盛りに直す。

    Miai の評価値は、モデルの単位 × pt_per_unit(重み) が pt。モードで pt_per_unit が違う（素点重視は
    約 1.04、ほかは 13〜16）ので、pt のまま同じ閾値で比べると素点重視ではほとんど悪手にならない。
    モデルの単位で同じ大きさの差を悪手とみなすように、閾値を pt_per_unit の比で直す。"""
    return threshold * pt_per_unit(get(key)["weights"]) / pt_per_unit(get(LEGACY)["weights"])
