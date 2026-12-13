"""ローカル LLM（Ollama）で、理由を自然な解説文にする（M5、任意。初期はオフ）。

決まり:
  - LLM には計算済みの事実だけを渡す。牌の計算はさせない
  - 返ってきた文に、渡していない数字や牌が入っていたら捨てる（定型文の理由だけを見せる）
  - ネットには出ない。つなぐ先はこのパソコンの中の Ollama（http://127.0.0.1:11434）

Ollama は tools\\ollama に置いてある（tools\\ollama\\ollama.ps1 install / start / stop / pull）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.error
import urllib.request

from . import PROJ

OLLAMA_PS1 = PROJ.parents[1] / "tools" / "ollama" / "ollama.ps1"
DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "gemma4:12b"
KEEP_ALIVE = "10m"   # 10 分使わなければ GPU のメモリを空ける

SYSTEM = (
    "あなたは麻雀のコーチです。対局者が打った手について、麻雀 AI の推奨の手との違いを説明します。\n"
    "下の「事実」は、プログラムが正確に計算したものです。必ずこの事実だけを使ってください。\n"
    "決まり:\n"
    "- 事実に書かれていない数字・牌・役・状況を足さない。自分で牌の計算や点数計算をしない。\n"
    "- なぜ推奨の手の方が良いのかを、日本語で 2〜3 文、です・ます調で書く。\n"
    "- 説明の中心は「理由（プログラムが出したもの）」に書かれた点にする。「事実」の表は、その裏付けにだけ使う。\n"
    "  理由に書かれていない優劣を、自分で作らない。\n"
    "- 見出し・箇条書き・前置き・結びの挨拶は付けない。文だけを書く。\n"
    "- 理由が「評価値の差のみ」の時は、はっきりした理由は分からないと正直に書く。\n"
    "言葉の意味:\n"
    "- シャンテン数は、和了までの遠さ。小さいほど良い。テンパイは、あと 1 枚で和了の状態。\n"
    "- 受け入れ・待ちの枚数は、手が進む牌の残り枚数。多いほど良い。\n"
    "  ただしシャンテン数が違う手どうしでは、枚数よりシャンテン数の方が大事。\n"
    "- 放銃の危険度は、現物（絶対に当たらない）が一番安全。次に壁・スジ（比較的安全）。無筋は危険。\n"
    "  字牌は、見えている枚数が多いほど安全。\n"
    "- 「押す」は危険な牌でも手を進めること。"
)

_ZEN = str.maketrans("０１２３４５６７８９．", "0123456789.")


def _get(url: str, timeout: float = 2.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError):
        return None


def available(url: str = DEFAULT_URL) -> bool:
    return _get(url.rstrip("/") + "/api/version") is not None


def models(url: str = DEFAULT_URL) -> list[str]:
    data = _get(url.rstrip("/") + "/api/tags", timeout=5.0)
    return [m["name"] for m in (data or {}).get("models", [])]


def ensure_server(url: str = DEFAULT_URL) -> bool:
    """Ollama が動いていなければ、tools\\ollama のものを起動する。"""
    if available(url):
        return True
    if url.rstrip("/") != DEFAULT_URL or not OLLAMA_PS1.exists():
        return False
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(OLLAMA_PS1), "start"],
            timeout=60, creationflags=flags, capture_output=True,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return available(url)


def status(cfg: dict) -> dict:
    """設定の画面に出す状態。"""
    url = cfg.get("url") or DEFAULT_URL
    model = cfg.get("model") or DEFAULT_MODEL
    if not ensure_server(url):
        if OLLAMA_PS1.exists():
            return {"ok": False, "text": "Ollama が動いていません（tools\\ollama\\ollama.ps1 install で入れられます）"}
        # 配布した先のパソコンなど、tools\ollama が無い所
        return {"ok": False, "text": f"Ollama が動いていません。この機能を使うには、このパソコンに Ollama を入れて起動し、モデル {model} を入れてください"}
    have = models(url)
    if model not in have and f"{model}:latest" not in have:
        return {"ok": False, "text": f"モデル {model} がありません（入っているもの: {', '.join(have) or 'なし'}）"}
    warm_up(url, model)
    return {"ok": True, "text": f"準備できています（{model}）"}


def warm_up(url: str, model: str, timeout: float = 180.0) -> bool:
    """モデルを GPU に読み込んでおく（最初の解説が読み込み待ちで遅れないように）。"""
    body = {"model": model, "prompt": "", "stream": False, "keep_alive": KEEP_ALIVE}
    try:
        req = urllib.request.Request(url.rstrip("/") + "/api/generate", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
        return True
    except (urllib.error.URLError, OSError, ValueError):
        return False


# ---------------------------------------------------------------- 事実を文章にして渡す
def _shanten(s) -> str:
    if s is None:
        return "—"
    if s < 0:
        return "和了形"
    return "テンパイ" if s == 0 else f"{s}シャンテン"


def _value(v: dict | None) -> str | None:
    if not v:
        return None
    if not v.get("max"):
        return "役なし"
    return f"{v['max']} 点" if v["min"] == v["max"] else f"{v['min']}〜{v['max']} 点"


def facts_text(review: dict) -> str:
    """LLM に渡す事実（これ以外は渡さない）。"""
    f = review.get("facts") or {}
    a, b = f.get("actual") or {}, f.get("best") or {}
    sit = f.get("situation") or {}
    lines = []
    head = f"局面: {review.get('kyoku', '')} {review.get('junme', '')} 巡目。"
    if sit:
        head += f"自分は {sit['rank']} 着目（{sit['score']} 点）。"
        if sit.get("all_last"):
            head += "オーラス。"
    lines.append(head)
    if f.get("threats"):
        lines.append("警戒する相手: " + "、".join(f["threats"]))
    lines.append(f"自分の手: {review['actual']['text']}")
    lines.append(f"推奨の手: {review['best']['text']}")
    lines.append(f"評価値の差: {review['diff']:.2f}（大きいほど悪い。{review['threshold']} 以上を悪手としている）")
    lines.append("理由（プログラムが出したもの）:")
    for r in review.get("reasons") or []:
        lines.append(f"- {r}")
    lines.append("事実:")
    if a.get("shanten") is not None and b.get("shanten") is not None:
        def progress(x: dict) -> str:
            s = _shanten(x["shanten"])
            if x.get("ukeire") is None or x["shanten"] < 0:
                return s
            return f"{s}（{'待ち' if x['shanten'] == 0 else '受け入れ'} {x['ukeire']} 枚）"
        lines.append(f"- 手の進み具合: 自分の手 = {progress(a)} / 推奨 = {progress(b)}")
    if a.get("tenpai_wait_avg") is not None and b.get("tenpai_wait_avg") is not None:
        lines.append(f"- テンパイした時の待ちの枚数（平均）: 自分の手 {a['tenpai_wait_avg']} 枚 / 推奨 {b['tenpai_wait_avg']} 枚")
    by_seat = {d["seat"]: [d["label"], d["cls"], "—"] for d in a.get("danger") or []}
    for d in b.get("danger") or []:
        by_seat.setdefault(d["seat"], [d["label"], "—", "—"])[2] = d["cls"]
    for label, ca, cb in by_seat.values():
        lines.append(f"- 放銃の危険度（{label}に対して）: 自分の手 {ca} / 推奨 {cb}")
    va = _value(a.get("value_dama"))
    vb = _value(b.get("value_riichi") if b.get("kind") == "reach" else b.get("value_dama"))
    if va or vb:
        lines.append(f"- テンパイ時のロンの点: 自分の手 {va or '—'} / 推奨 {vb or '—'}")
    if a.get("dora_after") is not None and b.get("dora_after") is not None:
        lines.append(f"- 手に残るドラ: 自分の手 {a['dora_after']} 枚 / 推奨 {b['dora_after']} 枚")
    return "\n".join(lines)


def numbers_ok(text: str, source: str) -> bool:
    """LLM の文に出てくる数字と数牌が、渡した事実の中にあるものだけか。"""
    t, s = text.translate(_ZEN), source.translate(_ZEN)
    allowed = set(re.findall(r"\d+(?:\.\d+)?", s))
    for n in re.findall(r"\d+(?:\.\d+)?", t):
        if n not in allowed:
            return False
    tiles = set(re.findall(r"\d[萬筒索]", s))
    for x in re.findall(r"\d[萬筒索]", t):
        if x not in tiles:
            return False
    return True


def explain(review: dict, cfg: dict, timeout: float = 180.0) -> str | None:
    """review（事実と理由つき）を自然な解説文にする。失敗や食い違いがあれば None。"""
    url = (cfg.get("url") or DEFAULT_URL).rstrip("/")
    model = cfg.get("model") or DEFAULT_MODEL
    src = facts_text(review)
    body = {
        "model": model,
        "stream": False,
        "think": False,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": src}],
        "options": {"temperature": 0.2, "num_predict": 300},
        "keep_alive": KEEP_ALIVE,
    }
    for _ in range(2):   # 数字が食い違ったら 1 回だけやり直す
        try:
            req = urllib.request.Request(url + "/api/chat", data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as ex:
            if ex.code == 400 and "think" in body:
                body.pop("think")   # 考える機能が無いモデル
                continue
            return None
        except (urllib.error.URLError, OSError, ValueError):
            return None
        text = ((data.get("message") or {}).get("content") or "").strip()
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        if text and numbers_ok(text, src):
            return text
    return None
