#!/usr/bin/env python3
"""Reproduce candidate stackup screening and extract actual controlled-net widths.

The estimates are uncoated, rectangular microstrip approximations from TI
SNLA187 Figure 5-1. They are NOT a field-solver or an impedance release gate.
Actual copper taper, soldermask, coplanar ground, launches and bends are omitted.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import sys

PCB_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PCB_DIR.parent / "sim"))
from si_geometry import floats, items, one, sexpr  # noqa: E402

SNAPSHOT = PCB_DIR / "data/jlcpcb-1p2mm-stackups.json"
USB_NETS = {"/USB_DP", "/USB_DM", "/CONN_DP", "/CONN_DM"}
RF_NET = re.compile(r"/C[1-4]_RF_(?:IN|OUT)$")


def microstrip_z0(width_mm, height_mm, copper_mm, er):
    """Uncoated single-ended approximation; all dimensions in the same unit."""
    if not all(math.isfinite(v) and v > 0 for v in (width_mm, height_mm, copper_mm, er)):
        raise ValueError("positive finite geometry and permittivity required")
    if width_mm > 2 * height_mm:
        raise ValueError("screening model restricted to W <= 2 H (TI AN-905)")
    return 87 / math.sqrt(er + 1.41) * math.log(5.98 * height_mm / (0.8 * width_mm + copper_mm))


def differential_factor(gap_mm, height_mm):
    """Edge-to-edge spacing S, not centerline pitch; TI AN-905 range."""
    if not all(math.isfinite(v) and v > 0 for v in (gap_mm, height_mm)):
        raise ValueError("positive finite gap and dielectric height required")
    if not 0.2 <= gap_mm / height_mm <= 3:
        raise ValueError("screening model restricted to 0.2 <= S/H <= 3")
    return 2 * (1 - 0.48 * math.exp(-0.96 * gap_mm / height_mm))


def width_for_z0(target_ohm, height_mm, copper_mm, er):
    if not math.isfinite(target_ohm) or target_ohm <= 0:
        raise ValueError("positive finite target impedance required")
    width = (5.98 * height_mm / math.exp(target_ohm * math.sqrt(er + 1.41) / 87) - copper_mm) / 0.8
    microstrip_z0(width, height_mm, copper_mm, er)
    return width


def candidate_screen(template, calculator):
    dielectric = template["top_dielectrics"]
    h = sum(layer["thickness_mm"] for layer in dielectric)
    epsilons = {layer["relative_permittivity"] for layer in dielectric}
    record = {"template": template["template"], "top_dielectric_mm": round(h, 6),
              "inner_copper_mm": template["inner_copper_mm"],
              "nominal_finished_thickness_mm": 1.2,
              "listed_compression_thickness_mm": template["listed_compression_thickness_mm"]}
    if len(epsilons) != 1:
        record["screening"] = None
        record["reason"] = "Mixed prepreg dielectric constants require a multilayer field solver."
        return record
    er = epsilons.pop()
    # Use JLC's documented finished outer copper thickness, not the 35 um
    # generic thickness shown in its public stackup tables. Rectangular
    # cross-section still omits the separately documented 0.7 mil etch taper.
    copper = calculator["outer_finished_copper_mm"]
    record["screening"] = {
        "model": "TI SNLA187 uncoated rectangular microstrip approximation",
        "relative_permittivity": er, "rectangular_copper_mm": copper,
        "rf_50_ohm_width_mm": round(width_for_z0(50, h, copper, er), 6),
        "usb_90_ohm_candidates": [
            {"assumed_edge_gap_mm": gap,
             "width_mm": round(width_for_z0(90 / differential_factor(gap, h), h, copper, er), 6)}
            for gap in (0.15, 0.18)
        ],
    }
    return record


def route_inventory(pcb):
    net_names = {n[1]: n[2] for n in items(pcb, "net")}
    lengths = defaultdict(float)
    counts = defaultdict(int)
    unsupported_arcs = []
    for segment in items(pcb, "segment"):
        name = net_names[one(segment, "net")[1]]
        if name not in USB_NETS and not RF_NET.search(name):
            continue
        key = (name, one(segment, "layer")[1], floats(segment, "width")[0])
        lengths[key] += math.dist(floats(segment, "start"), floats(segment, "end"))
        counts[key] += 1
    for arc in items(pcb, "arc"):
        name = net_names[one(arc, "net")[1]]
        if name in USB_NETS or RF_NET.search(name):
            unsupported_arcs.append(name)
    return [{"net": n, "layer": layer, "width_mm": width,
             "total_segment_length_mm": round(length, 6), "segment_count": counts[(n, layer, width)]}
            for (n, layer, width), length in sorted(lengths.items())], sorted(set(unsupported_arcs))


def review(board_path=PCB_DIR / "Pebble.kicad_pcb", snapshot_path=SNAPSHOT):
    board_path, snapshot_path = Path(board_path), Path(snapshot_path)
    source = json.loads(snapshot_path.read_text())
    pcb = sexpr(board_path.read_text())
    stackup = one(one(pcb, "setup"), "stackup")
    actual_layers = []
    for layer in items(stackup, "layer"):
        thickness = next(items(layer, "thickness"), None)
        if thickness:
            record = {"layer": layer[1], "type": one(layer, "type")[1], "thickness_mm": float(thickness[1])}
            er = next(items(layer, "epsilon_r"), None)
            if er:
                record["relative_permittivity"] = float(er[1])
            actual_layers.append(record)
    inventory, arcs = route_inventory(pcb)
    candidates = [candidate_screen(t, source["calculator_parameters"]) for t in source["templates"]]
    return {
        "schema_version": 1,
        "status": "engineering-screening-only",
        "fabricator_stackup_approved": False,
        "impedance_coupon_verified": False,
        "board_sha256": hashlib.sha256(board_path.read_bytes()).hexdigest(),
        "public_stackup_snapshot_sha256": hashlib.sha256(snapshot_path.read_bytes()).hexdigest(),
        "actual_board": {
            "nominal_finished_thickness_mm": floats(one(pcb, "general"), "thickness")[0],
            "stackup": actual_layers,
            "controlled_net_segments": inventory,
            "unhandled_arc_nets": arcs,
            "solved_impedances_ohm": None,
            "differential_gap_measurement": None,
        },
        "public_candidate_screening": candidates,
        "limitations": [
            "Public templates are available design options, not a fabrication order acceptance.",
            "Candidate pair gaps are design inputs, not measurements of this PCB.",
            "Formulas omit mask, trapezoidal etching, coplanar ground, launches, bends and via fields.",
            "TI AN-905 notes empirical differential-model errors may reach +/-10%; this cannot certify a +/-10% target.",
            "Changing copper weights requires reviewing current capacity and final nominal thickness separately.",
        ],
        "required_external_evidence": [
            "Fabricator-approved order-specific stackup and finished copper/mask dimensions.",
            "Field-solved USB 90 ohm and RF 50 ohm geometry with actual coplanar gaps and reference planes.",
            "Final CAM width/spacing approval and same-panel impedance coupon TDR results tied to the board revision.",
        ],
        "sources": [source["source_url"], source["calculator_parameters_source_url"],
                    "https://www.ti.com/lit/ug/snla187/snla187.pdf",
                    "https://www.ti.com/lit/an/snla035/snla035.pdf"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--board", type=Path, default=PCB_DIR / "Pebble.kicad_pcb")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = json.dumps(review(args.board), indent=2) + "\n"
    if args.out:
        args.out.write_text(result)
    else:
        print(result, end="")


if __name__ == "__main__":
    main()
