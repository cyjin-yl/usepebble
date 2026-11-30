#!/usr/bin/env python3
"""Fail closed on any KiCad 9 issue or excluded violation, even if CLI exits 0."""

import argparse
import json
from pathlib import Path
import re


def supported_kicad(version: str) -> bool:
    match = re.fullmatch(r"9\.0\.(\d+)", version)
    return bool(match and int(match[1]) >= 2)


def load(path: Path, kind: str, expected_version: str | None = None) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("$schema") != f"https://schemas.kicad.org/{kind}.v1.json":
        raise ValueError(f"{path}: expected the KiCad {kind}.v1 schema")
    if not supported_kicad(data.get("kicad_version", "")):
        raise ValueError(f"{path}: unsupported KiCad report version")
    if expected_version and data["kicad_version"] != expected_version:
        raise ValueError(f"{path}: report version differs from the running CLI")
    return data


def values(obj: dict, key: str) -> list:
    value = obj.get(key)
    if not isinstance(value, list):
        raise ValueError(f"missing or invalid {key!r} array")
    return value


def project_exclusions(obj: dict) -> list[str]:
    """Also reject omission of a check via a project-level listed exclusion."""
    findings = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in {"drc_exclusions", "erc_exclusions"} and value:
                findings.append(key)
            if isinstance(value, dict):
                findings.extend(project_exclusions(value))
    return findings


def summarize(erc: dict, drc: dict, project: dict) -> dict[str, int]:
    sheets = values(erc, "sheets")
    if not sheets:
        raise ValueError("ERC did not report any schematic sheet")
    if not drc.get("source", "").endswith(".kicad_pcb") or not erc.get("source", "").endswith(".kicad_sch"):
        raise ValueError("report source does not identify the board/schematic")
    return {
        "ERC violations": sum(len(values(sheet, "violations")) for sheet in sheets),
        "DRC violations": len(values(drc, "violations")),
        "unconnected items": len(values(drc, "unconnected_items")),
        "schematic parity issues": len(values(drc, "schematic_parity")),
        "project exclusion lists with entries": len(project_exclusions(project)),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("erc", "drc", "project"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--kicad-version")
    args = parser.parse_args()
    try:
        erc, drc = load(args.erc, "erc", args.kicad_version), load(args.drc, "drc", args.kicad_version)
        if erc["kicad_version"] != drc["kicad_version"]:
            raise ValueError("ERC and DRC were produced by different KiCad versions")
        project = json.loads(args.project.read_text(encoding="utf-8"))
        if not isinstance(project, dict) or not project.get("board"):
            raise ValueError("project file does not contain board settings")
        findings = summarize(erc, drc, project)
    except (AttributeError, OSError, TypeError, ValueError) as error:
        print(f"Cannot verify design: {error}")
        return 2
    for key, value in findings.items():
        print(f"{key}: {value}")
    return 5 if any(findings.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
