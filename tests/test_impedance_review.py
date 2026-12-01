"""Anchor the screening arithmetic to TI's published worked examples."""
import importlib.util
import math
from pathlib import Path

import pytest


PATH = Path(__file__).resolve().parents[1] / "hardware/pcb/scripts/impedance_review.py"
SPEC = importlib.util.spec_from_file_location("impedance_review", PATH)
impedance = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(impedance)


def test_ti_an905_worked_microstrip_example():
    # TI AN-905 p.2: w=0.127 cm, h=0.102 cm, t=.003556 cm,
    # er=4.3 -> approximately 64 ohm. Convert all dimensions to mm.
    assert impedance.microstrip_z0(1.27, 1.02, .03556, 4.3) == pytest.approx(64, abs=1)


def test_ti_an905_worked_differential_example():
    # TI AN-905 p.4: two 75-ohm lines, 10 mil gap, 20 mil h -> 105 ohm.
    assert 75 * impedance.differential_factor(.254, .508) == pytest.approx(105, abs=1)


def test_reject_unusable_model_geometry():
    for bad in (0, -1, math.nan, math.inf):
        with pytest.raises(ValueError):
            impedance.microstrip_z0(bad, .17, .035, 4.2)
    with pytest.raises(ValueError):
        impedance.microstrip_z0(.4, .17, .035, 4.2)
    with pytest.raises(ValueError):
        impedance.differential_factor(1, .17)


def test_report_cannot_release_manufacturing_or_invent_measurements():
    result = impedance.review()
    assert result["fabricator_stackup_approved"] is False
    assert result["impedance_coupon_verified"] is False
    assert result["actual_board"]["solved_impedances_ohm"] is None
    assert result["actual_board"]["differential_gap_measurement"] is None
    assert len(result["public_candidate_screening"]) == 17
    assert any(row["net"] == "/CONN_DP" for row in result["actual_board"]["controlled_net_segments"])
