#!/usr/bin/env python3
"""Replay the checked post-merge routing changes on the exact db4cced PCB.

Uses KiCad 9 pcbnew; no autorouter, network service, or geometry solver is needed.
The source hash and individual item preconditions prevent application to another
revision. The checked PCB remains the production source of routing truth.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

import pcbnew as k

ROOT = Path(__file__).resolve().parents[1]


def point(values):
    return k.VECTOR2I(*values)


def track_record(item, board):
    record = {
        "uuid": item.m_Uuid.AsString(),
        "kind": "via" if isinstance(item, k.PCB_VIA) else "segment",
        "net": item.GetNetname(),
        "locked": item.IsLocked(),
    }
    if isinstance(item, k.PCB_VIA):
        record.update(
            at_nm=[item.GetPosition().x, item.GetPosition().y],
            diameter_nm=item.GetWidth(k.F_Cu),
            drill_nm=item.GetDrillValue(),
            layers=[board.GetLayerName(item.TopLayer()), board.GetLayerName(item.BottomLayer())],
        )
    else:
        record.update(
            start_nm=[item.GetStart().x, item.GetStart().y],
            end_nm=[item.GetEnd().x, item.GetEnd().y],
            width_nm=item.GetWidth(),
            layer=board.GetLayerName(item.GetLayer()),
        )
    return record


def configure(item, record, board):
    item.SetNet(board.GetNetsByName()[record["net"]])
    item.SetLocked(record["locked"])
    if record["kind"] == "via":
        item.SetPosition(point(record["at_nm"]))
        item.SetViaType(k.VIATYPE_THROUGH)
        item.SetLayerPair(*(board.GetLayerID(layer) for layer in record["layers"]))
        item.SetWidth(k.UNDEFINED_LAYER, record["diameter_nm"])
        item.SetDrill(record["drill_nm"])
    else:
        item.SetStart(point(record["start_nm"]))
        item.SetEnd(point(record["end_nm"]))
        item.SetWidth(record["width_nm"])
        item.SetLayer(board.GetLayerID(record["layer"]))


def replay(source: Path, output: Path, delta_path: Path, project: Path):
    delta = json.loads(delta_path.read_text())
    if delta.get("schema_version") != 1 or delta.get("units") != "nm":
        raise ValueError("unsupported routing delta")
    if hashlib.sha256(source.read_bytes()).hexdigest() != delta["source_sha256"]:
        raise ValueError("source must be the unmodified PCB at " + delta["base_commit"])
    if source.resolve() == output.resolve():
        raise ValueError("use a separate output path; the source is retained for comparison")

    # Load the real project constraints before filling. Saving a PCB under an
    # unrelated filename without its project can otherwise use KiCad defaults.
    with tempfile.TemporaryDirectory(prefix="pebble-routing-") as temporary:
        work = Path(temporary)
        board_path = work / "Pebble.kicad_pcb"
        shutil.copyfile(source, board_path)
        shutil.copyfile(project, work / "Pebble.kicad_pro")
        rules = project.with_suffix(".kicad_dru")
        if rules.exists():
            shutil.copyfile(rules, work / "Pebble.kicad_dru")
        board = k.LoadBoard(str(board_path))
        tracks = {item.m_Uuid.AsString(): item for item in board.GetTracks()}
        expected = delta["removed"] + [item["before"] for item in delta["updated"]]
        for record in expected:
            item = tracks.get(record["uuid"])
            if item is None or track_record(item, board) != record:
                raise ValueError("routing item precondition failed: " + record["uuid"])
        for record in delta["removed"]:
            # Avoid transferring C++ ownership to aliases retained in tracks.
            board.RemoveNative(tracks[record["uuid"]])
        for change in delta["updated"]:
            configure(tracks[change["before"]["uuid"]], change["after"], board)
        added_ids = []
        for record in delta["added"]:
            item = k.PCB_VIA(board) if record["kind"] == "via" else k.PCB_TRACK(board)
            added_ids.append((item.m_Uuid.AsString(), record["uuid"]))
            configure(item, record, board)
            board.Add(item)

        footprints = {item.GetReference(): item for item in board.GetFootprints()}
        for change in delta["footprints"]:
            item = footprints[change["ref"]]
            target = change["after"]
            item.SetPosition(point(target["at_nm"]))
            item.SetValue(target["value"])
            item.SetDNP(target["dnp"])
            for name, text in target["fields"].items():
                field = (
                    item.GetFieldByName(name) if item.HasFieldByName(name)
                    else item.AddField(k.PCB_FIELD(item, item.GetNextFieldId(), name))
                )
                field.SetText(text)
                field.SetVisible(False)
                field.SetPosition(item.GetPosition())
                field.SetTextSize(k.VECTOR2I(800_000, 800_000))
                field.SetLayer(k.F_Fab)

        if not k.ZONE_FILLER(board).Fill(board.Zones()):
            raise RuntimeError("ground-zone refill failed")
        if not k.SaveBoard(str(board_path), board):
            raise RuntimeError("could not save replayed board")
        # KiCad 9 exposes item UUIDs read-only through SWIG. Restore the recorded
        # IDs in the serialized file so subsequent reviews keep stable identity.
        text = board_path.read_text()
        for generated, recorded in added_ids:
            token = f'(uuid "{generated}")'
            if text.count(token) != 1:
                raise RuntimeError("unexpected serialized item UUID: " + generated)
            text = text.replace(token, f'(uuid "{recorded}")')
        board_path.write_text(text)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(board_path, output)
    print(f"Replayed {delta['base_commit'][:7]} routing changes to {output}")
    print("Run native DRC, schematic parity and check_design.py before using the result.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--delta", type=Path, default=ROOT / "routing/post-merge-completion.json")
    parser.add_argument("--project", type=Path, default=ROOT / "Pebble.kicad_pro")
    args = parser.parse_args()
    replay(args.source, args.out, args.delta, args.project)


if __name__ == "__main__":
    main()
