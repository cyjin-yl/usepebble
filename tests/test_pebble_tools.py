"""Review tooling must fail closed before generating a fabrication archive."""

import importlib.util
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "hardware/pcb/scripts"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = load_module("verify_reports")
placement = load_module("placement")
wiring = load_module("verify_wiring")


def reports():
    return (
        {"source": "AirKVM-Pebble.kicad_sch", "sheets": [{"violations": []}, {"violations": []}]},
        {"source": "AirKVM-Pebble.kicad_pcb", "violations": [], "unconnected_items": [], "schematic_parity": []},
        {"board": {"design_settings": {"drc_exclusions": []}}},
    )


def test_clean_reports():
    assert not any(verify.summarize(*reports()).values())


def test_excluded_warnings_and_opens_count():
    erc, drc, project = reports()
    erc["sheets"][1]["violations"].append({"excluded": True, "severity": "warning"})
    drc["unconnected_items"].append({"description": "unconnected pin"})
    drc["schematic_parity"].append({"description": "mismatched net"})
    project["board"]["design_settings"]["drc_exclusions"].append("some-waiver")
    assert verify.summarize(erc, drc, project) == {
        "ERC violations": 1,
        "DRC violations": 0,
        "unconnected items": 1,
        "schematic parity issues": 1,
        "project exclusion lists with entries": 1,
    }


def test_missing_parity_data_never_passes():
    erc, drc, project = reports()
    del drc["schematic_parity"]
    with pytest.raises(ValueError, match="parity"):
        verify.summarize(erc, drc, project)


def test_duplicate_or_invalid_position_is_rejected(tmp_path):
    source, dest = (tmp_path / name for name in ("in.csv", "CPL.csv"))
    source.write_text("Ref,PosX,PosY,Rot,Side\nJ4,1,-2,-90,bottom\nJ4,3,4,180,top\n")
    with pytest.raises(ValueError, match="position row"):
        placement.convert(source, dest)
    assert not dest.exists()


def test_position_file_keeps_board_origin_units_and_signed_coordinates(tmp_path):
    source, dest = (tmp_path / name for name in ("in.csv", "CPL.csv"))
    source.write_text("Ref,PosX,PosY,Rot,Side\nJ4,1,-2,-90,bottom\n")
    assert placement.convert(source, dest) == 1
    assert dest.read_text() == "Designator,Mid X,Mid Y,Layer,Rotation\nJ4,1.000000,-2.000000,Bottom,270.00\n"


def test_current_pebble_radio_and_expansion_pin_contract():
    wiring.check(SCRIPTS.parent / "exports/AirKVM-Pebble.xml")


def test_a_switched_rail_short_is_rejected(tmp_path):
    doc = wiring.ET.parse(SCRIPTS.parent / "exports/AirKVM-Pebble.xml")
    nets = doc.find("nets")
    rail_one, rail_two = (
        next(net for net in nets if net.find(f"node[@ref='{ref}'][@pin='5']") is not None)
        for ref in ("U100", "U200")
    )
    for node in list(rail_two):
        rail_one.append(node)
    nets.remove(rail_two)
    path = tmp_path / "shorted.xml"
    doc.write(path, encoding="utf-8")
    with pytest.raises(ValueError, match="independent nets"):
        wiring.check(path)
