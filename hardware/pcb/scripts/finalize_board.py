#!/usr/bin/env python3
"""Apply reviewed non-electrical metadata and mounting holes to a routed PCB copy.

J1 mechanical drill has no electrical pads. Preserve the library's two-layer
locating-hole pad layer declaration rather than KiCad 9's expanded all-Cu copy.
The drawing uses a nominal stack-up for review; order only after a fab agrees it.
"""
import argparse
import os
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import pcbnew as k
from layout_pcb import LIB_DIR, v

STACKUP = '''(stackup
      (layer "F.SilkS" (type "Top Silk Screen"))
      (layer "F.Paste" (type "Top Solder Paste"))
      (layer "F.Mask" (type "Top Solder Mask") (thickness 0.01))
      (layer "F.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 1" (type "prepreg") (thickness 0.17) (material "FR4") (epsilon_r 4.2) (loss_tangent 0.02))
      (layer "In1.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 2" (type "core") (thickness 0.70) (material "FR4") (epsilon_r 4.2) (loss_tangent 0.02))
      (layer "In2.Cu" (type "copper") (thickness 0.035))
      (layer "dielectric 3" (type "prepreg") (thickness 0.17) (material "FR4") (epsilon_r 4.2) (loss_tangent 0.02))
      (layer "B.Cu" (type "copper") (thickness 0.035))
      (layer "B.Mask" (type "Bottom Solder Mask") (thickness 0.01))
      (layer "B.Paste" (type "Bottom Solder Paste"))
      (layer "B.SilkS" (type "Bottom Silk Screen"))
      (copper_finish "ENIG")
      (dielectric_constraints no)
    )'''


def finalize(board_path, netlist, fp_dir):
    board = k.LoadBoard(str(board_path))
    doc = ET.parse(netlist)
    present = {f.GetReference() for f in board.GetFootprints()}
    for ref, point in [('H1',(3.5,22.25)), ('H2',(52.8,44.0))]:
        if ref in present:
            continue
        comp=doc.find(f'./components/comp[@ref="{ref}"]')
        if comp is None:
            raise ValueError(f'{ref}: missing schematic symbol; refusing to add board-only part')
        lib, name=comp.findtext('footprint').split(':',1)
        foot=k.FootprintLoad(str(fp_dir/(lib+'.pretty')),name)
        if not foot: raise ValueError(f'{ref}: missing {lib}:{name}')
        foot.SetReference(ref); foot.SetValue(comp.findtext('value')); foot.SetFPIDAsString(f'{lib}:{name}')
        foot.SetAttributes(foot.GetAttributes()|k.FP_EXCLUDE_FROM_BOM|k.FP_EXCLUDE_FROM_POS_FILES)
        pp=k.KIID_PATH(); pp.push_back(k.KIID(comp.findtext('tstamps').split()[0])); foot.SetPath(pp)
        foot.SetPosition(v(point)); foot.Reference().SetVisible(False); foot.Value().SetVisible(False)
        board.Add(foot)
    board.GetDesignSettings().SetAuxOrigin(v((0,47)))
    board.GetDesignSettings().SetBoardThickness(1200000)
    if doc.find('./components/comp[@ref="H1"]') is not None and any(not z.GetIsRuleArea() for z in board.Zones()):
        if not k.ZONE_FILLER(board).Fill(board.Zones()): raise ValueError('copper refill failed')
    if not k.SaveBoard(str(board_path),board): raise ValueError('PCB save failed')
    s=board_path.read_text(); s,n=re.subn(r'(\(at -?2\.89 -2\.605\)\s*\(size 0\.65 0\.65\)\s*\(drill 0\.65\)\s*\(layers )"\*\.Cu"',r'\1"F&B.Cu"',s)
    if n not in (0,2): raise ValueError(f'unexpected J1 NPTH pad occurrence count: {n}')
    if '(stackup' not in s:
        s=s.replace('(setup\n','(setup\n    '+STACKUP+'\n',1)
    board_path.write_text(s)
    print('Aligned plot/drill origin (0,47), mounting-hole placement and J1 library pads')


if __name__=='__main__':
    c=argparse.ArgumentParser(description=__doc__)
    c.add_argument('board',type=Path);c.add_argument('netlist',type=Path)
    c.add_argument('--footprint-dir',type=Path,default=LIB_DIR)
    a=c.parse_args();finalize(a.board,a.netlist,a.footprint_dir)
