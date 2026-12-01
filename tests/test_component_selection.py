"""Electrical regressions for the selected feedback and oscillator components."""
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "hardware/pcb/scripts"
sys.path.insert(0, str(SCRIPTS))
import component_selection as selection


def test_all_fitted_parts_have_exact_order_codes():
    report = selection.report()
    assert report["fitted_references"] == 116
    assert report["unmapped_fitted_references"] == []
    assert report["unpriced_fitted_references"] == ["R20"]
    assert report["crystal"]["measured_tuning_code"] is None


def test_feedback_calculation_includes_leakage_and_independent_drift():
    nominal = selection.feedback_envelope(316000, 100000)
    thermal = selection.feedback_envelope(316000, 100000, 65)
    assert nominal["nominal_v"] == pytest.approx(3.328)
    assert nominal["nominal_divider_ua"] == pytest.approx(8)
    assert 3.0 < thermal["minimum_v"] < nominal["minimum_v"]
    assert nominal["maximum_v"] < thermal["maximum_v"] < 3.6
    # An otherwise purchasable higher divider must not be accepted as a 3V3
    # substitution simply because it has the same footprint.
    assert selection.feedback_envelope(360000, 100000, 65)["maximum_v"] > 3.6


def test_external_load_would_exceed_selected_crystal_even_at_smallest_code():
    assert selection.crystal_load(12, 0, 3) == pytest.approx(9)
    assert selection.crystal_load(10, 12, 0) > 9


def test_repopulating_crystal_load_is_rejected(tmp_path):
    source = tmp_path / "design.py"
    source.write_text((SCRIPTS / "design.py").read_text().replace("dnp=j in (4,5)", "dnp=False"))
    # XML parity itself must fail before any report could bless the changed
    # population. A deliberately regenerated source still needs the DNP check.
    with pytest.raises(ValueError, match="C104"):
        selection.report(source=source)
