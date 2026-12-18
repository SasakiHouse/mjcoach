import pytest


def test_judge_threshold_scales_with_pt_per_unit():
    from mjcoach import play_modes as pm
    assert pm.judge_threshold(0.3, "avoid4") == pytest.approx(0.3)
    raw = pm.judge_threshold(0.3, "raw")
    std = pm.judge_threshold(0.3, "standard")
    # モデルの単位で同じ差になる（素点重視でも悪手がほぼ出なくならない）
    assert raw / pm.pt_per_unit(pm.get("raw")["weights"]) == pytest.approx(0.3 / pm.pt_per_unit(pm.get("avoid4")["weights"]))
    assert std > 0.3 > raw > 0
