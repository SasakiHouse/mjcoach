"""理由の文（facts.explain）を、たくさんの局面でまとめて確かめる。

使い方（プロジェクトのフォルダで、先に . .\\scripts\\env.ps1 を読み込む）:

  python scripts\\reasons_check.py collect [半荘の数=40] [局面の数=300]
      logs\\selfplay\\ の自動対局の牌譜を、コーチ役の Miai（4 席ぶん同時に起こす）で
      もう一度評価し、「Miai の最善手より評価値が 0.3 pt 以上低い別の合法手を選んだことにする」局面を集める。
      打牌・リーチ・鳴き（と、あれば和了の見逃し・槓）が混ざるように選ぶ。
      結果は _cache\\reasons_check\\positions.json（次の check は Miai なしで何度でも動く）。
      ついでに、牌譜に保存されている評価値（decisions の meta）とコーチの評価値が同じかも数える。

  python scripts\\reasons_check.py check [--before _cache\\reasons_check\\facts_before.py] [--read 20]
      集めた局面ごとに、卓を再生して explain を呼び、次を数える:
        - 例外（explain の中で事実の計算に失敗した数も）
        - 「評価値の差のみ」の割合（--before を付けると、直す前の facts.py と並べる）
        - explain 1 回の時間（中央値と最大）
        - 文の数字の食い違い（機械で見る。下の check_text）
      --read N: 自分で読むための N 件を _cache\\reasons_check\\read_sample.md に書く（局面と理由を並べる）。
      全件の理由は _cache\\reasons_check\\all_reasons.md。

直す時の流れ: facts.py を直す → check を流す → 食い違い 0・例外 0 を確かめる → read_sample.md を読む。
"""
from __future__ import annotations

import importlib.util
import json
from collections import Counter
import random
import re
import statistics
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJ))

from mjcoach import facts as facts_mod  # noqa: E402
from mjcoach import llm  # noqa: E402
from mjcoach.coach import _find, candidates, evaluate  # noqa: E402
from mjcoach.legal import legal_actions  # noqa: E402
from mjcoach.table import IN_GAME, TableState, mask_event  # noqa: E402
from mjcoach.tiles import counts34, dora_of, idx34, ja, short, MJAI_TILES  # noqa: E402

OUT_DIR = PROJ / "_cache" / "reasons_check"
POS_FILE = OUT_DIR / "positions.json"
FALLBACK = "評価値の差のみ"
GAP = 0.3   # Miai の評価値（pt）。Mortal の頃は 2.0


# ---------------------------------------------------------------- collect
def _category(best: dict, alt: dict) -> str:
    kinds = {best["kind"], alt["kind"]}
    if "hora" in kinds:
        return "hora"
    if "reach" in kinds:
        return "reach"
    if kinds & {"chi", "pon", "pass"}:
        return "call"
    if "kan" in kinds:
        return "kan"
    return "dahai"


def _choose_alt(cands: list[dict], best: dict) -> dict | None:
    """評価値が best より GAP 以上低い候補のうち、差が一番小さいもの（いちばん「惜しい」悪手）。
    best と種類が違う候補（リーチ・鳴き・見送り・和了・槓）があれば、そちらを優先する（種類が混ざるように）。"""
    alts = [c for c in cands if best["q"] - c["q"] >= GAP]
    if not alts:
        return None
    pool = [c for c in alts if c["kind"] != best["kind"]] or alts
    return min(pool, key=lambda c: best["q"] - c["q"])


def collect(n_games: int, n_pos: int) -> None:
    from mjcoach.miai import MiaiProcess

    files = sorted((PROJ / "logs" / "selfplay").glob("selfplay_*.json"))[:n_games]
    found: list[dict] = []
    meta_same = meta_diff = 0
    t0 = time.perf_counter()
    for gi, path in enumerate(files):
        rec = json.loads(path.read_text(encoding="utf-8"))
        events = rec["events"]
        stored = {(d["i"], d["seat"]): d.get("meta") for d in rec.get("decisions", [])}
        coaches = [MiaiProcess(s, tag="rcheck") for s in range(4)]
        table = None
        try:
            for i, ev in enumerate(events):
                for s in range(4):
                    coaches[s].send(mask_event(ev, s))
                replies = [c.recv() for c in coaches]
                if ev["type"] == "start_kyoku":
                    table = TableState()
                if ev["type"] not in IN_GAME or table is None:
                    continue
                table.apply(ev)
                for s in range(4):
                    legal = legal_actions(table, s)
                    if legal is None:
                        continue
                    reply = replies[s]
                    meta = reply.get("meta")
                    sm = stored.get((i, s))
                    if sm is not None and meta is not None and "q_values" in sm:
                        same = sm.get("mask_bits") == meta.get("mask_bits") and all(
                            abs(x - y) < 1e-3 for x, y in zip(sm["q_values"], meta.get("q_values", [])))
                        meta_same += same
                        meta_diff += not same
                    cands = candidates(legal, meta)
                    if len(cands) < 2:
                        continue
                    best = _find(cands, {k: v for k, v in reply.items() if k != "meta"}) or cands[0]
                    alt = _choose_alt(cands, best)
                    if alt is None:
                        continue
                    found.append({
                        "game": path.name, "i": i, "seat": s, "reply": reply, "alt": alt["action"],
                        "category": _category(best, alt), "diff": round(best["q"] - alt["q"], 4),
                    })
        finally:
            for c in coaches:
                c.kill()
        print(f"{gi + 1}/{len(files)} {path.name}: 候補 {len(found)} 件（{time.perf_counter() - t0:.0f} 秒）", flush=True)

    rng = random.Random(0)
    by_cat: dict[str, list[dict]] = {}
    for p in found:
        by_cat.setdefault(p["category"], []).append(p)
    quota = {"reach": 50, "call": 60, "hora": 10, "kan": 10}
    chosen: list[dict] = []
    for cat, q in quota.items():
        pool = by_cat.get(cat, [])
        chosen += rng.sample(pool, min(q, len(pool)))
    chosen = chosen[:n_pos]
    rest = max(0, n_pos - len(chosen))
    pool = by_cat.get("dahai", [])
    chosen += rng.sample(pool, min(rest, len(pool)))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    POS_FILE.write_text(json.dumps({"positions": chosen, "found": {k: len(v) for k, v in by_cat.items()},
                                    "meta_same": meta_same, "meta_diff": meta_diff}, ensure_ascii=False), encoding="utf-8")
    print("見つけた候補:", {k: len(v) for k, v in by_cat.items()})
    print("選んだ局面:", {c: sum(1 for p in chosen if p["category"] == c) for c in by_cat})
    print(f"牌譜に保存された評価値とコーチの評価値: 一致 {meta_same} / 不一致 {meta_diff}")
    print(f"保存: {POS_FILE}")


# ---------------------------------------------------------------- check
def _load_facts_module(path: Path):
    spec = importlib.util.spec_from_file_location("mjcoach._facts_before", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _replay_to(events: list[dict], index: int) -> TableState:
    start = max(k for k in range(index + 1) if events[k]["type"] == "start_kyoku")
    table = TableState()
    for ev in events[start:index + 1]:
        if ev["type"] in IN_GAME:
            table.apply(ev)
    return table


# 牌の名前。字牌は「真ん中」「手の中」などの言葉と区別するため、前が区切り（空白・・・（・行頭）の時だけ
_TILE_RE = re.compile(r"赤?(\d[萬筒索])|(?:(?<=[ ・（:])|^)(東|南|西|北|白|發|中)(?=[ ・（）。、をはがのでな]|$)")
_JA2IDX = {ja(t): idx34(t) for t in MJAI_TILES[:34]}
_NAME = r"(?:\d[萬筒索]|東|南|西|北|白|發|中)"
CHECKS: Counter = Counter()   # 機械の検査が何回走ったか（検査が空振りしていないかを見る）


def check_text(table: TableState, seat: int, review: dict, ex: dict) -> list[str]:
    """理由の文の数字・牌が局面と合っているかを、facts とは別に数え直して確かめる。食い違いの一覧を返す。"""
    problems: list[str] = []
    reasons = ex.get("reasons") or []
    fa = (ex.get("facts") or {}).get("actual") or {}
    fb = (ex.get("facts") or {}).get("best") or {}
    hand = table.hands[seat]
    vis = facts_mod.visible_counts(table, seat)
    # 局面にある牌（手・副露・河・ドラ表示とドラ）と、手の牌の ±2（待ちや受け入れに出てくる）
    known = set(idx34(t) for t in hand)
    for s in range(4):
        known |= {idx34(t) for m in table.melds[s] for t in m.tiles}
        known |= {idx34(k["pai"]) for k in table.kawa[s]}
    known |= {idx34(m) for m in table.dora_markers} | {idx34(dora_of(m)) for m in table.dora_markers}
    near = set()
    for t in set(idx34(x) for x in hand):
        if t < 27:
            for d in (-2, -1, 1, 2):
                u = t + d
                if 0 <= u < 27 and u // 9 == t // 9:
                    near.add(u)
    # 改良の牌は手から遠い牌（字牌など）もありうるので、facts に出した改良の牌も「局面にある牌」に入れる
    # （改良の牌そのものの正しさは tests\test_coach.py の手計算のテストで見る）
    for f in (fa, fb):
        known |= {idx34(t) for t, _ in (f.get("improve") or {}).get("tiles", [])}
        known |= {idx34(t) for t in (f.get("improve") or {}).get("best", {})}

    def kinds_total(tiles: list) -> tuple[int, int]:
        return sum(1 for _, left in tiles if left > 0), sum(left for _, left in tiles)

    for r in reasons:
        for m in _TILE_RE.finditer(r):
            CHECKS["牌の名前"] += 1
            t = _JA2IDX.get(m.group(1) or m.group(2))
            if t is None or (t not in known and t not in near):
                problems.append(f"局面に無い牌 {m.group(0)}: {r}")
        # 「X（残り N 枚）」の N は、見えていない枚数と同じ
        for m in re.finditer(rf"({_NAME})（残り (\d+) 枚）", r):
            CHECKS["牌ごとの残り枚数"] += 1
            t = _JA2IDX[m.group(1)]
            if int(m.group(2)) != max(0, 4 - vis[t]):
                problems.append(f"残り枚数が違う {m.group(0)}（数え直すと {max(0, 4 - vis[t])}）: {r}")
        # 「A・B の残り N 枚」（待ち）の N は、A と B の見えていない枚数の合計
        for m in re.finditer(rf"((?:{_NAME}・)*{_NAME}) の残り (\d+) 枚", r):
            CHECKS["待ちの残り枚数"] += 1
            ts = [_JA2IDX[x] for x in m.group(1).split("・")]
            n = sum(max(0, 4 - vis[t]) for t in ts)
            if int(m.group(2)) != n:
                problems.append(f"待ちの残り枚数が違う {m.group(0)}（数え直すと {n}）: {r}")
        # 「受け入れは自分 K 種 U 枚、推奨 K 種 U 枚」は facts の受け入れと同じ
        for m in re.finditer(r"受け入れは自分 (\d+) 種 (\d+) 枚、推奨 (\d+) 種 (\d+) 枚", r):
            CHECKS["受け入れの種類と枚数"] += 1
            got = tuple(int(x) for x in m.groups())
            want = kinds_total(fa.get("ukeire_tiles") or []) + kinds_total(fb.get("ukeire_tiles") or [])
            if got != want:
                problems.append(f"受け入れの数が facts と違う（facts: {want}）: {r}")
        # 「入れ替え後の受け入れは平均 自分 X 枚・推奨 Y 枚」は facts の改良と同じ。「差が大きいのは T を引いた時」の
        # T は、推奨の形の方が多く持てる牌
        for m in re.finditer(r"入れ替え後の受け入れは平均 自分 ([\d.]+) 枚・推奨 ([\d.]+) 枚", r):
            CHECKS["改良の平均"] += 1
            ia, ib = fa.get("improve") or {}, fb.get("improve") or {}
            if (float(m.group(1)), float(m.group(2))) != (ia.get("avg"), ib.get("avg")):
                problems.append(f"改良の数が facts と違う（facts: {ia.get('avg')} / {ib.get('avg')}）: {r}")
            g = re.search(rf"差が大きいのは ((?:{_NAME}・)*{_NAME}) を引いた時", r)
            if g:
                for x in g.group(1).split("・"):
                    CHECKS["改良の差が大きい牌"] += 1
                    t = MJAI_TILES[_JA2IDX[x]]
                    if not (ib.get("best", {}).get(t, -1) > ia.get("best", {}).get(t, 10 ** 6)):
                        problems.append(f"差が大きい牌 {x} で推奨の方が多くない: {r}")
        # 「戻す手で、受け入れは K 種 U 枚。自分の X 切りは … で K 種 U 枚」
        for m in re.finditer(r"戻す手で、受け入れは (\d+) 種 (\d+) 枚。自分の .+? 切りは .+? で (\d+) 種 (\d+) 枚", r):
            CHECKS["戻す手の受け入れ"] += 1
            got = (int(m.group(3)), int(m.group(4)), int(m.group(1)), int(m.group(2)))
            want = kinds_total(fa.get("ukeire_tiles") or []) + kinds_total(fb.get("ukeire_tiles") or [])
            if got != want:
                problems.append(f"受け入れの数が facts と違う（facts: {want}）: {r}")
        # 「受け入れ N 枚」「待ち N 枚」の N は、facts のどれかの受け入れと同じ
        for m in re.finditer(r"(?:受け入れ|待ち) (\d+) 枚", r):
            CHECKS["受け入れ・待ちの枚数"] += 1
            if int(m.group(1)) not in {fa.get("ukeire"), fb.get("ukeire")}:
                problems.append(f"受け入れの枚数が facts に無い {m.group(0)}: {r}")
        # シャンテン数の言葉は、facts のどれか（打牌前・自分の手・推奨の手）と同じ
        allowed = {fa.get("shanten"), fb.get("shanten"), fa.get("shanten_before"), fb.get("shanten_before"),
                   fa.get("shanten_now"), fb.get("shanten_now")}
        for x in fa.get("chiitoi") or {}, fb.get("chiitoi") or {}:
            allowed |= {x.get("before"), x.get("after")}
        for m in re.finditer(r"(\d+)シャンテン", r):
            CHECKS["シャンテン数"] += 1
            if int(m.group(1)) not in allowed:
                problems.append(f"シャンテン数が facts に無い {m.group(0)}: {r}")
        # 「推奨の X」の X は推奨の手の牌（打牌どうしの時）
        if fb.get("kind") == "dahai" and fb.get("pai"):
            for m in re.finditer(r"推奨の (赤?(?:\d[萬筒索]|東|南|西|北|白|發|中))", r):
                CHECKS["推奨の牌"] += 1
                if m.group(1) != ja(fb["pai"]):
                    problems.append(f"推奨の牌が違う {m.group(0)}（推奨は {ja(fb['pai'])}）: {r}")
        # 「現物は N 枚」は数え直した枚数と同じ
        for m in re.finditer(r"(下家|対面|上家)(?:（親）)?の(?:リーチ|\d副露).*?現物は (\d+) 枚", r):
            o = next((x for x in range(4) if facts_mod.REL.get((x - seat) % 4) == m.group(1)), None)
            if o is not None:
                CHECKS["現物の枚数"] += 1
                g = facts_mod.safe_tiles(table, seat, o)
                n = sum(1 for t in hand if idx34(t) in g)
                if n != int(m.group(2)):
                    problems.append(f"現物の枚数が違う（数え直すと {n}）: {r}")
    return problems


def _reason_kind(x: str) -> str:
    """理由の文を、集計用の種類に分ける（facts.py の文の形に合わせた目安）。"""
    rules = [
        ("評価値の差のみ", "評価値の差のみ"), ("参考: 切った", "参考（牌の素性）"), ("参考: 受け入れ", "参考（受け入れの牌）"),
        ("参考:", "参考（その他）"), ("点数状況", "点数状況"), ("和了れる", "和了"), ("押す手", "危険度（押す）"),
        ("他家のリーチ", "他家のリーチ"), ("無筋", "危険度"), ("現物", "危険度"), ("字牌（", "危険度"),
        ("に戻る。推奨はリーチ", "シャンテン数（何を崩したか）"), ("リーチ", "リーチ・ダマ"),
        ("に戻る。推奨は", "シャンテン数（何を崩したか）"), ("に戻る。推奨の", "シャンテン数（何を崩したか）"),
        ("戻す手", "推奨がシャンテン数を戻す"), ("でも手が進む", "受け入れの牌"), ("待ちは", "待ち"),
        ("入れ替え後の受け入れ", "改良"),("無筋", "危険度"), ("現物", "危険度"), ("押す手", "危険度（押す）"),
        ("ドラ", "ドラ"), ("役牌", "役牌"), ("タンヤオ", "タンヤオの形"), ("が無くなる", "色が無くなる"),
        ("七対子", "七対子"), ("小さな差", "受け入れ（小さな差）"), ("鳴", "鳴き"), ("ポン", "鳴き"), ("チー", "鳴き"),
        ("槓", "槓"), ("テンパイした時の待ち", "待ちの平均"), ("ロン", "打点"),
    ]
    for key, name in rules:
        if key in x:
            return name
    return "その他"


def _describe_position(table: TableState, seat: int) -> list[str]:
    lines = [f"- 手: {short(table.hands[seat])}" + (f"　副露: {' / '.join(short(m.tiles) for m in table.melds[seat])}" if table.melds[seat] else "")]
    lines.append(f"- 場風 {ja(table.bakaze)}・自風 {ja(table.jikaze(seat))}・ドラ {'・'.join(ja(dora_of(m)) for m in table.dora_markers)}・残り {table.tiles_left} 枚")
    for o in range(4):
        name = "自分" if o == seat else facts_mod.REL[(o - seat) % 4]
        oya = "（親）" if o == table.oya else ""
        riichi = "【リーチ】" if table.riichi_declared[o] else ""
        melds = ("　副露: " + " / ".join(short(m.tiles) for m in table.melds[o])) if table.melds[o] else ""
        lines.append(f"- {name}{oya}{riichi} 河: {' '.join(ja(k['pai']) for k in table.kawa[o])}{melds}")
    return lines


def check(before: Path | None, n_read: int) -> None:
    data = json.loads(POS_FILE.read_text(encoding="utf-8"))
    positions = data["positions"]
    old_mod = _load_facts_module(before) if before else None
    games: dict[str, list[dict]] = {}
    stats = {"n": 0, "exc": 0, "inner_err": 0, "fallback_new": 0, "fallback_old": 0, "problems": 0}
    times: list[float] = []
    rows: list[dict] = []
    for p in positions:
        if p["game"] not in games:
            games[p["game"]] = json.loads((PROJ / "logs" / "selfplay" / p["game"]).read_text(encoding="utf-8"))["events"]
        events = games[p["game"]]
        table = _replay_to(events, p["i"])
        seat = p["seat"]
        legal = legal_actions(table, seat)
        review = evaluate(legal, p["reply"], p["alt"], GAP)
        stats["n"] += 1
        try:
            t0 = time.perf_counter()
            ex = facts_mod.explain(table, seat, legal, review)
            times.append(time.perf_counter() - t0)
        except Exception as e:  # explain 自体は例外を外に出さないはず
            stats["exc"] += 1
            rows.append({"p": p, "error": repr(e)})
            continue
        if ex.get("error"):
            stats["inner_err"] += 1
        new_fb = any(r.startswith(FALLBACK) for r in ex["reasons"])
        stats["fallback_new"] += new_fb
        old_reasons = None
        if old_mod:
            old = old_mod.explain(table, seat, legal, review)
            old_reasons = old["reasons"]
            stats["fallback_old"] += any(r.startswith(FALLBACK) for r in old_reasons)
        probs = check_text(table, seat, review, ex)
        # LLM に渡す文（理由も入る）が作れて、理由をそのまま言い直した文が数字の検査を通るか
        src = llm.facts_text(dict(review, **ex, kyoku="", junme=0))
        CHECKS["LLM に渡す文"] += 1
        if not llm.numbers_ok("\n".join(ex["reasons"]), src):
            probs.append("理由の文が LLM の数字の検査（numbers_ok）を通らない")
        stats["problems"] += len(probs)
        rows.append({"p": p, "table": table, "review": review, "ex": ex, "old": old_reasons, "problems": probs})

    n = stats["n"]
    cats: dict[str, list[int]] = {}
    for r in rows:
        if "ex" not in r:
            continue
        c = cats.setdefault(r["p"]["category"], [0, 0, 0])
        c[0] += 1
        c[1] += any(x.startswith(FALLBACK) for x in r["ex"]["reasons"])
        c[2] += bool(r["old"]) and any(x.startswith(FALLBACK) for x in r["old"])
    print(f"局面 {n} 件（{', '.join(f'{k} {v[0]}' for k, v in cats.items())}）")
    print(f"例外 {stats['exc']} 件、事実の計算の失敗 {stats['inner_err']} 件、文の食い違い {stats['problems']} 件")
    print("機械の検査をした回数: " + "、".join(f"{k} {v}" for k, v in CHECKS.items()))
    # 理由の文の種類（先頭の言葉で大まかに分ける）ごとの件数
    kinds: Counter = Counter()
    for r in rows:
        for x in (r.get("ex") or {}).get("reasons", []):
            kinds[_reason_kind(x)] += 1
    print("理由の種類: " + "、".join(f"{k} {v}" for k, v in kinds.most_common()))
    # 文の長さ（1 件 90 文字くらいまでが目安）と、1 局面あたりの理由の数
    lens = sorted(len(x) for r in rows for x in (r.get("ex") or {}).get("reasons", []))
    if lens:
        print(f"理由 1 件の長さ: 中央値 {lens[len(lens) // 2]} 文字、90 文字を超える {sum(1 for x in lens if x > 90)} 件"
              f"（{len(lens)} 件中）、最長 {lens[-1]} 文字")
        per = Counter(len((r.get("ex") or {}).get("reasons", [])) for r in rows)
        print("1 局面の理由の数: " + "、".join(f"{k} 件 {v} 局面" for k, v in sorted(per.items())))
    if old_mod:
        print(f"「{FALLBACK}」: 直す前 {stats['fallback_old']} 件（{stats['fallback_old'] * 100 / n:.1f}%）→ "
              f"直した後 {stats['fallback_new']} 件（{stats['fallback_new'] * 100 / n:.1f}%）")
        for k, v in cats.items():
            print(f"  {k}: {v[2]} → {v[1]}（{v[0]} 件中）")
    else:
        print(f"「{FALLBACK}」: {stats['fallback_new']} 件（{stats['fallback_new'] * 100 / n:.1f}%）")
    if times:
        print(f"explain の時間: 中央値 {statistics.median(times) * 1000:.1f} ms、"
              f"90% {sorted(times)[int(len(times) * 0.9)] * 1000:.1f} ms、最大 {max(times) * 1000:.1f} ms")
    for r in rows:
        for x in r.get("problems") or []:
            print("  食い違い:", r["p"]["game"], r["p"]["i"], x)
        if "error" in r:
            print("  例外:", r["p"]["game"], r["p"]["i"], r["error"])
        elif r["ex"].get("error"):
            print("  事実の計算の失敗:", r["p"]["game"], r["p"]["i"], r["ex"]["error"])

    def block(r: dict) -> list[str]:
        p, review, ex = r["p"], r["review"], r["ex"]
        t = r["table"]
        head = f"### {p['game']} 通知 {p['i']}（{p['category']}、席 {p['seat']}、{len(t.kawa[p['seat']]) + 1} 巡目）"
        out = [head, ""] + _describe_position(t, p["seat"])
        out.append(f"- 選んだことにした手: **{review['actual']['text']}** → 推奨 **{review['best']['text']}**（差 {review['diff']:.2f}）")
        if r["old"] is not None:
            out.append("- 直す前: " + " / ".join(r["old"]))
        out.append("- 直した後:")
        out += [f"  1. {x}" for x in ex["reasons"]]
        if r["problems"]:
            out.append("- 機械の検査で食い違い: " + " / ".join(r["problems"]))
        out.append("")
        return out

    ok_rows = [r for r in rows if "ex" in r]
    all_md = ["# 全局面の理由", ""]
    for r in ok_rows:
        all_md += block(r)
    (OUT_DIR / "all_reasons.md").write_text("\n".join(all_md), encoding="utf-8")
    if n_read:
        rng = random.Random(1)
        # 読む分は種類が混ざるように: 種類ごとに順に 1 件ずつ取る
        by: dict[str, list[dict]] = {}
        for r in ok_rows:
            by.setdefault(r["p"]["category"], []).append(r)
        for v in by.values():
            rng.shuffle(v)
        pick: list[dict] = []
        while len(pick) < n_read and any(by.values()):
            for k in list(by):
                if by[k] and len(pick) < n_read:
                    pick.append(by[k].pop())
        md = ["# 自分で読む局面", ""]
        for r in pick:
            md += block(r)
        (OUT_DIR / "read_sample.md").write_text("\n".join(md), encoding="utf-8")
        print(f"読む分: {OUT_DIR / 'read_sample.md'}")
    print(f"全件: {OUT_DIR / 'all_reasons.md'}")


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] not in ("collect", "check"):
        print(__doc__)
        sys.exit(1)
    if args[0] == "collect":
        n_games = int(args[1]) if len(args) > 1 else 40
        n_pos = int(args[2]) if len(args) > 2 else 300
        collect(n_games, n_pos)
        return
    before = None
    n_read = 0
    if "--before" in args:
        before = Path(args[args.index("--before") + 1])
    if "--read" in args:
        n_read = int(args[args.index("--read") + 1])
    check(before, n_read)


if __name__ == "__main__":
    main()
