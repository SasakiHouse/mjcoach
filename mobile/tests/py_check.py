"""確かめ 3 の Python 側。同じ物を、PC の本物の libriichi と、Pyodide の中の代わり（mobile/py/libriichi）で動かす。

PC（本物の答えを作る。run_checks.py が呼ぶ）:
    python mobile/tests/py_check.py --gen
      → _cache/mjcore-check/pyapp/ に Pyodide に入れる物を並べ、
        _cache/mjcore-check/expected/py_expected.json に本物の答えを書く
Pyodide（check.html?suite=py が /app に置いて呼ぶ）:
    import py_check; py_check.run_in_browser("/expected/py_expected.json")

中身:
  1. RandomAgent 4 人の半荘（mjcoach.game.Game、種を指定）: events・kyokus・final_scores が本物と全部同じか
  2. API の形: 自動対局の牌譜を席ごとに PlayerState に流し、update の答えの repr・getter の型と値・
     encode_obs の mask と局面の数字（SHA-256）・validate_reaction の答え・エラーの型と文言が本物と同じか
  3. tests/ のテスト関数を pytest なしで呼ぶ（pytest が無ければ小さな代わりを使う）
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import traceback
from pathlib import Path

RANDOM_SEEDS = list(range(1, 13))        # 12 半荘
API_SEEDS = [1000, 1001]                 # logs/selfplay/selfplay_<seed>.json
TEST_MODULES = ["test_scoring", "test_scenarios", "test_progression", "test_view", "test_facts", "test_coach",
                "test_reference_replay"]

GETTERS = ["player_id", "kyoku", "honba", "kyotaku", "is_oya", "tehai", "akas_in_hand", "chis", "pons", "minkans",
           "ankans", "at_turn", "shanten", "waits", "last_cans", "can_w_riichi", "self_riichi_declared",
           "self_riichi_accepted", "at_furiten"]
METHODS = ["last_self_tsumo", "last_kawa_tile", "ankan_candidates", "kakan_candidates"]


def _norm(x):
    """JSON に通した形（タプルをリストに）"""
    return json.loads(json.dumps(x, ensure_ascii=False))


# ---------------------------------------------------------------- 1. でたらめ 4 人の半荘
def random_game(seed: int) -> dict:
    from mjcoach.agents import RandomAgent
    from mjcoach.game import Game

    agents = [RandomAgent(seed * 10 + i, name=f"R{i}") for i in range(4)]
    t0 = time.perf_counter()
    rec = Game(agents, seed=seed).run()
    dt = time.perf_counter() - t0
    return {
        "seed": seed, "seconds": dt, "n_events": len(rec["events"]), "n_decisions": len(rec["decisions"]),
        "events": _norm(rec["events"]), "kyokus": _norm(rec["kyokus"]), "final_scores": rec["final_scores"],
        "decisions": _norm(rec["decisions"]),
    }


# ---------------------------------------------------------------- 2. API の形
def _err(fn) -> str:
    try:
        r = fn()
        return "ok:" + repr(r)
    except BaseException as e:  # noqa: BLE001  PanicException は BaseException の子
        return f"{type(e).__name__}:{e}"


def _mask_bits(mask) -> int:
    bits = 0
    for i, m in enumerate(mask):
        if m:
            bits |= 1 << i
    return bits


def _probes(st, seat: int, cans) -> list[str]:
    from mjcoach.table import dumps

    out = [{"type": "none"}, {"type": "hora", "actor": seat, "target": seat},
           {"type": "hora", "actor": seat, "target": cans.target_actor}, {"type": "reach", "actor": seat},
           {"type": "ryukyoku"}, {"type": "dahai", "actor": seat, "pai": "1m", "tsumogiri": False}]
    t = st.last_self_tsumo()
    out.append({"type": "dahai", "actor": seat, "pai": t or "9s", "tsumogiri": True})
    for k in st.ankan_candidates():
        out.append({"type": "ankan", "actor": seat, "consumed": [k, k, k, k]})
    for k in st.kakan_candidates():
        out.append({"type": "kakan", "actor": seat, "pai": k, "consumed": [k, k, k]})
    return [_err(lambda r=r: st.validate_reaction(dumps(r))) for r in out]


def describe(st, cans, seat: int) -> str:
    """update のあとの PlayerState と答えを、型も含めて 1 行の文字列にする。"""
    parts = [type(cans).__name__, repr(cans)]
    for n in ("can_chi", "can_kan", "can_agari", "can_pass", "can_act"):
        v = getattr(cans, n)
        parts.append(f"{n}:{type(v).__name__}:{v!r}")
    for n in GETTERS:
        v = getattr(st, n)
        parts.append(f"{n}:{type(v).__name__}:{v!r}")
    for n in METHODS:
        v = getattr(st, n)()
        parts.append(f"{n}():{type(v).__name__}:{v!r}")
    if cans.can_act:
        for at_kan in ((False, True) if (cans.can_ankan or cans.can_kakan) else (False,)):
            obs, mask = st.encode_obs(4, at_kan)
            ob = obs.tobytes()
            parts.append(f"obs{int(at_kan)}:{tuple(obs.shape)}:{hashlib.sha256(ob).hexdigest()[:24]}"
                         f":mask:{len(mask)}:{_mask_bits(mask)}:{type(mask[0]).__name__}")
        # brief_info は本物でも局面によって panic する（デバッグ用の関数）。それも同じか比べる
        parts.append("brief:" + _err(lambda: hashlib.sha256(st.brief_info().encode()).hexdigest()[:16]))
        parts.append("probes:" + "/".join(_probes(st, seat, cans)))
    return "|".join(parts)


def api_trace(seed: int, root: Path) -> dict:
    from libriichi.state import PlayerState
    from mjcoach.table import dumps, mask_event

    events = json.loads((root / "logs" / "selfplay" / f"selfplay_{seed}.json").read_text(encoding="utf-8"))["events"]
    seats = []
    for seat in range(4):
        st = PlayerState(seat)
        lines = []
        for ev in events:
            cans = st.update(dumps(mask_event(ev, seat)))
            lines.append(describe(st, cans, seat))
        seats.append(lines)
    return {"seed": seed, "seats": seats}


def api_errors() -> list[str]:
    """エラーの型と文言（本物と同じか比べる）"""
    from libriichi.state import PlayerState

    start = {"type": "start_kyoku", "bakaze": "E", "dora_marker": "4s", "kyoku": 1, "honba": 0, "kyotaku": 0, "oya": 0,
             "scores": [25000] * 4,
             "tehais": [["?"] * 13, ["E", "4s", "6s", "5p", "3p", "5s", "2s", "9p", "S", "4p", "S", "W", "1p"],
                        ["?"] * 13, ["?"] * 13]}
    out = []
    for pid in (5, -1, 256):
        out.append(f"new({pid}) " + _err(lambda pid=pid: PlayerState(pid)))
    ps = PlayerState(1)
    out.append("encode_before_start " + _err(lambda: _mask_bits(ps.encode_obs(4, False)[1])))
    out.append("start " + _err(lambda: repr(ps.update(json.dumps(start)))))
    out.append("hora " + _err(lambda: ps.validate_reaction(json.dumps({"type": "hora", "actor": 1, "target": 1}))))
    out.append("void " + _err(lambda: ps.update('{"type":"dahai","actor":1,"pai":"1m","tsumogiri":false}')))
    out.append("bogus " + _err(lambda: ps.update('{"type":"bogus"}')))
    out.append("broken " + _err(lambda: ps.update('{"type":')))
    out.append("bytes " + type(_raise_type(lambda: ps.update(b'{"type":"none"}'))).__name__)
    out.append("v5 " + _err(lambda: ps.encode_obs(5, False)))
    out.append("v0 " + _err(lambda: ps.encode_obs(0, False)))
    c = ps.update('{"type":"tsumo","actor":1,"pai":"7s"}')
    out.append("after " + repr(c))
    out.append("setattr " + type(_raise_type(lambda: setattr(c, "can_discard", False))).__name__)
    out.append("bool " + repr(bool(c)))
    return out


def _raise_type(fn):
    try:
        fn()
    except BaseException as e:  # noqa: BLE001
        return e
    return None


# ---------------------------------------------------------------- 3. tests/ のテスト関数
class _Skipped(BaseException):
    pass


def _pytest_stub():
    """pytest の代わり（raises・approx・skip だけ）。Pyodide には pytest が無いので。"""
    import types

    m = types.ModuleType("pytest")

    class _Raises:
        def __init__(self, exc, match=None):
            self.exc, self.match = exc, match

        def __enter__(self):
            return self

        def __exit__(self, et, ev, tb):
            if et is None:
                raise AssertionError(f"DID NOT RAISE {self.exc}")
            if not issubclass(et, self.exc):
                return False
            if self.match is not None:
                import re
                assert re.search(self.match, str(ev)), (self.match, str(ev))
            return True

    class _Approx:
        def __init__(self, expected, rel=None, abs=None):  # noqa: A002
            self.e, self.rel, self.abs = expected, rel, abs

        def __eq__(self, other):
            rel = 1e-6 if self.rel is None else self.rel
            ab = 1e-12 if self.abs is None else self.abs
            return abs(other - self.e) <= max(rel * abs(self.e), ab)

        def __repr__(self):
            return f"approx({self.e})"

    def skip(msg=""):
        raise _Skipped(msg)

    m.raises = _Raises
    m.approx = _Approx
    m.skip = skip
    m.Skipped = _Skipped
    return m


def run_tests(app: Path, modules=TEST_MODULES) -> dict:
    import importlib

    if str(app / "tests") not in sys.path:
        sys.path.insert(0, str(app / "tests"))
    try:
        import pytest  # noqa: F401
    except ImportError:
        sys.modules["pytest"] = _pytest_stub()
    out = {}
    for name in modules:
        t0 = time.perf_counter()
        try:
            mod = importlib.import_module(name)
        except BaseException as e:  # noqa: BLE001
            out[name] = {"import_error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:]}
            continue
        passed, failed, skipped = [], [], []
        for fn_name in sorted(n for n in dir(mod) if n.startswith("test_") and callable(getattr(mod, n))):
            try:
                getattr(mod, fn_name)()
                passed.append(fn_name)
            except BaseException as e:  # noqa: BLE001
                if type(e).__name__ in ("Skipped", "_Skipped"):
                    skipped.append(fn_name)
                else:
                    failed.append([fn_name, f"{type(e).__name__}: {e}"[:400], traceback.format_exc()[-1200:]])
        out[name] = {"passed": passed, "failed": failed, "skipped": skipped,
                     "seconds": round(time.perf_counter() - t0, 2)}
    return out


# ---------------------------------------------------------------- PC: 本物の答えを作る
def gen() -> None:
    here = Path(__file__).resolve().parent
    proj = here.parents[1]
    check = proj / "_cache" / "mjcore-check"
    app = check / "pyapp"
    build_app_dir(proj, app)
    sys.path[:0] = [str(app), str(proj / "vendor" / "Mortal" / "mortal")]
    import libriichi  # noqa: F401  本物（vendor/Mortal/mortal/libriichi.pyd）
    assert Path(libriichi.__file__).suffix == ".pyd", libriichi.__file__
    t0 = time.perf_counter()
    games = [random_game(s) for s in RANDOM_SEEDS]
    t1 = time.perf_counter()
    api = [api_trace(s, app) for s in API_SEEDS]
    errors = api_errors()
    t2 = time.perf_counter()
    tests = run_tests(app)
    t3 = time.perf_counter()
    exp = {"random": games, "api": api, "errors": errors, "tests": tests,
           "seconds": {"random": t1 - t0, "api": t2 - t1, "tests": t3 - t2},
           "python": sys.version.split()[0]}
    out = check / "expected" / "py_expected.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(exp, ensure_ascii=False), encoding="utf-8")
    ok = sum(len(v.get("passed", [])) for v in tests.values())
    bad = {k: [f[0] for f in v.get("failed", [])] or v.get("import_error") for k, v in tests.items()
           if v.get("failed") or v.get("import_error")}
    print(f"PC (real libriichi): {len(games)} games {t1 - t0:.1f}s "
          f"({sum(g['n_events'] for g in games)} events), api {t2 - t1:.1f}s, tests passed {ok}, failed {bad}")
    print("wrote", out)


def build_app_dir(proj: Path, app: Path) -> None:
    """Pyodide に入れる物（libriichi の代わり以外）を app に並べる。PC の答え作りも同じ物を使う。"""
    import shutil

    snap = proj / "_cache" / "mjcore-check" / "snapshot"
    if app.exists():
        shutil.rmtree(app)
    (app / "logs" / "selfplay").mkdir(parents=True)
    site = proj / ".venv" / "Lib" / "site-packages"
    for f in sorted((site / "mahjong").rglob("*.py")):
        dst = app / f.relative_to(site)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
    for sub in ("mjcoach", "tests"):
        for f in sorted((snap / sub).glob("*.py")):
            dst = app / sub / f.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)
    ref = app / "tests" / "reference_logs"
    ref.mkdir()
    for f in sorted((proj / "tests" / "reference_logs").glob("*_a.json.gz")):
        shutil.copy2(f, ref / f.name)
    for s in sorted(set(API_SEEDS) | {1000}):
        shutil.copy2(proj / "logs" / "selfplay" / f"selfplay_{s}.json", app / "logs" / "selfplay" / f"selfplay_{s}.json")
    # py_check.py と libriichi の代わりは、zip を作る時に足す（run_checks.py）


# ---------------------------------------------------------------- Pyodide: 本物の答えと比べる
def _first_diff(a: list, b: list):
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i, x, y
    if len(a) != len(b):
        n = min(len(a), len(b))
        return n, (a[n] if n < len(a) else None), (b[n] if n < len(b) else None)
    return None


def _wrap_timer(bridge, acc: dict):
    """JS の橋渡し役の呼び出しごとの時間を測る（libriichi の中＋JS との行き来）。"""
    class Timed:
        def __getattr__(self, name):
            fn = getattr(bridge, name)

            def call(*a):
                t = time.perf_counter()
                try:
                    return fn(*a)
                finally:
                    k = acc.setdefault(name, [0, 0.0])
                    k[0] += 1
                    k[1] += time.perf_counter() - t
            return call
    return Timed()


def run_in_browser(expected_path: str) -> str:
    import libriichi

    app = Path(__file__).resolve().parent      # zip を広げた所（py_check.py は zip の根にある）
    res: dict = {"python": sys.version.split()[0], "libriichi": libriichi.__file__}
    exp = json.loads(Path(expected_path).read_text(encoding="utf-8"))
    res["pc_python"] = exp.get("python")

    # 1. でたらめ 4 人の半荘
    rg = {"games": 0, "same": 0, "events": 0, "mismatches": [], "seconds": [], "per_event_ms": []}
    for e in exp["random"]:
        g = random_game(e["seed"])
        rg["games"] += 1
        rg["events"] += g["n_events"]
        rg["seconds"].append(round(g["seconds"], 3))
        rg["per_event_ms"].append(round(g["seconds"] * 1000 / max(1, g["n_events"]), 3))
        same = True
        for key in ("events", "kyokus", "final_scores", "decisions"):
            if g[key] != e[key]:
                same = False
                d = _first_diff(g[key], e[key]) if isinstance(g[key], list) else None
                rg["mismatches"].append({"seed": e["seed"], "key": key, "first_diff": repr(d)[:1500]})
        rg["same"] += same
    # 1 半荘だけ、libriichi の呼び出しの時間を別に測る
    acc: dict = {}
    real = libriichi.core()
    libriichi.use_core(_wrap_timer(real, acc))
    try:
        g = random_game(exp["random"][0]["seed"])
    finally:
        libriichi.use_core(real)
    rg["profile"] = {"seconds": round(g["seconds"], 3), "events": g["n_events"],
                     "calls": {k: {"n": v[0], "ms": round(v[1] * 1000, 1)} for k, v in sorted(acc.items())},
                     "libriichi_share": round(sum(v[1] for v in acc.values()) / g["seconds"], 3)}
    res["random"] = rg

    # 2. API の形
    ap = {"lines": 0, "same": 0, "mismatches": []}
    for e in exp["api"]:
        got = api_trace(e["seed"], app)
        for seat in range(4):
            for i, (x, y) in enumerate(zip(got["seats"][seat], e["seats"][seat])):
                ap["lines"] += 1
                if x == y:
                    ap["same"] += 1
                elif len(ap["mismatches"]) < 10:
                    ap["mismatches"].append({"seed": e["seed"], "seat": seat, "i": i, "got": x[:2000], "want": y[:2000]})
            if len(got["seats"][seat]) != len(e["seats"][seat]):
                ap["mismatches"].append({"seed": e["seed"], "seat": seat, "len": [len(got["seats"][seat]),
                                                                                   len(e["seats"][seat])]})
    errs = api_errors()
    ap["errors_same"] = errs == exp["errors"]
    if not ap["errors_same"]:
        ap["errors_diff"] = [[x, y] for x, y in zip(errs, exp["errors"]) if x != y]
    res["api"] = ap

    # 3. テスト関数
    tests = run_tests(app)
    res["tests"] = {k: {"passed": len(v.get("passed", [])), "failed": v.get("failed", []),
                        "skipped": v.get("skipped", []), "import_error": v.get("import_error"),
                        "trace": v.get("trace"),
                        "pc_passed": len(exp["tests"].get(k, {}).get("passed", [])),
                        "seconds": v.get("seconds")} for k, v in tests.items()}
    res["all_ok"] = (rg["same"] == rg["games"] and not rg["mismatches"] and ap["same"] == ap["lines"]
                     and not ap["mismatches"] and ap["errors_same"]
                     and all(not v["failed"] and not v["import_error"] and v["passed"] == v["pc_passed"]
                             for v in res["tests"].values()))
    return json.dumps(res, ensure_ascii=False)


if __name__ == "__main__":
    if "--gen" in sys.argv:
        gen()
    else:
        print(__doc__)
