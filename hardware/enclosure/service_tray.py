#!/usr/bin/env python3
"""Generate OpenSCAD dimensions from the PCB/mechanical tolerance contract."""

import argparse
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "sim"))
from si_geometry import Board, floats, items, one


def dimensions(source=HERE / "dimensions.json"):
    data = json.loads(Path(source).read_text())
    if type(data.get("schema_version")) is not int or data["schema_version"] != 1 or data.get("units") != "mm":
        raise ValueError("unsupported mechanical contract")
    for key in ("populated_board_measured", "usb_plug_verified", "fit_sample_verified"):
        if type(data.get(key)) is not bool:
            raise ValueError(f"{key} must be a JSON boolean")
    def point(value, length):
        return isinstance(value, list) and len(value) == length and all(
            type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in value)
    if not point(data["antenna_keepout_xy"], 4) or not point(data["dock_center"], 2) or not point(data["switch_center"], 2):
        raise ValueError("mechanical coordinates must be finite nonnegative arrays")
    if not isinstance(data["locating_holes"], list) or len(data["locating_holes"]) != 2 or not all(point(v, 2) for v in data["locating_holes"]):
        raise ValueError("exactly two finite locating-hole coordinate pairs are required")
    if type(data["dock_contacts"]) is not int:
        raise ValueError("dock_contacts must be an integer")
    numeric_fields = {
        "pcb_width", "pcb_height", "pcb_radius", "pcb_thickness", "pcb_outline_tolerance",
        "pcb_thickness_tolerance", "print_xy_tolerance", "print_z_tolerance", "assembly_clearance_xy",
        "wall", "floor", "bottom_component_envelope", "component_height_tolerance", "board_clearance_z",
        "rim_above_board", "pcb_hole_diameter", "pcb_hole_diameter_tolerance", "pcb_hole_position_tolerance",
        "post_diameter", "boss_diameter", "usb_cutout_center_x", "usb_cutout_width", "switch_access_diameter",
        "dock_pitch", "dock_slot_height",
    }
    for key in numeric_fields:
        value = data.get(key)
        if type(value) not in (int, float) or value < 0 or not math.isfinite(value):
            raise ValueError(f"{key} must be finite and nonnegative")
    clearance = data["pcb_outline_tolerance"] + data["print_xy_tolerance"] + data["assembly_clearance_xy"]
    data["clearance_xy"] = clearance
    data["outer_width"] = data["pcb_width"] + 2 * (data["wall"] + clearance)
    data["outer_height"] = data["pcb_height"] + 2 * (data["wall"] + clearance)
    data["board_z"] = (data["floor"] + data["bottom_component_envelope"] +
                       data["component_height_tolerance"] + data["board_clearance_z"] + data["print_z_tolerance"])
    data["tray_height"] = (data["board_z"] + data["pcb_thickness"] +
                           data["pcb_thickness_tolerance"] + data["rim_above_board"])
    if (data["post_diameter"] + 2 * (data["print_xy_tolerance"] + data["pcb_hole_position_tolerance"]) >=
            data["pcb_hole_diameter"] - data["pcb_hole_diameter_tolerance"]):
        raise ValueError("locator posts exceed the worst-case PCB hole fit")
    if data["wall"] < 1.2 or data["floor"] < 1.2 or data["boss_diameter"] <= data["post_diameter"]:
        raise ValueError("wall, floor or support dimensions are invalid")
    if data["dock_contacts"] != 5 or data["dock_pitch"] != 2.54:
        raise ValueError("dock contact pattern disagrees with J4")
    return data


def check_datums(data):
    board = Board()
    edges = [shape for kind in ("gr_line", "gr_arc") for shape in items(board.raw, kind)
             if one(shape, "layer")[1] == "Edge.Cuts"]
    points = [floats(shape, key) for shape in edges for key in ("start", "end")]
    bounds = [min(p[i] for p in points) for i in (0, 1)] + [max(p[i] for p in points) for i in (0, 1)]
    if len(edges) != 8 or any(abs(a-b) > 1e-6 for a, b in
            zip(bounds, (0, 0, data["pcb_width"], data["pcb_height"]))):
        raise ValueError("PCB outline differs from tray width/height/origin")
    arcs = [shape for shape in edges if shape[0] == "gr_arc"]
    if len(arcs) != 4:
        raise ValueError("expected four rounded PCB corners")
    for arc in arcs:
        a, m, b = (floats(arc, key) for key in ("start", "mid", "end"))
        cross = abs((m[0]-a[0])*(b[1]-a[1])-(m[1]-a[1])*(b[0]-a[0]))
        radius = math.dist(a, m)*math.dist(m, b)*math.dist(b, a)/(2*cross) if cross else 0
        if abs(radius-data["pcb_radius"]) > 0.01:
            raise ValueError("PCB corner radius differs from tray datum")
    if abs(floats(one(board.raw, "general"), "thickness")[0]-data["pcb_thickness"]) > 1e-6:
        raise ValueError("PCB thickness differs from tray stackup")
    footprints = {next(p[2] for p in items(fp, "property") if p[1] == "Reference"): fp
                  for fp in items(board.raw, "footprint")}
    for ref, expected in (("H1", data["locating_holes"][0]), ("H2", data["locating_holes"][1]),
                          ("SW1", data["switch_center"]), ("J4", data["dock_center"])):
        actual = floats(footprints[ref], "at")[:2]
        if any(abs(a-b) > 1e-6 for a, b in zip(actual, expected)):
            raise ValueError(f"{ref}: PCB datum {actual} differs from mechanical contract {expected}")
        if ref.startswith("H"):
            pad = next(items(footprints[ref], "pad"))
            if pad[2] != "np_thru_hole" or abs(floats(pad, "drill")[0]-data["pcb_hole_diameter"]) > 1e-6:
                raise ValueError(f"{ref}: locating-hole drill differs from tray fit contract")
    if abs(floats(footprints["J1"], "at")[0] - data["usb_cutout_center_x"]) > 1e-6:
        raise ValueError("USB opening is not aligned to J1")


def generate(source=HERE / "dimensions.json", out=HERE / "dimensions.scad"):
    data = dimensions(source)
    check_datums(data)
    scad = "// Generated by service_tray.py from dimensions.json; units: mm.\n"
    scad += "// Prototype fit tray. No battery, thermal, RF or enclosure qualification.\n"
    for key, value in data.items():
        if key not in {"notes", "units", "part"}:
            scad += f"{key} = {json.dumps(value)};\n"
    Path(out).write_text(scad)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "dimensions.scad")
    args = parser.parse_args()
    data = generate(out=args.out)
    print(f"Fit tray: {data['outer_width']:.2f} × {data['outer_height']:.2f} × {data['tray_height']:.2f} mm; board z={data['board_z']:.2f} mm")
