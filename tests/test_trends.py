"""傾向（mjcoach.trends）: 判断を場面に分け、ずれ方と弱いところを出す。"""
from mjcoach import trends


def cand(kind, text="", q=0.0):
    return {"kind": kind, "tiles": [], "text": text or kind, "q": q, "label": kind}


def review(kinds, actual, best, diff, *, threats=(), fa=None, fb=None, i=10, bad=None):
    a = cand(actual, f"{actual}-a")
    b = a if actual == best and diff == 0 else cand(best, f"{best}-b")
    return {"i": i, "kyoku": "東1局", "junme": 5, "candidates": [cand(k) for k in kinds],
            "actual": a, "best": b, "diff": diff, "same": diff == 0 and actual == best,
            "bad": (diff >= 0.3) if bad is None else bad, "reasons": ["理由"],
            "facts": {"threats": list(threats), "actual": fa or {}, "best": fb or {}}}


def rec(reviews, engine="miai", started="2026-12-18T10:00:00", play_mode=None):
    r = {"coach_engine": engine, "started_at": started, "coach": reviews,
         "kyokus": [{"index": 0}, {"index": 50}]}
    if play_mode is not None:
        r["play_mode"] = play_mode
    return r


def test_category_and_pattern():
    r = review(["dahai", "reach"], "dahai", "reach", 0.5)
    assert trends.category(r) == "riichi" and trends.pattern(r, "riichi") == "riichi_skip"
    r = review(["pass", "pon"], "pass", "pon", 0.4)
    assert trends.category(r) == "call" and trends.pattern(r, "call") == "call_skip"
    r = review(["pass", "hora"], "pass", "hora", 1.0)
    assert trends.category(r) == "agari" and trends.pattern(r, "agari") == "agari_skip"
    r = review(["dahai"], "dahai", "dahai", 0.4, threats=["下家のリーチ"],
               fa={"danger": [{"rank": 4.0}]}, fb={"danger": [{"rank": 0.0}]})
    assert trends.category(r) == "push" and trends.pattern(r, "push") == "push_over"
    r = review(["dahai"], "dahai", "dahai", 0.2, fa={"shanten": 2, "ukeire": 20}, fb={"shanten": 1, "ukeire": 10})
    assert trends.category(r) == "build" and trends.pattern(r, "build") == "build_back"
    r = review(["dahai"], "dahai", "dahai", 0.0)
    assert trends.pattern(r, trends.category(r)) is None


def test_analyze_weak_and_examples():
    riichi = [review(["dahai", "reach"], "dahai", "reach", 0.6, i=60 + n) for n in range(5)]
    build = [review(["dahai"], "dahai", "dahai", 0.0) for _ in range(10)]
    old = rec([review(["dahai", "reach"], "dahai", "reach", 9.0)], engine=None)
    out = trends.analyze([("g2", rec(riichi + build)), ("g1", old)])
    assert out["games"] == 1 and out["skipped_old"] == 1 and out["decisions"] == 15
    assert out["weak"] == ["riichi"]
    c = next(c for c in out["categories"] if c["key"] == "riichi")
    assert c["n"] == 5 and c["same_rate"] == 0 and c["bad"] == 5
    assert c["patterns"][0]["key"] == "riichi_skip"
    ex = c["examples"][0]
    assert ex["game"] == "g2" and ex["kyoku_n"] == 1 and ex["i"] >= 60
    assert len(c["examples"]) == trends.N_EXAMPLES


def test_analyze_needs_min_decisions():
    few = [review(["pass", "pon"], "pass", "pon", 2.0) for _ in range(trends.MIN_DECISIONS - 1)]
    out = trends.analyze([("g", rec(few))])
    assert out["weak"] == [] and out["decisions"] == len(few)


def test_analyze_empty():
    out = trends.analyze([])
    assert out["decisions"] == 0 and out["same_rate"] is None and out["categories"] == []


def test_finish_record_marks_engine():
    from mjcoach import session_core as core
    from mjcoach.settings import DEFAULTS
    r = {}
    core.finish_record(r, [], dict(DEFAULTS))
    assert r["coach_engine"] == trends.ENGINE


def test_finish_record_stores_play_mode():
    from mjcoach import session_core as core
    from mjcoach.settings import DEFAULTS
    r = {}
    core.finish_record(r, [], dict(DEFAULTS))
    assert r["play_mode"] == "standard"                       # 渡さなければ今の設定
    r = {}
    core.finish_record(r, [], dict(DEFAULTS, play_mode="raw"), "top2")
    assert r["play_mode"] == "top2"                           # 対局の始めに決めたモード
    r.update(started_at="x", names=[], final_scores=[], ranks=[], kyokus=[])
    assert core.make_meta("g", r)["play_mode"] == "top2"


def test_analyze_per_play_mode():
    """モードで絞る。モードの無い牌譜はラス回避（ボット C で打っていた頃）として数える。"""
    a = rec([review(["dahai", "reach"], "dahai", "reach", 0.6)], play_mode="standard")
    b = rec([review(["pass", "pon"], "pass", "pon", 0.4)] * 2, play_mode="raw")
    legacy = rec([review(["dahai"], "dahai", "dahai", 0.0)] * 3)
    old = rec([review(["dahai"], "dahai", "dahai", 1.0)], engine=None)
    games = [("g4", a), ("g3", b), ("g2", legacy), ("g1", old)]
    all_ = trends.analyze(games)
    assert all_["play_mode"] == "all" and all_["games"] == 3 and all_["decisions"] == 6
    assert all_["mode_games"] == {"standard": 1, "top": 0, "top2": 0, "avoid4": 1, "raw": 1}
    std = trends.analyze(games, "standard")
    assert std["play_mode"] == "standard" and std["games"] == 1 and std["decisions"] == 1
    assert std["mode_games"] == all_["mode_games"] and std["skipped_old"] == 1
    las = trends.analyze(games, "avoid4")
    assert las["games"] == 1 and las["decisions"] == 3 and [c["key"] for c in las["categories"]] == ["build"]
    assert trends.analyze(games, "top")["decisions"] == 0
    from mjcoach import session_core as core
    assert core.trends_mode("raw") == "raw" and core.trends_mode("all") is None and core.trends_mode("x") is None


def test_peeked_reviews_are_not_counted():
    # 相手の手牌を見ながら打った手（peeked）は数えず、数だけ返す
    seen = review(["dahai", "reach"], "dahai", "reach", 0.5)
    seen["peeked"] = True
    out = trends.analyze([("g1", rec([seen, review(["dahai"], "dahai", "dahai", 0.0)]))])
    assert out["decisions"] == 1 and out["skipped_peeked"] == 1
