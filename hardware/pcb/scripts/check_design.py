#!/usr/bin/env python3
"""Measure the actual routed board against the product/manufacturing contract.

This is an additional engineering gate, not a replacement for native ERC/DRC.
Exit 5 means measured design/release blockers; exit 2 means invalid input.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "sim"))
from si_geometry import Board, floats, items, one, pad_xy, point_in_pad


def narrow_components(narrow_edges, maximum_length, vias=(),
                      copper_layers=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu")):
    """Sum connected narrow copper, including connections through via barrels.

    A change of drawing segment or copper layer does not end a neckdown. Via
    copper can touch a segment away from its endpoint, so test the actual
    circular via land against the whole segment, not just matching XY values.
    """
    nodes, adjacency = {}, [set() for _ in narrow_edges]
    for index, edge in enumerate(narrow_edges):
        for point in (edge["start_mm"], edge["end_mm"]):
            node = (edge["net"], edge["layer"], *point)
            nodes.setdefault(node, []).append(index)
    connections = list(nodes.values())
    for via in vias:
        lo, hi = sorted(copper_layers.index(layer) for layer in via["layers"])
        layers = copper_layers[lo:hi + 1]
        joined = []
        for index, edge in enumerate(narrow_edges):
            if edge["net"] != via["net"] or edge["layer"] not in layers:
                continue
            a, b, point = edge["start_mm"], edge["end_mm"], via["at_mm"]
            dx, dy = b[0] - a[0], b[1] - a[1]
            square = dx * dx + dy * dy
            position = max(0, min(1, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / square)) if square else 0
            nearest = (a[0] + position * dx, a[1] + position * dy)
            if math.dist(point, nearest) <= (via["diameter_mm"] + edge["width_mm"]) / 2 + 1e-6:
                joined.append(index)
        connections.append(joined)
    for joined in connections:
        for index in joined:
            adjacency[index].update(joined)
    pending, skinny = set(range(len(narrow_edges))), []
    while pending:
        queue, component = [pending.pop()], set()
        while queue:
            index = queue.pop()
            if index in component:
                continue
            component.add(index)
            queue.extend(adjacency[index] - component)
        pending -= component
        edges = [narrow_edges[i] for i in sorted(component)]
        # Display lengths may be rounded; decide the gate from source geometry.
        length = sum(math.dist(edge["start_mm"], edge["end_mm"]) for edge in edges)
        if length > maximum_length:
            layers = [layer for layer in copper_layers if any(edge["layer"] == layer for edge in edges)]
            skinny.append({"net": edges[0]["net"], "layer": ", ".join(layers), "layers": layers,
                           "total_connected_length_mm": round(length, 4), "segments": edges})
    return skinny


def audit(board_path=ROOT / "Pebble.kicad_pcb", netlist_path=ROOT / "exports/Pebble.xml",
          contract_path=ROOT / "design-contract.json", project_path=ROOT / "Pebble.kicad_pro"):
    contract = json.loads(Path(contract_path).read_text())
    if type(contract.get("schema_version")) is not int or contract["schema_version"] != 1 or contract.get("units") != "mm":
        raise ValueError("unsupported design contract")
    for key in ("allow_via_in_solder_pad", "fabricator_stackup_approved", "impedance_coupon_verified", "component_order_codes_released"):
        if type(contract["assembly"].get(key)) is not bool:
            raise ValueError(f"assembly.{key} must be a JSON boolean")
    numeric_fields = {
        "board": ("width", "height", "radius", "thickness", "dimension_tolerance"),
        "usb": ("maximum_vias", "maximum_skew", "target_impedance_ohm", "impedance_tolerance_fraction"),
        "power": ("main_minimum_width", "radio_minimum_width", "maximum_neckdown_length"),
    }
    for section, fields in numeric_fields.items():
        for key in fields:
            value = contract[section].get(key)
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                raise ValueError(f"{section}.{key} must be finite and nonnegative")
    board = Board(board_path, netlist_path)
    project = json.loads(Path(project_path).read_text())
    raw = board.raw
    errors, metrics = [], {}

    def problem(rule, detail, **data):
        errors.append({"rule": rule, "detail": detail, **data})

    thickness = floats(one(raw, "general"), "thickness")[0]
    stack = one(one(raw, "setup"), "stackup")
    layers = list(items(stack, "layer"))
    copper = [layer[1] for layer in layers if one(layer, "type")[1] == "copper"]
    layer_sum = sum(float(next(items(layer, "thickness"), [None, 0])[1]) for layer in layers)
    expected = contract["board"]
    metrics["stackup"] = {"pcb_mm": thickness, "layers_sum_mm": layer_sum, "copper_layers": copper}
    if copper != contract["copper_layers"] or abs(layer_sum - thickness) > expected["dimension_tolerance"]:
        problem("stackup", "Copper order or total physical layer thickness differs from the board")
    if abs(thickness - expected["thickness"]) > expected["dimension_tolerance"]:
        problem("board_thickness", "Board thickness differs from the enclosure datum")

    outline = [v for kind in ("gr_line", "gr_arc") for v in items(raw, kind)
               if one(v, "layer")[1] == "Edge.Cuts"]
    points = [floats(shape, key) for shape in outline for key in ("start", "end")]
    if len(outline) != 8 or not points:
        raise ValueError("expected the eight-edge rounded A0 board outline")
    bounds = [min(p[i] for p in points) for i in (0, 1)] + [max(p[i] for p in points) for i in (0, 1)]
    metrics["outline_bounds_mm"] = bounds
    if any(abs(a - b) > expected["dimension_tolerance"] for a, b in
           zip(bounds, (0, 0, expected["width"], expected["height"]))):
        problem("outline", "PCB outline differs from the mechanical XY datum")
    radii = []
    for arc in items(raw, "gr_arc"):
        if one(arc, "layer")[1] != "Edge.Cuts":
            continue
        a, mid, b = (floats(arc, key) for key in ("start", "mid", "end"))
        cross = abs((mid[0]-a[0])*(b[1]-a[1]) - (mid[1]-a[1])*(b[0]-a[0]))
        if cross <= 1e-9:
            raise ValueError("degenerate board-outline arc")
        radius = math.dist(a, mid) * math.dist(mid, b) * math.dist(b, a) / (2 * cross)
        radii.append(radius)
    metrics["corner_radii_mm"] = radii
    if len(radii) != 4 or any(abs(radius-expected["radius"]) > expected["dimension_tolerance"] for radius in radii):
        problem("outline_radius", "Rounded board corners differ from the enclosure radius")
    disabled = [key for key, severity in project["board"]["design_settings"]["rule_severities"].items()
                if severity == "ignore"]
    metrics["disabled_native_rules"] = disabled
    if disabled:
        problem("disabled_native_rules", "Native report cannot cover project rules configured as ignore", rules=disabled)

    plane_tracks, narrow_edges = [], []
    for track in items(raw, "segment"):
        net = board.net_names[one(track, "net")[1]]
        layer = one(track, "layer")[1]
        length = math.dist(floats(track, "start"), floats(track, "end"))
        width = floats(track, "width")[0]
        detail = {"net": net, "layer": layer, "length_mm": round(length, 4), "width_mm": width,
                  "start_mm": floats(track, "start"), "end_mm": floats(track, "end")}
        if layer == contract["reference_plane"] and net != "GND":
            plane_tracks.append(detail)
        if net in contract["usb"]["nets"] and layer not in contract["usb"]["allowed_layers"]:
            problem("usb_layer", "USB must stay over a continuous reference plane", **detail)
        if re.search(r"/C[1-4]_(RF_(IN|OUT)|XM[IO])$", net) and layer != "F.Cu":
            problem("rf_clock_layer", "RF/crystal routing must remain on F.Cu", **detail)
        power = contract["power"]
        minimum = power["main_minimum_width"] if net in power["main_nets"] else (
            power["radio_minimum_width"] if re.fullmatch(r"/Channel [1-4]/CH[1-4]_3V3", net) else 0)
        if minimum and width < minimum:
            narrow_edges.append(detail)
    metrics["reference_plane_signal_tracks"] = plane_tracks
    if plane_tracks:
        problem("reference_plane", f"{len(plane_tracks)} non-ground tracks interrupt the L2 return plane")
    # Aggregate continuous narrow copper, not individual drawing segments: a
    # 5 mm neckdown split into ten short segments must not pass a 1 mm limit.
    vias = list(items(raw, "via"))
    power_vias = [{"net": board.net_names[one(via, "net")[1]],
                   "at_mm": floats(via, "at"), "diameter_mm": floats(via, "size")[0],
                   "layers": one(via, "layers")[1:]} for via in vias]
    skinny = narrow_components(narrow_edges, contract["power"]["maximum_neckdown_length"],
                               power_vias, contract["copper_layers"])
    metrics["power_neckdowns"] = skinny
    if skinny:
        problem("power_width", f"{len(skinny)} long power spans remain below project width targets")

    usb_vias = {}
    for via in vias:
        net = board.net_names[one(via, "net")[1]]
        if net in contract["usb"]["nets"]:
            usb_vias[net] = usb_vias.get(net, 0) + 1
    metrics["usb_vias"] = usb_vias
    if any(count > contract["usb"]["maximum_vias"] for count in usb_vias.values()):
        problem("usb_vias", "Current USB transitions need rerouting and verified return paths", nets=usb_vias)
    usb_lengths = {}
    for orientation, dp, dm in (("A", "A6", "A7"), ("B", "B6", "B7")):
        plus = board.geometry(board.paths("R4:1", f"J1:{dp}")[f"J1:{dp}"])["mm"]
        minus = board.geometry(board.paths("R3:1", f"J1:{dm}")[f"J1:{dm}"])["mm"]
        # Include the corresponding ESP-to-series-resistor paths.
        plus += board.geometry(board.paths("U1:24", "R4:2")["R4:2"])["mm"]
        minus += board.geometry(board.paths("U1:23", "R3:2")["R3:2"])["mm"]
        usb_lengths[orientation] = {"dp_mm": plus, "dm_mm": minus, "skew_mm": abs(plus - minus)}
        if abs(plus - minus) > contract["usb"]["maximum_skew"]:
            problem("usb_skew", f"Connector orientation {orientation} exceeds the project skew target",
                    **usb_lengths[orientation])
    metrics["usb_lengths"] = usb_lengths
    reference = {}
    for source, target in (("U1:24", "R4:2"), ("U1:23", "R3:2"),
                           ("R4:1", "J1:A6"), ("R4:1", "J1:B6"),
                           ("R3:1", "J1:A7"), ("R3:1", "J1:B7")):
        geometry = board.geometry(board.paths(source, target)[target])
        reference[f"{source}->{target}"] = {
            "length_mm": geometry["mm"], "over_l2_ground_mm": geometry["top_over_l2_gnd_mm"],
            "unreferenced_mm": max(0, geometry["mm"]-geometry["top_over_l2_gnd_mm"])}
    metrics["usb_reference_coverage"] = reference
    if any(path["unreferenced_mm"] > 0.05 for path in reference.values()):
        problem("usb_reference", "USB source launches still cross L2 ground gaps; connector trunks have continuous sampled coverage")

    # Conservatively detect drill/solder-area overlap, including rotated pads.
    # This intentionally catches more than via-center-only checks. Rounded pad
    # corners use their bounding rectangle; candidates require assembler review.
    via_pad = []
    for fp in items(raw, "footprint"):
        ref = next(p[2] for p in items(fp, "property") if p[1] == "Reference")
        loc = floats(fp, "at")
        for pad in items(fp, "pad"):
            if pad[2] != "smd" or not any("Paste" in l for l in one(pad, "layers")[1:]):
                continue
            at, size = floats(pad, "at"), floats(pad, "size")
            center = pad_xy(loc, loc[2] if len(loc) > 2 else 0, at)
            for via in vias:
                radius = floats(via, "drill")[0] / 2
                expanded = (size[0] + 2 * radius, size[1] + 2 * radius)
                if point_in_pad(floats(via, "at"), center, expanded, at[2] if len(at) > 2 else 0):
                    via_pad.append({"pad": f"{ref}:{pad[1]}", "via_mm": floats(via, "at"),
                                    "drill_mm": 2 * radius})
    metrics["via_solder_overlap_candidates"] = via_pad
    if via_pad and not contract["assembly"]["allow_via_in_solder_pad"]:
        problem("via_in_pad", f"{len(via_pad)} drill/solder-area overlap candidates violate the low-cost process")
    for requirement in ("fabricator_stackup_approved", "impedance_coupon_verified", "component_order_codes_released"):
        if contract["assembly"].get(requirement) is not True:
            problem("release_evidence", f"Missing {requirement}")
    return {"schema_version": 1, "source_sha256": {
        "pcb": hashlib.sha256(Path(board_path).read_bytes()).hexdigest(),
        "netlist": hashlib.sha256(Path(netlist_path).read_bytes()).hexdigest(),
        "contract": hashlib.sha256(Path(contract_path).read_bytes()).hexdigest(),
        "project": hashlib.sha256(Path(project_path).read_bytes()).hexdigest()},
        "manufacturing_ready": not errors, "blockers": errors, "metrics": metrics}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "exports/design-review.json")
    parser.add_argument("--board", type=Path, default=ROOT / "Pebble.kicad_pcb")
    parser.add_argument("--netlist", type=Path, default=ROOT / "exports/Pebble.xml")
    parser.add_argument("--project", type=Path, default=ROOT / "Pebble.kicad_pro")
    parser.add_argument("--contract", type=Path, default=ROOT / "design-contract.json")
    args = parser.parse_args()
    try:
        report = audit(args.board, args.netlist, args.contract, args.project)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n")
        print(f"Manufacturing ready: {report['manufacturing_ready']}; {len(report['blockers'])} blockers; {args.out}")
        for rule in sorted({item['rule'] for item in report['blockers']}):
            print(f"  {rule}: " + next(item['detail'] for item in report['blockers'] if item['rule'] == rule))
        return 5 if report["blockers"] else 0
    except (OSError, ValueError, KeyError, IndexError, StopIteration) as error:
        print(f"Cannot verify design: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
