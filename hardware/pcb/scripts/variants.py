#!/usr/bin/env python3
"""Create review BOM/CPL pairs for one to four physically populated radios."""

import argparse
import csv
import json
import math
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def channel_of(reference: str) -> int | None:
    match = re.fullmatch(r"[A-Z]+([1-4])[0-9]{2}", reference)
    return int(match[1]) if match else None


def populated(reference: str, channels: int) -> bool:
    if type(channels) is not int or not 1 <= channels <= 4:
        raise ValueError("physical radio count must be 1..4")
    # Keep default-off EN pull-downs even when their complete radio branch is DNP.
    if reference in {"R101", "R201", "R301", "R401"}:
        return True
    channel = channel_of(reference)
    return channel is None or channel <= channels


def generate(channels: int, output: Path, source: Path = ROOT / "exports") -> dict:
    populated("U100", channels)
    with (source / "BOM.csv").open(newline="") as stream:
        reader = csv.DictReader(stream)
        columns, rows = reader.fieldnames, list(reader)
    with (source / "CPL.csv").open(newline="") as stream:
        reader = csv.DictReader(stream)
        placement_columns, placements = reader.fieldnames, list(reader)
    if not columns or not placement_columns or not rows or not placements:
        raise ValueError("BOM and CPL must contain headers and rows")
    references = [row["Reference"] for row in rows]
    placed_refs = [row["Designator"] for row in placements]
    if len(references) != len(set(references)) or len(placed_refs) != len(set(placed_refs)):
        raise ValueError("duplicate BOM or CPL reference")
    fitted = set()
    for row in rows:
        quantity = row["Quantity"]
        if quantity not in {"0", "1"} or (row["Population"] == "FIT") != (quantity == "1"):
            raise ValueError(f"{row['Reference']}: inconsistent population and quantity")
        if row["Population"] == "FIT":
            fitted.add(row["Reference"])
    # J2 is the explicitly through-hole protected-pack connector. Everything
    # else marked FIT is SMD and must be placed exactly once by the assembler.
    if set(placed_refs) != fitted - {"J2"}:
        raise ValueError("CPL must cover every fitted SMD reference exactly once (J2 is through-hole)")
    for row in placements:
        if row["Layer"] not in {"Top", "Bottom"} or any(not math.isfinite(float(row[key]))
                for key in ("Mid X", "Mid Y", "Rotation")) or not 0 <= float(row["Rotation"]) < 360:
            raise ValueError(f"{row['Designator']}: invalid CPL coordinates, layer or rotation")
    kept = set()
    for row in rows:
        if not populated(row["Reference"], channels):
            row.update(Quantity="0", Population="DNP", **{"Sourcing status": "SKU_NOT_FITTED"})
        elif row["Population"] == "FIT":
            kept.add(row["Reference"])
    for channel in range(1, channels + 1):
        expected = {f"{prefix}{100 * channel + suffix}" for prefix, suffix in
                    (("U", 0), ("U", 1), ("U", 2), ("Y", 0), ("J", 1))}
        if not expected <= kept:
            raise ValueError(f"CH{channel} is missing radio, switch, buffer, crystal or antenna connector")
    if not {"R101", "R201", "R301", "R401"} <= kept:
        raise ValueError("every channel EN must retain its default-off pull-down")
    output.mkdir(parents=True, exist_ok=True)
    for filename, fieldnames, data in (("BOM.csv", columns, rows),
        ("CPL.csv", placement_columns, [p for p in placements if p["Designator"] in kept])):
        with (output / filename).open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(data)
    manifest = {"schema_version": 1, "sku": f"pebble-{channels}",
                "physical_radios": channels, "populated_channel_mask": (1 << channels) - 1,
                "maximum_connections": channels, "review_only": True,
                "pairing_capacity_is_independent": True,
                "fitted_parts": len(kept), "default_off_resistors": ["R101", "R201", "R301", "R401"]}
    manifest["manual_through_hole_assembly"] = ["J2"]
    (output / "variant.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (output / "REVIEW-ONLY.txt").write_text(
        "Population variant only; the PCB must pass the full manufacturing design gate.\n"
        "Program physical radio count at assembly. Software may lower, never exceed, it.\n")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channels", type=int, required=True, choices=range(1, 5))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(generate(args.channels, args.out), indent=2))
