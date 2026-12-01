"""Mutations that previously escaped the CAD/model and assembly interfaces."""

import csv
import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
PCB = ROOT / "hardware/pcb"
ENCLOSURE = ROOT / "hardware/enclosure"
sys.path.insert(0, str(ROOT / "hardware/sim"))
from si_geometry import Board, point_in_pad, sexpr


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


design = load("hardware_design", PCB / "scripts/check_design.py")
variants = load("hardware_variants", PCB / "scripts/variants.py")
enclosure = load("hardware_enclosure", ENCLOSURE / "service_tray.py")


def test_geometry_parser_rejects_truncated_and_trailing_designs():
    for text in ("(kicad_pcb (net 1 x)", "(kicad_pcb) (injected)", ")", "garbage (board)"):
        with pytest.raises(ValueError):
            sexpr(text)


def test_endpoint_must_be_in_rotated_copper_not_circumscribed_circle():
    # Old diagonal-radius proximity accepted a vertex next to a narrow pad.
    assert not point_in_pad((0.4, 0), (0, 0), (0.3, 1.15), 0)
    assert point_in_pad((0.4, 0), (0, 0), (0.3, 1.15), 90)
    assert not point_in_pad((0.45, 0.45), (0, 0), (1, 1), 0, "circle")


def test_routed_usb_has_no_layer_transitions_and_both_orientations_match():
    report = design.audit()
    assert not report["metrics"]["usb_vias"]
    assert all(value["skew_mm"] <= 0.5 for value in report["metrics"]["usb_lengths"].values())
    assert not any(item["rule"] == "usb_layer" for item in report["blockers"])


@pytest.mark.parametrize("field", ["allow_via_in_solder_pad", "fabricator_stackup_approved",
                                   "impedance_coupon_verified", "component_order_codes_released"])
def test_manufacturing_flags_do_not_accept_truthy_strings(tmp_path, field):
    data = json.loads((PCB / "design-contract.json").read_text())
    data["assembly"][field] = "false"
    path = tmp_path / "contract.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="boolean"):
        design.audit(contract_path=path)


def test_disabled_native_check_cannot_imply_full_manufacturing_acceptance(tmp_path):
    project = json.loads((PCB / "Pebble.kicad_pro").read_text())
    project["board"]["design_settings"]["rule_severities"]["clearance"] = "ignore"
    path = tmp_path / "project.json"
    path.write_text(json.dumps(project))
    report = design.audit(project_path=path)
    assert "clearance" in report["metrics"]["disabled_native_rules"]
    assert not report["manufacturing_ready"]


def test_connected_neckdown_cannot_hide_by_splitting_into_short_segments():
    segments = [{"net": "/VSYS", "layer": "F.Cu", "width_mm": 0.18,
                 "length_mm": 0.4, "start_mm": (index * 0.4, 0),
                 "end_mm": ((index + 1) * 0.4, 0)} for index in range(4)]
    spans = design.narrow_components(segments, 1.0)
    assert len(spans) == 1
    assert spans[0]["total_connected_length_mm"] == pytest.approx(1.6)
    assert len(spans[0]["segments"]) == 4


def test_connected_neckdown_cannot_hide_by_changing_layers_at_a_via():
    segments = [{"net": "/VSYS", "layer": layer, "width_mm": 0.18,
                 "length_mm": 0.8, "start_mm": a, "end_mm": b}
                for layer, a, b in (("F.Cu", (0, 0), (0.8, 0)),
                                    ("B.Cu", (0.8, 0), (1.6, 0)))]
    via = {"net": "/VSYS", "at_mm": (0.8, 0), "diameter_mm": 0.6,
           "layers": ("F.Cu", "B.Cu")}
    assert design.narrow_components(segments, 1.0) == []
    spans = design.narrow_components(segments, 1.0, [via])
    assert len(spans) == 1
    assert spans[0]["layers"] == ["F.Cu", "B.Cu"]
    assert spans[0]["total_connected_length_mm"] == pytest.approx(1.6)
    # A same-coordinate crossing on a different net or an unconnected layer
    # must not be treated as a barrel connection.
    assert design.narrow_components(segments, 1.0, [via | {"net": "GND"}]) == []
    assert design.narrow_components(segments, 1.0, [via | {"layers": ("F.Cu", "In1.Cu")}]) == []


def test_neckdown_limit_uses_unrounded_geometry():
    segments = [{"net": "/VSYS", "layer": "F.Cu", "width_mm": 0.18,
                 "length_mm": 0.5, "start_mm": (index * 0.50002, 0),
                 "end_mm": ((index + 1) * 0.50002, 0)} for index in range(2)]
    assert len(design.narrow_components(segments, 1.0)) == 1


def test_via_connection_uses_actual_copper_contact_not_only_identical_endpoints():
    segments = [{"net": "/VSYS", "layer": layer, "width_mm": 0.18,
                 "length_mm": 0.8, "start_mm": (0, y), "end_mm": (0.8, y)}
                for layer, y in (("F.Cu", 0.1), ("In2.Cu", -0.1))]
    via = {"net": "/VSYS", "at_mm": (0.4, 0), "diameter_mm": 0.6,
           "layers": ("F.Cu", "B.Cu")}
    assert len(design.narrow_components(segments, 1.0, [via])) == 1
    assert design.narrow_components(segments, 1.0, [via | {"at_mm": (0.4, 1)}]) == []



def test_variants_depopulate_whole_radios_and_retain_all_default_off_resistors(tmp_path):
    counts = []
    for channels in range(1, 5):
        path = tmp_path / str(channels)
        result = variants.generate(channels, path)
        with (path / "CPL.csv").open() as stream:
            placed = {row["Designator"] for row in csv.DictReader(stream)}
        assert {"R101", "R201", "R301", "R401"} <= placed
        assert {f"U{i * 100}" for i in range(1, channels + 1)} <= placed
        assert not {f"U{i * 100}" for i in range(channels + 1, 5)} & placed
        assert result["populated_channel_mask"] == (1 << channels) - 1
        counts.append(result["fitted_parts"])
    assert counts == sorted(set(counts))


def test_assembly_cannot_drop_a_safety_resistor_from_placement(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(PCB / "exports/BOM.csv", source / "BOM.csv")
    with (PCB / "exports/CPL.csv").open() as stream:
        reader = csv.DictReader(stream)
        fields, rows = reader.fieldnames, list(reader)
    with (source / "CPL.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(row for row in rows if row["Designator"] != "R301")
    with pytest.raises(ValueError, match="every fitted SMD"):
        variants.generate(1, tmp_path / "bad-variant", source)
    assert not (tmp_path / "bad-variant").exists()


def test_enclosure_checks_actual_board_outline_and_hole_fit(tmp_path):
    valid = enclosure.dimensions()
    enclosure.check_datums(valid)
    invalid = valid | {"pcb_width": 55}
    with pytest.raises(ValueError, match="outline"):
        enclosure.check_datums(invalid)
    data = json.loads((ENCLOSURE / "dimensions.json").read_text())
    data["post_diameter"] = 2.6
    source = tmp_path / "dimensions.json"
    source.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="hole fit"):
        enclosure.dimensions(source)


def test_enclosure_rejects_nonfinite_nested_coordinates(tmp_path):
    data = json.loads((ENCLOSURE / "dimensions.json").read_text())
    data["locating_holes"][1][0] = float("nan")
    source = tmp_path / "dimensions.json"
    source.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="finite locating"):
        enclosure.dimensions(source)


def test_enclosure_rejects_boolean_dimensions(tmp_path):
    data = json.loads((ENCLOSURE / "dimensions.json").read_text())
    data["pcb_thickness"] = True
    source = tmp_path / "dimensions.json"
    source.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="pcb_thickness"):
        enclosure.dimensions(source)


def test_power_model_rejects_stale_feedback_value(tmp_path):
    import power_contract
    source = tmp_path / "model.xml"
    source.write_text((PCB / "exports/Pebble.xml").read_text().replace("316k 1%", "100k 1%"))
    with pytest.raises(ValueError, match="R20"):
        power_contract.check_model_inputs(source)


def test_timestep_comparison_rejects_threshold_classification_change(tmp_path):
    import power_compare
    source = tmp_path / "fine.json"
    data = json.loads((ROOT / "hardware/sim/corners/four-radio-1us.json").read_text())
    data["cases"]["usb500-pack"]["after"] = 2.99
    source.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="classification changed"):
        power_compare.compare(ROOT / "hardware/sim/power-metrics.json", source,
                              ROOT / "hardware/sim/corners/one-radio-half-capacitance.json")
