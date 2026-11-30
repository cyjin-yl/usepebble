#!/usr/bin/env python3
"""Turn KiCad's SMD-only position file into an assembly-review CPL in mm."""

import argparse
import csv
import math
from pathlib import Path


def convert(source: Path, destination: Path) -> int:
    with source.open(newline="", encoding="utf-8-sig") as handle:
        positions = list(csv.DictReader(handle))
    if not positions:
        raise ValueError("no SMD placements in KiCad export")
    seen, output = set(), []
    for row in positions:
        ref = row["Ref"].strip()
        side = row["Side"].strip().lower()
        x, y, rot = (float(row[field]) for field in ("PosX", "PosY", "Rot"))
        if not ref or ref in seen or side not in {"top", "bottom"} or not all(map(math.isfinite, (x, y, rot))):
            raise ValueError(f"invalid position row: {row!r}")
        seen.add(ref)
        output.append((ref, f"{x:.6f}", f"{y:.6f}", side.title(), f"{rot % 360:.2f}"))
    with destination.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(("Designator", "Mid X", "Mid Y", "Layer", "Rotation"))
        writer.writerows(output)
    return len(output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(f"CPL: {convert(args.source, args.destination)} SMD placements; verify orientation at the assembler")


if __name__ == "__main__":
    main()
