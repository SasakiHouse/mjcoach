"""対局のセッションのうち、待ちを含まない部分（PC 版の server.py とブラウザ版の websession.py で共有）。

ここにあるのは「何を送るか・どう判断するか」だけ。止まって待つ所（間・自分の番の返事・続行）と、
画面へ送る所は、それぞれのセッションが持つ:
  - server.Session        … スレッドで止まって待つ（PC 版）
  - websession.WebSession … asyncio で await する（ブラウザの中の Python = Pyodide）
両方が同じ関数を同じ順で呼ぶので、画面に送る文（JSON）と順番は同じになる。

読み込むのは卓・コーチ・理由・画面用の部品だけ（fastapi・uvicorn・子プロセス・スレッドは使わない）。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from . import play_modes
from .coach import evaluate, hint
from .facts import explain, shanten_of, visible_counts
from .game import kyoku_name
from .legal import probe_state, riichi_discards
from .table import IN_GAME, NONE, TableState, mask_event
from .tiles import counts34
from .view import hand_view, snapshot, waits_of

# 相手の手番の前に入れる間（秒）。設定の speed を掛ける（直す入口）
DELAYS = {"tsumo": 0.12, "dahai": 0.5, "chi": 0.6, "pon": 0.6, "daiminkan": 0.6, "ankan": 0.6, "kakan": 0.6,
          "reach": 0.5, "dora": 0.2, "reach_accepted": 0.0}
DEFAULT_DELAY = 0.2          # DELAYS に無い通知
FORCED_DISCARD_DELAY = 0.6   # リーチ後にツモ切りしかできない時、聞かずに切る前の間（× speed）

HUMAN_NAME = "あなた"
OPPONENT_NAMES = ("Miai A", "Miai B", "Miai C")
NOTICE_CANNOT = {"t": "notice", "text": "その手はできません"}


# ---------------------------------------------------------------- 対局の始め
def pick_seat(setting, seed: int | None = None) -> int:
    """設定の seat（"random" か 0〜3）から自分の席を決める。seed は確かめる時だけ（同じ種なら同じ席）。"""
    if setting == "random":
        return random.randrange(4) if seed is None else random.Random(f"{seed}:seat").randrange(4)
    return setting


def seat_names(human_seat: int) -> list[str]:
    """4 席の名前。自分は「あなた」、相手は席の順に Miai A・B・C。"""
    out: list[str] = []
    n = 0
    for s in range(4):
        if s == human_seat:
            out.append(HUMAN_NAME)
        else:
            out.append(OPPONENT_NAMES[n])
            n += 1
    return out


def starting_msg(names: list[str], human_seat: int) -> dict:
    return {"t": "starting", "names": names, "human": human_seat}


# ---------------------------------------------------------------- 卓からの通知
def event_delay(ev: dict, human_seat: int, speed: float) -> float | None:
    """局の途中の通知（table.IN_GAME）を画面に送る前に入れる間（秒）。None は間を入れない。"""
    t = ev["type"]
    actor = ev.get("actor")
    if t == "start_kyoku":
        return None
    if actor is not None and actor != human_seat:
        return DELAYS.get(t, DEFAULT_DELAY) * speed
    if t in ("dora",):
        return DELAYS["dora"] * speed
    return None


def snapshot_msg(ev: dict, view: TableState, human_seat: int, names: list[str]) -> dict:
    snap = snapshot(view, human_seat, names)
    # 相手の手牌は peek に入れておく（画面の「手牌」ボタンが入っている時だけ表に出す。ふだんは描かない）
    for p in snap["players"]:
        if p["seat"] != human_seat:
            p["peek"] = hand_view(view, p["seat"])
    return {"t": "snapshot", "s": snap, "ev": mask_event(ev, human_seat)}


def mark_peeked(review: dict | None, peeked: bool) -> None:
    """相手の手牌を見ながら打った手の採点に印を付ける（傾向では数えない）。"""
    if review is not None and peeked:
        review["peeked"] = True


def kyoku_end_msg(view: TableState, k, names: list[str], human_seat: int) -> dict:
    """局の終わりに送る物（k は終わった局の Kyoku）。"""
    kyoku = "ESW".index(view.bakaze) * 4 + view.kyoku_num - 1
    return {
        "t": "kyoku_end", "name": kyoku_name(kyoku, view.honba), "results": k.results,
        "scores_before": k.scores and [s - d for s, d in zip(k.scores, k.kyoku_deltas)],
        "scores_after": list(k.scores), "names": names, "human": human_seat,
        "s": snapshot(view, human_seat, names),
    }


# ---------------------------------------------------------------- 自分の評価
def review_msg(r: dict) -> dict:
    return {"t": "review", "review": slim_review(r)}


def shows_review_now(settings: dict) -> bool:
    """自分の手の評価をその場で画面に出すか（即時指摘）。"""
    return settings["mode"] == "instant"


def pauses_on(r: dict, settings: dict) -> bool:
    """出した評価のあと、OK（continue）を待つか。"""
    return bool(r["bad"] and settings["pause_on_bad"])


def make_review(legal: dict, coach_reply: dict, reaction: dict, threshold: float, view: TableState,
                n_events: int, names: list[str]) -> dict | None:
    """自分の手を採点し、理由と局面を付ける（コーチの評価が無い・選びようがない場面は None）。
    n_events: その時点の牌譜の通知の数（review の i = 最後の通知の番号）。"""
    review = evaluate(legal, coach_reply, reaction, threshold)
    if review is None:
        return None
    review.update(explain(view, legal["seat"], legal, review))
    review["i"] = n_events - 1
    review["kyoku"] = kyoku_name("ESW".index(view.bakaze) * 4 + view.kyoku_num - 1, view.honba)
    review["junme"] = len(view.kawa[legal["seat"]]) + 1
    review["snapshot"] = snapshot(view, legal["seat"], names)
    return review


# ---------------------------------------------------------------- 自分の番
def reach_discard(queued: dict, legal: dict) -> dict | None:
    """リーチを宣言した時に選んでおいた牌を切る手（もう切れなければ None = 聞き直す）。"""
    if queued["pai"] in legal["discards"]:
        return {"type": "dahai", "actor": legal["seat"], "pai": queued["pai"],
                "tsumogiri": bool(queued["tsumogiri"]) and queued["pai"] == legal["tsumo_pai"]}
    return None


def forced_tsumogiri(view: TableState, legal: dict) -> dict | None:
    """リーチ後で、ツモ切りしかできない時の手（聞かずに切る）。それ以外は None。"""
    if view.riichi_accepted[legal["seat"]] and len(legal["discards"]) == 1 and not (
            legal["hora"] or legal["kan"] or legal["reach"] or legal["ryukyoku"] or legal["chi"] or legal["pon"]):
        pai = legal["discards"][0]
        return {"type": "dahai", "actor": legal["seat"], "pai": pai, "tsumogiri": pai == legal["tsumo_pai"]}
    return None


def build_prompt(legal: dict, view: TableState) -> dict:
    """画面に聞く時の「できる手」の一覧（prompt の legal）。"""
    seat = legal["seat"]
    return {
        "discards": legal["discards"],
        "tsumo_pai": legal["tsumo_pai"],
        "reach": legal["reach"] is not None,
        "riichi_discards": riichi_discards(view, seat) if legal["reach"] else [],
        "hora": None if legal["hora"] is None else ("tsumo" if legal["hora"]["target"] == seat else "ron"),
        "ryukyoku": legal["ryukyoku"] is not None,
        "pass": legal["pass"],
        "chi": [{"consumed": c["consumed"], "pai": c["pai"]} for c in legal["chi"]],
        "pon": [{"consumed": c["consumed"], "pai": c["pai"]} for c in legal["pon"]],
        "kan": [{"type": c["type"], "consumed": c["consumed"], "pai": c.get("pai")} for c in legal["kan"]],
        "tenpai": tenpai_info(legal, view),
    }


def hint_data(legal: dict, coach_reply: dict, settings: dict) -> dict | None:
    """打つ前のヒント（Miai の推奨）。設定のオン・オフにかかわらず送り、画面が settings["hint"] を見て出す
    （アシストのボタンで、手番の途中でも出し入れできるように）。

    best: 推奨の手、candidates: 上位 3 つの手、discards: 切る牌の上位 3 つ（打牌の中だけで比べた物。
    手牌の上の 🔻・▼ に使う）。
    """
    h = hint(legal, coach_reply)
    if not h:
        return None
    return {"best": slim_cand(h["best"]), "candidates": [slim_cand(c) for c in h["candidates"]],
            "discards": [slim_cand(c) for c in h["discards"]]}


def prompt_msg(pid: int, prompt: dict, hint: dict | None) -> dict:
    return {"t": "prompt", "id": pid, "legal": prompt, "hint": hint}


def tenpai_info(legal: dict, view: TableState) -> dict:
    """切るとテンパイになる牌ごとの、待ちの牌・残り枚数・フリテンかどうか（画面の待ち表示用）。

    テンパイになるかは先に mahjong のシャンテン数でふるい、待ちとフリテンは libriichi に聞く。
    """
    seat = legal["seat"]
    hand = view.hands[seat]
    n_melds = len(view.melds[seat])
    visible = visible_counts(view, seat)
    out: dict = {}
    for pai in legal["discards"]:
        rest = list(hand)
        rest.remove(pai)
        if shanten_of(counts34(rest), n_melds) != 0:
            continue
        try:
            st, _ = probe_state(view.events, seat, [{"type": "dahai", "actor": seat, "pai": pai, "tsumogiri": False}])
        except Exception:
            continue
        w = waits_of(st, visible)
        if w:
            out[pai] = w
    return out


def resolve_action(legal: dict, prompt: dict, a: dict) -> tuple[dict | None, dict | None]:
    """画面から来た選択を、卓に返す形にする。

    戻り値: (卓に返す手。できない選択は None, リーチの時に選んだ牌 {"pai","tsumogiri"}。リーチ以外は None)
    """
    seat = legal["seat"]
    kind = a.get("kind")
    try:
        if kind == "dahai":
            pai = a["pai"]
            if pai not in legal["discards"]:
                return None, None
            return {"type": "dahai", "actor": seat, "pai": pai,
                    "tsumogiri": bool(a.get("tsumogiri")) and pai == legal["tsumo_pai"]}, None
        if kind == "reach":
            if not legal["reach"] or a["pai"] not in prompt["riichi_discards"]:
                return None, None
            return legal["reach"], {"pai": a["pai"], "tsumogiri": bool(a.get("tsumogiri"))}
        if kind in ("chi", "pon", "kan"):
            return legal[kind][int(a["index"])], None
        if kind == "hora":
            return legal["hora"], None
        if kind == "ryukyoku":
            return legal["ryukyoku"], None
        if kind == "pass":
            return (NONE if legal["pass"] else None), None
    except (KeyError, IndexError, ValueError, TypeError):
        return None, None
    return None, None


# ---------------------------------------------------------------- 画面に送る形
def slim_cand(c: dict) -> dict:
    return {"kind": c["kind"], "tiles": c["tiles"], "text": c["text"], "q": round(c["q"], 3)}


def slim_review(r: dict) -> dict:
    """画面に送る形（候補は上位 3 つ＋自分の手）。一致・微差・悪手のどれでも上位 3 つを送る。"""
    def is_mine(c: dict) -> bool:
        return c["label"] == r["actual"]["label"] and c.get("kan_tile") == r["actual"].get("kan_tile")

    top = [dict(slim_cand(c), mine=is_mine(c)) for c in r["candidates"][:3]]
    return {
        "i": r.get("i"), "kyoku": r.get("kyoku"), "junme": r.get("junme"),
        "actual": slim_cand(r["actual"]), "best": slim_cand(r["best"]),
        "diff": r["diff"], "same": r["same"], "bad": r["bad"], "threshold": r["threshold"],
        "top": top, "n_candidates": len(r["candidates"]),
        "rank": next((n + 1 for n, c in enumerate(r["candidates"]) if is_mine(c)), None),
        "reasons": r.get("reasons", []), "facts": r.get("facts", {}),
        "llm": r.get("llm"), "llm_pending": bool(r.get("llm_pending")), "snapshot": r.get("snapshot"),
    }


# ---------------------------------------------------------------- 半荘の終わり・牌譜
def finish_record(record: dict, reviews: list[dict], settings: dict, play_mode: str | None = None) -> None:
    """牌譜に、コーチの評価と、その時の設定を足す。

    play_mode: この対局を打った AI の打ち方のモード（対局の始めに決めた物。対局中に設定を変えても変わらない）。
    無ければ今の設定。モードの無い牌譜（モードを選べるようになる前）はラス回避とみる（play_modes.record_mode）。
    """
    record["coach"] = reviews
    record["coach_engine"] = "miai"   # 評価値の目盛り（Miai の pt）。Mortal の頃の牌譜には無い（傾向では数えない）
    record["play_mode"] = play_modes.get(play_mode or settings.get("play_mode"))["key"]
    record["settings"] = {k: settings[k] for k in ("mode", "hint", "threshold")}


def game_end_msg(game_id: str, names: list[str], human_seat: int, record: dict, reviews: list[dict]) -> dict:
    return {
        "t": "game_end", "id": game_id, "names": names, "human": human_seat,
        "final_scores": record["final_scores"], "ranks": record["ranks"],
        "reviews": [slim_review(r) for r in reviews],
    }


def make_meta(game_id: str, record: dict) -> dict:
    """牌譜の一覧に出す小さい中身（<id>.meta.json）。"""
    coach = record.get("coach") or []
    return {
        "id": game_id, "started_at": record["started_at"], "names": record["names"],
        "human_seat": record.get("human_seat"), "final_scores": record["final_scores"], "ranks": record["ranks"],
        "kyokus": len(record["kyokus"]), "decisions": len(coach),
        "bad": sum(1 for r in coach if r["bad"]), "same": sum(1 for r in coach if r["same"]),
        "play_mode": play_modes.record_mode(record),
    }


def write_meta(path: Path, record: dict) -> None:
    """一覧用の小さいファイル（牌譜 <名前>.json の横に <名前>.meta.json）。"""
    meta = make_meta(path.stem, record)
    path.with_suffix(".meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def valid_game_id(game_id: str) -> bool:
    """牌譜の id として受け付けるか（フォルダの外を指させない）。"""
    return game_id.replace("-", "").replace("_", "").isalnum()


def read_game_metas(games_dir: Path) -> list[dict]:
    """フォルダの牌譜の一覧（<id>.meta.json を名前の逆順に。読めない物は飛ばす）。"""
    out = []
    if games_dir.exists():
        for p in sorted(games_dir.glob("*.meta.json"), reverse=True):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
    return out


def read_record(games_dir: Path, game_id: str) -> dict | None:
    """フォルダの牌譜 1 件（<id>.json）。無い・id がおかしい時は None。"""
    if not valid_game_id(game_id):
        return None
    p = games_dir / f"{game_id}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def sort_game_metas(metas: list[dict]) -> list[dict]:
    """牌譜の一覧の並び（PC 版の「<id>.meta.json のファイル名の逆順」と同じ。新しい物が上）。"""
    return sorted(metas, key=lambda m: (str(m.get("id", "")) + ".meta.json").lower(), reverse=True)


def game_detail(game_id: str, rec: dict) -> dict:
    """/api/games/{id} の中身。"""
    return {
        "id": game_id, "started_at": rec["started_at"], "names": rec["names"], "human_seat": rec.get("human_seat"),
        "final_scores": rec["final_scores"], "ranks": rec["ranks"],
        "kyokus": [{"n": n, "name": k["name"], "index": k["index"], "results": k["results"],
                    "scores_before": k["scores_before"], "scores_after": k["scores_after"]}
                   for n, k in enumerate(rec["kyokus"])],
        "reviews": [slim_review(r) for r in rec.get("coach") or []],
    }


TRENDS_READ = 80   # 傾向のために読む牌譜の数（新しい方から。Mortal の頃の物も混ざるので、数える上限より少し多め）


def trends_mode(query_value) -> str | None:
    """/api/trends?mode=... のモード（"all" や知らない値は None = すべてのモード）。"""
    return query_value if query_value in play_modes.KEYS else None


def kyoku_steps(rec: dict, n: int, reveal: int = 0) -> dict | None:
    """保存した牌譜の n 局目を、通知 1 つごとの卓の状態にする（見直し用。/api/games/{id}/kyoku/{n}）。
    n が範囲の外なら None。"""
    if not (0 <= n < len(rec["kyokus"])):
        return None
    start = rec["kyokus"][n]["index"]
    human = rec.get("human_seat")
    table = TableState()
    steps = []
    i = start
    while i < len(rec["events"]):
        ev = rec["events"][i]
        if ev["type"] in IN_GAME:
            table.apply(ev)
            steps.append({"i": i, "ev": ev if reveal else mask_event(ev, human if human is not None else -1),
                          "s": snapshot(table, human, rec["names"], reveal=bool(reveal))})
        elif ev["type"] == "end_kyoku":
            break
        i += 1
    return {"steps": steps, "results": rec["kyokus"][n]["results"], "name": rec["kyokus"][n]["name"]}


def status_body(state: dict, screens: int, data: str) -> dict:
    """/api/status の中身。data: "user" = 利用者の設定と牌譜 / "test" = 確認用のフォルダ。"""
    return {"phase": state.get("phase"), "screens": screens, "data": data}
