#!/usr/bin/env python3
"""Generate the four project-local footprints (dimensions in mm, KiCad 9)."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'lib' / 'Pebble.pretty'
ROOT.mkdir(parents=True, exist_ok=True)


def num(x):
    return f'{x:.6f}'.rstrip('0').rstrip('.') if x else '0'


def xy(x, y):
    return f'{num(x)} {num(y)}'


def rect(layer, a, b, width):
    return f'(fp_rect (start {xy(*a)}) (end {xy(*b)}) (stroke (width {width}) (type default)) (fill none) (layer "{layer}"))'


def dot(x, y):
    return f'(fp_circle (center {xy(x,y)}) (end {xy(x+0.12,y)}) (stroke (width 0.12) (type default)) (fill solid) (layer "F.SilkS"))'


def pad(n, x, y, w, h, layers='"F.Cu" "F.Paste" "F.Mask"', shape='rect', extra=''):
    return f'(pad "{n}" smd {shape} (at {xy(x,y)}) (size {xy(w,h)}) (layers {layers}) {extra})'


def write(name, description, attr, box, pieces):
    x1, y1, x2, y2 = box
    body = [
        f'(footprint "{name}" (version 20241229) (generator "pebble_footprints") (layer "F.Cu")',
        f'(descr "{description}") (attr {attr})',
        f'(property "Reference" "REF**" (at 0 {num(y1-0.5)}) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))',
        f'(property "Value" "{name}" (at 0 {num(y2+1)}) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))',
        rect('F.Fab', (x1, y1), (x2, y2), 0.1),
        rect('F.CrtYd', (x1-0.25, y1-0.25), (x2+0.25, y2+0.25), 0.05),
        *pieces, ')', '',
    ]
    (ROOT / f'{name}.kicad_mod').write_text('\n'.join(body))


# Espressif ESP32-S3-MINI-1 datasheet v1.7, Fig 3-1 top view and Fig 11-1 land pattern.
# Module center is (0, 0); pin 61 comprises nine square pads, all ground.
esp = [dot(-7.9,-3.4)]
for j in range(15):
    esp.extend([pad(j+1,-7,-3.4+j*0.85,0.8,0.4), pad(16+j,-5.95+j*0.85,9.55,0.4,0.8),
                pad(31+j,7,8.5-j*0.85,0.8,0.4), pad(46+j,5.95-j*0.85,-4.45,0.4,0.8)])
for j,(x,y) in enumerate([(-7,-4.45),(-7,9.55),(7,9.55),(7,-4.45)],62):
    esp.append(pad(j,x,y,0.8,0.8))
for x in (-1.65,0,1.65):
    for y in (0.9,2.55,4.2):
        esp.append(pad(61,x,y,1.2,1.2))
esp.append('''(zone (net 0) (net_name "") (layers "F.Cu" "In1.Cu" "In2.Cu" "B.Cu")
    (name "ESP antenna: intrinsic keepout; additional board clearance per Espressif")
    (hatch edge 0.5) (connect_pads (clearance 0)) (min_thickness 0.2) (filled_areas_thickness no)
    (keepout (tracks not_allowed) (vias not_allowed) (pads not_allowed) (copperpour not_allowed) (footprints allowed))
    (fill (thermal_gap 0.3) (thermal_bridge_width 0.3))
    (polygon (pts (xy -7.7 -10.25) (xy 7.7 -10.25) (xy 7.7 -5.05) (xy -7.7 -5.05))))''')
write('ESP32-S3-MINI-1','Espressif ESP32-S3-MINI-1 v1.7 Fig 3-1 and 11-1', 'smd', (-7.7,-10.25,7.7,10.25),esp)

# Texas Instruments TPS63070, land pattern RNM0015A 4222000/B (top view),
# paste p. 41: split apertures on 9/10/11, and internally joined VIN and VOUT pairs.
SMD = '"F.Cu" "F.Mask"'
PASTE = '"F.Paste"'
QFN = [dot(-1.86,-0.75)]
for j in range(4):
    QFN.append(pad(j+1,-1.15,-.75+j*.5,.6,.25,shape='roundrect',extra='(roundrect_rratio 0.2)'))
for n,x,y in [(5,-.725,1.4),(6,-.225,1.4),(14,-.225,-1.4),(15,-.725,-1.4)]:
    QFN.append(pad(n,x,y,.25,.6,shape='roundrect',extra='(roundrect_rratio 0.2)'))
for n,x,y in [(7,.275,1.4),(8,.775,1.4),(13,.275,-1.4),(12,.775,-1.4)]:
    QFN.append(pad(n,x,y,.35,.7,SMD,extra='(solder_mask_margin -0.05)'))
    QFN.append(pad('',x,y,.25,.6,PASTE,shape='roundrect',extra='(roundrect_rratio 0.2)'))
# Solder-mask-defined common bridges on the inner edge of the twin power lands.
for n,y in ((7,1.225),(13,-1.225)):
    QFN.append(pad(n,.525,y,.4,.35,SMD,extra='(solder_mask_margin -0.05)'))
    QFN.append(pad('',.525,y,.30,.25,PASTE))
for n,x,y,w in [(9,.775,.5,1.35),(10,.60,0,1.7),(11,.775,-.5,1.35)]:
    QFN.append(pad(n,x,y,w+.1,.35,SMD,extra='(solder_mask_margin -0.05)'))
    for px,pw in ([(.14,.72),(1.06,.72)] if n==10 else [(.388,.575),(1.163,.575)]):
        QFN.append(pad('',px,y,pw,.25,PASTE,shape='roundrect',extra='(roundrect_rratio 0.2)'))
write('TI_RNM0015A','TI RNM0015A 4222000/B example land pattern; split paste; 7/8 and 12/13 paired', 'smd',(-1.5,-1.75,1.5,1.75),QFN)

# Access fixtures: top-local geometry; flip to B in placement. No paste/no fitted part.
contacts = '"F.Cu" "F.Mask"'
write('Pogo_1x05_P2.54_D1.65','One line, 5 contacts, bottom when flipped; 2.54 mm pitch',
      'smd exclude_from_pos_files exclude_from_bom',(-6.25,-1.2,6.25,1.2),
      [pad(j+1,(j-2)*2.54,0,1.65,1.65,contacts,shape='rect' if j==0 else 'circle') for j in range(5)])
write('ISP_2x04_P1.27_D0.85','Eight bare CH582F ISP pads; 1.27 mm pitch',
      'smd exclude_from_pos_files exclude_from_bom',(-2.55,-1.3,2.55,1.3),
      [pad(j+1,(j//2-1.5)*1.27,(j%2-.5)*1.27,.85,.85,contacts,shape='rect' if j==0 else 'circle') for j in range(8)])
