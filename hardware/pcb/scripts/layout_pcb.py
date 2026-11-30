#!/usr/bin/env python3
"""Create or refine the KiCad 9 PCB from a KiCad XML netlist and placement JSON.

Generate an XML netlist using `kicad-cli sch export netlist --format kicadxml`.
Use the Python interpreter with the KiCad 9 pcbnew bindings. Does not edit the
schematic, project rules, or any board other than the explicit --board path.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

import pcbnew as k

ROOT = Path(__file__).resolve().parents[1]
LIB_DIR = os.environ.get('KICAD9_FOOTPRINT_DIR', '/usr/share/kicad/footprints')
W, H, R = 56.0, 47.0, 5.0
COPPER = (k.F_Cu, k.In1_Cu, k.In2_Cu, k.B_Cu)
RULES = {
    'min_clearance': .15, 'min_track_width': .15, 'min_connection': 0,
    'min_copper_edge_clearance': .25, 'min_hole_clearance': .18,
    'min_hole_to_hole': .25, 'min_via_diameter': .50,
    'min_via_annular_width': .125, 'min_through_hole_diameter': .20,
}
DEFAULT = {
    'name': 'Default', 'clearance': .15, 'track_width': .18,
    'via_diameter': .50, 'via_drill': .20, 'diff_pair_gap': .16,
    'diff_pair_width': .16, 'diff_pair_via_gap': .25,
}


def mm(x):
    return round(x * 1_000_000)


def v(xy):
    return k.VECTOR2I(mm(xy[0]), mm(xy[1]))


def xy(vect):
    return tuple(k.ToMM(vect))


def apply_rules(b):
    s = b.GetDesignSettings()
    for key, val in {
        'm_MinClearance': RULES['min_clearance'],
        'm_TrackMinWidth': RULES['min_track_width'],
        'm_CopperEdgeClearance': RULES['min_copper_edge_clearance'],
        'm_HoleClearance': RULES['min_hole_clearance'],
        'm_ViasMinSize': RULES['min_via_diameter'],
        'm_MinThroughDrill': RULES['min_through_hole_diameter'],
        'm_ViasMinAnnularWidth': RULES['min_via_annular_width'],
    }.items():
        setattr(s, key, mm(val))
    d = s.m_NetSettings.GetDefaultNetclass()
    for key, method in {
        'clearance': 'SetClearance', 'track_width': 'SetTrackWidth',
        'via_diameter': 'SetViaDiameter', 'via_drill': 'SetViaDrill',
        'diff_pair_width': 'SetDiffPairWidth', 'diff_pair_gap': 'SetDiffPairGap',
        'diff_pair_via_gap': 'SetDiffPairViaGap',
    }.items():
        getattr(d, method)(mm(DEFAULT[key]))


def update_project(path):
    data = json.loads(path.read_text()) if path.exists() else {}
    data.setdefault('meta', {'filename': path.name, 'version': 1})
    settings = data.setdefault('board', {}).setdefault('design_settings', {})
    settings.setdefault('rules', {}).update(RULES)
    nets = data.setdefault('net_settings', {'meta': {'version': 4}})
    classes = nets.setdefault('classes', [])
    default = next((c for c in classes if c['name'] == 'Default'), None)
    if default is None:
        classes.append(dict(DEFAULT))
    else:
        default.update(DEFAULT)
    for key, value in [('net_colors', None), ('netclass_assignments', None), ('netclass_patterns', [])]:
        nets.setdefault(key, value)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')


def draw_outline(board):
    def shape(kind):
        q = k.PCB_SHAPE()
        q.SetShape(kind)
        q.SetLayer(k.Edge_Cuts)
        q.SetWidth(mm(.05))
        return q
    straight = [((R, 0), (W-R, 0)), ((W, R), (W, H-R)), ((W-R, H), (R, H)), ((0, H-R), (0, R))]
    centers = [(W-R, R, -90), (W-R, H-R, 0), (R, H-R, 90), (R, R, 180)]
    for start, end in straight:
        q = shape(k.SHAPE_T_SEGMENT)
        q.SetStart(v(start)); q.SetEnd(v(end)); board.Add(q)
    for cx, cy, a0 in centers:
        def at(a): return v((cx + R*math.cos(math.radians(a)), cy + R*math.sin(math.radians(a))))
        q = shape(k.SHAPE_T_ARC)
        q.SetArcGeometry(at(a0), at(a0+45), at(a0+90)); board.Add(q)


def text(board, message, at, size=1, layer=k.F_SilkS, angle=0):
    t = k.PCB_TEXT(board)
    t.SetText(message); t.SetPosition(v(at)); t.SetTextSize(v((size, size)))
    t.SetTextThickness(mm(max(.14, size*.12))); t.SetLayer(layer)
    t.SetTextAngle(k.EDA_ANGLE(angle, k.DEGREES_T)); board.Add(t)


def add_track(board, net, pts, width, layer=k.F_Cu, lock=False):
    for a, b in zip(pts, pts[1:]):
        if a == b:
            continue
        t = k.PCB_TRACK(board); t.SetStart(v(a)); t.SetEnd(v(b)); t.SetWidth(mm(width)); t.SetLayer(layer)
        t.SetNet(net); t.SetLocked(lock); board.Add(t)


def add_via(board, net, at, dia=.50, drill=.20, lock=False):
    t = k.PCB_VIA(board); t.SetPosition(v(at)); t.SetViaType(k.VIATYPE_THROUGH)
    t.SetLayerPair(k.F_Cu, k.B_Cu); t.SetWidth(mm(dia)); t.SetDrill(mm(drill))
    t.SetNet(net); t.SetLocked(lock); board.Add(t)


def outline(zone, polygon):
    zone.Outline().NewOutline()
    for x, y in polygon:
        zone.Outline().Append(mm(x), mm(y))


def fill_ground(board, planes):
    name = next((n for n in ('GND', '/GND') if n in board.GetNetsByName()), None)
    if name is None:
        raise ValueError('No shared GND net in board')
    ex = [(0.30, 0.30), (W-.30, .30), (W-.30, H-.30), (.30, H-.30)]
    # The board edge clips all zones at its rounded outline; do not duplicate planes.
    for layer in planes:
        if any(not z.GetIsRuleArea() and z.GetLayer() == layer and z.GetNetname() == name for z in board.Zones()):
            continue
        z = k.ZONE(board); z.SetLayer(layer); z.SetNet(board.GetNetsByName()[name]); z.SetLocalClearance(mm(.18))
        z.SetMinThickness(mm(.20)); z.SetPadConnection(k.ZONE_CONNECTION_FULL)
        z.SetIslandRemovalMode(k.ISLAND_REMOVAL_MODE_ALWAYS); outline(z, ex); board.Add(z)
    if not k.ZONE_FILLER(board).Fill(board.Zones()):
        raise ValueError('zone fill failed')


def rule_area(board, name, polygon, tracks=True, copper=True, pads=True, vias=True, footprints=False):
    z = k.ZONE(board); layers = k.LSET()
    for layer in COPPER:
        layers.AddLayer(layer)
    z.SetLayerSet(layers); z.SetZoneName(name); z.SetIsRuleArea(True)
    z.SetDoNotAllowTracks(tracks); z.SetDoNotAllowVias(vias); z.SetDoNotAllowCopperPour(copper)
    z.SetDoNotAllowPads(pads); z.SetDoNotAllowFootprints(footprints); outline(z, polygon); board.Add(z)


def parse_footprint_table():
    import re
    fp = ROOT/'fp-lib-table'
    if not fp.is_file():
        return {}
    matches = re.findall(r'\(lib\s*\(name\s+"?([^()"\s]+)"?\)\s*\(type\s+"?KiCad"?\)\s*\(uri\s+"([^\"]+)"\)', fp.read_text(), re.S)
    return {name: Path(uri.replace('${KIPRJMOD}', str(ROOT))) for name, uri in matches}


def new_board(a, config):
    board = k.BOARD(); board.SetCopperLayerCount(4); board.SetFileName(str(a.board))
    board.GetDesignSettings().SetBoardThickness(mm(1.2))
    apply_rules(board)
    draw_outline(board)
    model = ET.parse(a.netlist)
    nets, padnets = {}, {}
    for item in model.findall('./nets/net'):
        name = item.attrib['name']
        if name.startswith('unconnected-'):
            name = name.replace('/', '{slash}')
        net = k.NETINFO_ITEM(board, name); board.Add(net); nets[name] = net
        for node in item:
            padnets[node.get('ref'), node.get('pin')] = net
    libpaths = parse_footprint_table()
    libpaths.update({key: ROOT/val for key, val in config.get('libraries', {}).items()})
    footprints = {}
    places = config.get('footprints', {})
    missing = []
    for item in model.findall('./components/comp'):
        ref = item.get('ref')
        properties = {p.get('name') for p in item.findall('./property')}
        if ref.startswith('#') or 'exclude_from_board' in properties:
            continue
        libref = item.findtext('footprint')
        if not libref or ':' not in libref:
            raise ValueError(f'{ref}: no valid library footprint in netlist: {libref!r}')
        lib, name = libref.split(':', 1)
        f = k.FootprintLoad(str(libpaths.get(lib, a.footprint_dir/(lib+'.pretty'))), name)
        if not f:
            raise ValueError(f'{ref}: cannot load {libref}')
        f.SetFPIDAsString(libref); f.SetReference(ref); f.SetValue(item.findtext('value') or '')
        f.SetDNP('dnp' in properties)
        attrs = f.GetAttributes()
        attrs = (attrs | k.FP_EXCLUDE_FROM_BOM) if 'exclude_from_bom' in properties else (attrs & ~k.FP_EXCLUDE_FROM_BOM)
        f.SetAttributes(attrs); f.Reference().SetVisible(False); f.Value().SetVisible(False)
        path = k.KIID_PATH()
        for t in (item.find('sheetpath').get('tstamps', '').split('/') + item.findtext('tstamps').split()[:1]):
            if t: path.push_back(k.KIID(t))
        f.SetPath(path)
        if ref not in places:
            missing.append(ref)
            if not a.stage:
                continue
            place = [60 + (len(missing)-1)%10*4, 3 + (len(missing)-1)//10*7, 0]
        else:
            place = places[ref]
        x, y, angle, *side = place
        board.Add(f)
        if side and side[0].upper() == 'B':
            f.Flip(f.GetPosition(), k.FLIP_DIRECTION_LEFT_RIGHT)
        f.SetOrientationDegrees(angle); f.SetPosition(v((x, y))); footprints[ref] = f
        board_pins = set()
        for p in f.Pads():
            pin = p.GetNumber(); n = padnets.get((ref, pin)); board_pins.add(pin)
            if n is not None: p.SetNet(n)
        absent = sorted(pin for r, pin in padnets if r == ref and pin not in board_pins)
        if absent:
            raise ValueError(f'{ref}: footprint {libref} lacks schematic pads {absent}')
    if missing and not a.stage:
        raise ValueError(f'missing placement for: {", ".join(missing)}')
    if missing:
        print(f'Placed OUTSIDE for staging only: {", ".join(missing)}', file=sys.stderr)
    if unused := sorted(set(places)-set(footprints)):
        raise ValueError(f'placement references not in schematic: {", ".join(unused)}')
    for keepout in config.get('rule_areas', []):
        rule_area(board, **keepout)
    for legend in config.get('legends', []):
        if isinstance(legend.get('layer'), str):
            legend['layer'] = board.GetLayerID(legend['layer'])
        text(board, **legend)
    for custom in config.get('traces', []):
        t = dict(custom); t['net'] = nets[t['net']]; t['layer'] = board.GetLayerID(t.get('layer', 'F.Cu'))
        add_track(board, **t)
    for custom in config.get('vias', []):
        t = dict(custom); t['net'] = nets[t['net']]; add_via(board, **t)
    return board


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--netlist', type=Path, help='KiCad XML netlist to generate placement')
    cli.add_argument('--placement', type=Path, default=ROOT/'placement.json')
    cli.add_argument('--board', type=Path, required=True)
    cli.add_argument('--footprint-dir', type=Path, default=LIB_DIR)
    cli.add_argument('--write-project-rules', type=Path, metavar='PROJECT')
    cli.add_argument('--stage', action='store_true', help='allow unplaced components on outside-board staging grid')
    cli.add_argument('--replace', action='store_true', help='allow creating a new placement over an existing PCB')
    cli.add_argument('--outline-only', action='store_true', help='generate only outline; for testing')
    cli.add_argument('--dsn', type=Path, help='export Specctra design')
    cli.add_argument('--ses', type=Path, help='import Specctra session')
    cli.add_argument('--fill', action='store_true', help='fill ground planes; use with imported session')
    cli.add_argument('--ground-layers', default='In1.Cu', help='comma-separated copper layer names')
    cli.add_argument('--inventory', type=Path, help='write placed footprints and pad geometry JSON')
    a = cli.parse_args()
    if a.write_project_rules:
        update_project(a.write_project_rules)
    if a.outline_only:
        if a.board.exists() and not a.replace:
            cli.error('refusing to replace existing board')
        board = k.BOARD(); board.SetCopperLayerCount(4); board.SetFileName(str(a.board)); apply_rules(board)
        draw_outline(board)
    elif a.netlist:
        if a.board.exists() and not a.replace:
            cli.error('refusing to replace existing board; choose temporary output or --replace')
        board = new_board(a, json.loads(a.placement.read_text()) if a.placement.is_file() else {})
    else:
        board = k.LoadBoard(str(a.board))
    if a.ses and not k.ImportSpecctraSES(board, str(a.ses)):
        raise ValueError(f'Specctra import failed: {a.ses}')
    if a.fill:
        fill_ground(board, [board.GetLayerID(n) for n in a.ground_layers.split(',')])
    if a.inventory:
        data = {f.GetReference(): {'at': xy(f.GetPosition()), 'fp': f.GetFPIDAsString(), 'p': [
            {'pin': p.GetNumber(), 'at': xy(p.GetPosition()), 'size': xy(p.GetSize()), 'net': p.GetNetname()}
            for p in f.Pads()]}
            for f in board.GetFootprints()}
        a.inventory.write_text(json.dumps(data, indent=2)+'\n')
    if a.outline_only or a.netlist or a.ses or a.fill:
        if not k.SaveBoard(str(a.board), board):
            raise ValueError(f'PCB write failed: {a.board}')
    if a.dsn and not k.ExportSpecctraDSN(board, str(a.dsn)):
        raise ValueError(f'Specctra export failed: {a.dsn}')


if __name__ == '__main__':
    main()
