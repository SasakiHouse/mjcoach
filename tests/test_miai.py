"""Miai のつなぎ（mjcoach/miai.py）と、設定の目盛りの切り替え。

後半は Mikiri の共有ライブラリと Miai のモデルが置いてある時だけ動く（無ければ飛ばす。README の「作り直す」の表）。
"""
from __future__ import annotations

import gzip
import json
import math
from pathlib import Path

import pytest

import helpers  # noqa: F401  （mjcoach を読めるようにする）

from mjcoach import settings
from mjcoach import play_modes
from mjcoach.miai import VALUE_SUPPORT, option_rewards, pt_per_unit

LOG = Path(__file__).resolve().parent / "reference_logs" / "20000_582500_a.json.gz"


def test_pt_per_unit_bot_c():
    # ボット C（3, 3, 9, 1）: 12500 × 16 / 15000
    assert pt_per_unit((3, 3, 9, 1)) == pytest.approx(12500 * 16 / 15000)
    assert pt_per_unit(play_modes.get("avoid4")["weights"]) == pytest.approx(13.333, abs=1e-3)


def test_play_mode_table():
    """モードごとのボット・重み・pt の直し方・順位ボーナス。"""
    table = {m["key"]: (m["bot"], tuple(m["weights"])) for m in play_modes.PLAY_MODES}
    assert table == {"standard": ("B", (6, 6, 6, 1)), "top": ("A", (9, 3, 3, 1)), "top2": ("T", (3, 9, 3, 1)),
                     "avoid4": ("C", (3, 3, 9, 1)), "raw": ("S", (1, 1, 1, 12))}
    assert play_modes.DEFAULT == "standard" and play_modes.LEGACY == "avoid4"
    for m in play_modes.PLAY_MODES:
        assert all(1 <= w <= 12 for w in m["weights"])   # Mikiri の埋め込みの番号の範囲
        assert m["label"] and m["desc"]
    # pt_per_unit = (12500 / raw) × Σw / 15000
    expect = {"standard": 12500 * 19 / 15000, "top": 12500 * 16 / 15000, "top2": 12500 * 16 / 15000,
              "avoid4": 12500 * 16 / 15000, "raw": 12500 / 12 * 15 / 15000}
    for k, v in expect.items():
        assert pt_per_unit(play_modes.get(k)["weights"]) == pytest.approx(v)
    # 順位ボーナス（素点 1 万点 = 1 pt）。どれも合計 0
    bonus = {k: play_modes.place_bonus(play_modes.get(k)["weights"]) for k in play_modes.KEYS}
    assert bonus["standard"] == pytest.approx([45, 15, -15, -45])
    assert bonus["top"] == pytest.approx([45, 0, -15, -30])
    assert bonus["top2"] == pytest.approx([37.5, 22.5, -22.5, -37.5])
    assert bonus["avoid4"] == pytest.approx([30, 15, 0, -45])
    assert bonus["raw"] == pytest.approx([0.625, 0.625 / 3, -0.625 / 3, -0.625])
    assert all(sum(b) == pytest.approx(0) for b in bonus.values())
    assert play_modes.bonus_text((6, 6, 6, 1)) == "順位ボーナス +45 / +15 / −15 / −45"
    assert play_modes.bonus_text((9, 3, 3, 1)) == "順位ボーナス +45 / 0 / −15 / −30"
    assert play_modes.bonus_text((1, 1, 1, 12)).startswith("順位ボーナスほぼなし")
    # 知らないキーは初期値
    assert play_modes.get("nothing")["key"] == "standard" and play_modes.get(None)["key"] == "standard"


def test_mikiri_json_has_mode_bots(tmp_path):
    """リポジトリの mikiri.json（スマホ版）にモードのボットが全部あり、公式の物には ensure_bot_config が足す。"""
    root = Path(__file__).resolve().parent.parent
    play_modes.check_bot_config(root / "mobile" / "web" / "mikiri" / "mikiri.json")
    p = tmp_path / "mikiri.json"
    p.write_text(json.dumps({"3": {"A": [12, 6, 1]}, "4": {"A": [9, 3, 3, 1], "B": [6, 6, 6, 1], "C": [3, 3, 9, 1],
                                                          "H": [3, 3, 9, 1]}}), encoding="utf-8")
    with pytest.raises(RuntimeError):
        play_modes.check_bot_config(p)
    assert play_modes.ensure_bot_config(p) is True
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["4"]["T"] == [3, 9, 3, 1] and d["4"]["S"] == [1, 1, 1, 12] and d["3"] == {"A": [12, 6, 1]}
    assert d["4"]["H"] == [3, 3, 9, 1]
    assert play_modes.ensure_bot_config(p) is False   # 2 回目は書かない
    d["4"]["T"] = [3, 3, 3, 1]
    p.write_text(json.dumps(d), encoding="utf-8")
    with pytest.raises(RuntimeError):
        play_modes.ensure_bot_config(p)   # 重みの違うボットは直さずに止める


def test_miai_seat_pt_per_unit_follows_mode():
    pytest.importorskip("libriichi")
    from mjcoach.miai import MiaiSeat
    assert MiaiSeat(0, "raw").pt_per_unit == pytest.approx(pt_per_unit((1, 1, 1, 12)))
    assert MiaiSeat(1, "avoid4").pt_per_unit == pytest.approx(13.333, abs=1e-3)
    assert MiaiSeat(2).play_mode == "standard"


def test_settings_play_mode_default_and_update():
    assert settings.DEFAULTS["play_mode"] == "standard"
    # モードを選べるようになる前の保存（play_mode が無い）は初期値
    old = settings.merge({"mode": "after", "seat": 1, "scale": "miai-pt"})
    assert old["play_mode"] == "standard" and old["mode"] == "after" and old["seat"] == 1
    assert settings.merge({"play_mode": "nothing"})["play_mode"] == "standard"
    s = settings.update(old, {"play_mode": "raw"})
    assert s["play_mode"] == "raw" and s["mode"] == "after"
    assert settings.merge(s)["play_mode"] == "raw"
    assert settings.update(s, {"play_mode": "C"})["play_mode"] == "raw"   # 知らない値は受け付けない


def test_option_rewards_differences_follow_logits():
    logits = [2.0, 1.0, -0.5]
    probs = [0.0] * 64
    probs[32] = 1.0
    t = 0.05
    r = option_rewards(logits, probs, t)
    # 2 つの手の差 = 温度 × logit の差（log π の差は logit の差と同じ）
    assert r[0] - r[1] == pytest.approx(t * 1.0)
    assert r[1] - r[2] == pytest.approx(t * 1.5)
    # 局面の評価 V は value_support の上の平均
    lo, hi = VALUE_SUPPORT
    v = lo + (hi - lo) * 32 / 63
    z = sum(math.exp(x) for x in logits)
    lp = [x - math.log(z) for x in logits]
    ent = sum(math.exp(a) * a for a in lp)
    assert r[0] == pytest.approx(v + t * (lp[0] - ent))


def test_option_rewards_without_value_returns_logits():
    assert option_rewards([0.5, -1.0], None, None) == [0.5, -1.0]
    assert option_rewards([], None, None) == []


def test_threshold_reset_from_mortal_scale():
    old = settings.merge({"threshold": 2.0, "mode": "after"})          # Mortal の頃の設定（scale が無い）
    assert old["threshold"] == settings.DEFAULTS["threshold"]
    assert old["mode"] == "after"
    new = settings.merge({"threshold": 0.5, "scale": "miai-pt"})      # Miai になってから保存した設定
    assert new["threshold"] == 0.5
    assert new["scale"] == "miai-pt"


def _engine():
    from mjcoach.miai import MiaiEngine
    try:
        return MiaiEngine.shared()
    except Exception as ex:   # noqa: BLE001
        pytest.skip(f"Mikiri か Miai のモデルが無い: {ex}")


def test_miai_replies_are_legal_on_reference_log():
    """Mortal 同士の牌譜を席 0 の視点で Miai に見せ、返事が卓（libriichi）の合法手から選ばれているか。"""
    engine = _engine()
    from mjcoach.miai import MiaiProcess
    from mjcoach.table import mask_event

    with gzip.open(LOG, "rt", encoding="utf-8") as f:
        events = [json.loads(line) for line in f if line.strip()]
    # 最初の局だけ
    end = next(i for i, e in enumerate(events) if e["type"] in ("end_kyoku",)) + 1
    proc = MiaiProcess(0, tag="test", engine=engine)
    decided = 0
    try:
        for ev in events[:end]:
            ev = {k: v for k, v in ev.items() if k != "meta"}
            proc.send(mask_event(ev, 0))
            rep = proc.recv()
            meta = rep.get("meta") or {}
            bits = meta.get("mask_bits", 0)
            if not bits:
                continue
            decided += 1
            q = meta["q_values"]
            assert len(q) == bin(bits).count("1")
            assert all(math.isfinite(x) for x in q)
            assert rep["type"] in ("dahai", "reach", "chi", "pon", "daiminkan", "ankan", "kakan", "hora",
                                   "ryukyoku", "none")
    finally:
        proc.kill()
    assert decided > 5


def test_miai_sessions_for_every_play_mode():
    """どのモードのボット（T・S も）でも Mikiri の席を作れて、最初の局の返事が合法手から選ばれる。"""
    engine = _engine()
    from mjcoach.miai import MiaiProcess
    from mjcoach.table import mask_event

    with gzip.open(LOG, "rt", encoding="utf-8") as f:
        events = [json.loads(line) for line in f if line.strip()]
    end = next(i for i, e in enumerate(events) if e["type"] == "tsumo" and e["actor"] == 0) + 1
    for key in play_modes.KEYS:
        proc = MiaiProcess(0, tag="test", engine=engine, play_mode=key)
        try:
            assert proc.mine.play_mode == key
            rep = None
            for ev in events[:end]:
                ev = {k: v for k, v in ev.items() if k != "meta"}
                proc.send(mask_event(ev, 0))
                rep = proc.recv()
            meta = rep["meta"]
            assert meta["mask_bits"] and all(math.isfinite(x) for x in meta["q_values"])
            assert math.isfinite(meta["value"])
        finally:
            proc.kill()
