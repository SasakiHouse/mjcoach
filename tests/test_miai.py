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
from mjcoach.miai import PT_PER_UNIT, VALUE_SUPPORT, option_rewards, pt_per_unit

LOG = Path(__file__).resolve().parent / "reference_logs" / "20000_582500_a.json.gz"


def test_pt_per_unit_bot_c():
    # ボット C（3, 3, 9, 1）: 12500 × 16 / 15000
    assert pt_per_unit((3, 3, 9, 1)) == pytest.approx(12500 * 16 / 15000)
    assert PT_PER_UNIT == pytest.approx(13.333, abs=1e-3)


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
