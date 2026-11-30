#!/usr/bin/env python3
"""Rebuild the KiCad schematic and custom library from design.py (Python stdlib)."""
from pathlib import Path
from collections import defaultdict
import csv
import json
from design import S,P,VIRTUAL,uid

ROOT=Path(__file__).resolve().parents[1]
NAME='AirKVM-Pebble'
LIB='Pebble'
for folder in ('lib','exports'):
    (ROOT / folder).mkdir(exist_ok=True)


def q(s): return json.dumps(str(s),ensure_ascii=False)

def f(n): return f'{n:.4f}'.rstrip('0').rstrip('.') or '0'

def xy(x,y): return f'{f(x)} {f(y)}'

def snap(n): return round(n/1.27)*1.27

def effects(size=1.27,just='',hide=False):
    return f'(effects (font (size {f(size)} {f(size)})){f" (justify {just})" if just else ""}{" (hide yes)" if hide else ""})'

def prop(k,v,x,y,hide=False):
    return f'(property {q(k)} {q(v)} (at {xy(x,y)} 0) {effects(1.27,hide=hide)})'

def pin_pos(s):
    small=s.style not in ('ic','xtal')
    hp=5.08 if small else 12.7
    sp=2.54
    nh=max(len(s.left), len(s.right),1)
    side=[]
    for k, ps in ((-1,s.left),(1,s.right)):
        for j,p in enumerate(ps): side.append((p,k*hp, (nh-1)*sp/2-j*sp,0 if k<0 else 180))
    return side, hp, nh

def line(*ps):
    return f'(polyline (pts {" ".join(f"(xy {xy(*p)})" for p in ps)}) (stroke (width 0.254) (type default)) (fill (type none)))'

def symbol(key, prefix=''):
    s=S[key]; pp,hp,nh=pin_pos(s); h=max(2.54,nh*1.27+1.27); b=hp-2.54
    g=[]
    if s.style in ('ic','xtal','r'):
        fill='background' if s.style=='ic' else 'none'
        if s.style=='r': h=0.9
        if s.style=='xtal': h=4.0
        g.append(f'(rectangle (start {xy(-b,h)}) (end {xy(b,-h)}) (stroke (width 0.254) (type default)) (fill (type {fill})))')
    elif s.style=='c':
        g.extend([line((-2.54,0),(-.6,0)),line((.6,0),(2.54,0)),line((-.6,-1.8),(-.6,1.8)),line((.6,-1.8),(.6,1.8))]); h=2
    elif s.style=='sw':
        g.extend([line((-2.54,0),(-1.27,0)),line((1.27,0),(2.54,0)),line((-1.27,0),(1.27,1.27)),line((0,1.0),(0,1.85)),line((-.75,1.85),(.75,1.85))]); h=2
    elif s.style=='d':
        g.extend([line((-2.54,0),(2.54,0)),line((-1.35,-1.1),(-1.35,1.1),(1.35,0),(-1.35,-1.1)),line((1.35,-1.1),(1.35,1.1))]); h=2
    elif s.style in ('tp','mh'):
        g.append('(circle (center 0 0) (radius 1.27) (stroke (width 0.254) (type default)) (fill (type none)))')
        if s.style=='tp': g.append(line((-2.54,0),(-1.27,0)))
    elif s.style=='flag':
        g.append(line((-2.54,0),(0,0),(1.27,1.27),(0,2.54),(-1.27,1.27),(0,0)))
    if s.style=='xtal':
        g.extend([line((-2,-1.27),(-2,2.5)),line((2,-1.27),(2,2.5)),line((-1,0),(1,0),(1,1.8),(-1,1.8),(-1,0))])
    pi=[]
    for (num,n,typ),x,y,a in pp:
        pi.append(f'(pin {typ} line (at {xy(x,y)} {a}) (length 2.54) (name {q(n)} {effects(1.016)}) (number {q(num)} {effects(0.889)}))')
    is_ic=s.style=='ic'
    pn='(pin_names (offset 0.508))' if is_ic else '(pin_names (offset 0) (hide yes)) (pin_numbers (hide yes))'
    re={'r':{'Fuse':'F','Pair':'SW','L':'L'}.get(key,'R'),'c':'C','d':'D','xtal':'Y','sw':'SW','tp':'TP','mh':'H','flag':'#FLG'}.get(s.style,'J' if key in ('ISP','UFL','USB_C','BAT_CONN','OLED','Dock') else 'Q' if key=='QN' else 'U')
    return f'''(symbol {q(prefix+key)} {pn} (exclude_from_sim no) (in_bom {'no' if key in VIRTUAL else 'yes'}) (on_board {'no' if key=='Flag' else 'yes'})
    {prop('Reference',re,0,h+2.54,key=='Flag')} {prop('Value','PWR_FLAG' if key=='Flag' else key,0,0 if is_ic else -h-2.54,is_ic)}
    {prop('Footprint',s.footprint,0,0,True)} {prop('Datasheet','',0,0,True)} {prop('Description','AirKVM Pebble symbol',0,0,True)}
    (symbol {q(key+'_0_1')} {' '.join(g)}) (symbol {q(key+'_1_1')} {' '.join(pi)}))'''

lib='(kicad_symbol_lib (version 20231120) (generator kicad_symbol_editor)\n'+ '\n'.join(symbol(k) for k in S)+'\n)\n'
(ROOT/'lib'/'Pebble.kicad_sym').write_text(lib)
(ROOT/'sym-lib-table').write_text('(sym_lib_table (version 7) (lib (name "Pebble")(type "KiCad")(uri "${KIPRJMOD}/lib/Pebble.kicad_sym")(options "")(descr "AirKVM Pebble symbols")))\n')

netsheets=defaultdict(set)
for p in P:
    for n in p.nets.values(): netsheets[n].add(p.sheet)

def anchor(n,sheet): return n if len(netsheets[n])>1 else ('/'+n if sheet==0 else f'/Channel {sheet}/{n}')

def wire(x,y,u,v,k): return f'(wire (pts (xy {xy(x,y)}) (xy {xy(u,v)})) (stroke (width 0) (type default)) (uuid {uid(k)}))'

def place(p):
    s=S[p.symbol]; pp,_,nh=pin_pos(s); x,y=map(snap,p.sch); k=p.ref; sid=uid('root'); is_ic=s.style=='ic'; flag=p.symbol=='Flag'; i=p.sheet
    path=sid if i==0 else sid+'/'+uid(f'sheet-{i}')
    h=(nh-1)*1.27+3.81 if is_ic else 3.81
    attrs= ' '.join(f'(pin {q(n)} (uuid {uid(k+":"+n)}))' for (n,*_),*rest in pp)
    items=[f'''(symbol (lib_id {q(LIB+':'+p.symbol)}) (at {xy(x,y)} 0) (unit 1) (exclude_from_sim no) (in_bom {'no' if p.symbol in VIRTUAL else 'yes'}) (on_board {'no' if flag else 'yes'}) (dnp {'yes' if p.dnp else 'no'}) (uuid {uid(k)})
    {prop('Reference',k,x,y-h,flag)} {prop('Value',p.value,x,y-h+(-2.54 if is_ic else 6.35))}
    {prop('Footprint',s.footprint,x,y,True)} {prop('Datasheet','',x,y,True)} {prop('MPN',p.mpn,x,y,True)}
    {attrs} (instances (project {q(NAME)} (path {q('/'+path)} (reference {q(k)}) (unit 1)))))''']
    for (num,_,typ),px,py,a in pp:
        ax,ay=x+px,y-py; n=p.nets.get(num)
        if n is None:
            items.append(f'(no_connect (at {xy(ax,ay)}) (uuid {uid(k+":nc:"+num)}))'); continue
        end=ax+(5.08 if px>0 else -5.08)
        items.append(wire(ax,ay,end,ay,k+':wire:'+num))
        if len(netsheets[n])>1:
            angle=0 if px<0 else 180
            items.append(f'(global_label {q(n)} (shape passive) (at {xy(end,ay)} {angle}) {effects(1.016,"right" if px<0 else "left")} (uuid {uid(k+":net:"+num)}))')
        else:
            angle=180 if px<0 else 0
            items.append(f'(label {q(n)} (at {xy(end,ay)} {angle}) {effects(1.016,"left bottom" if px>0 else "right bottom")} (uuid {uid(k+":net:"+num)}))')
    return items

def title(s,x,y,size=2.54):
    return f'(text {q(s)} (at {xy(x,y)} 0) {effects(size,"left")} (uuid {uid(s+str(x)+str(y))}))'

def box(a,b,k):
    return f'(rectangle (start {xy(*a)}) (end {xy(*b)}) (stroke (width 0.254) (type dash)) (fill (type none)) (uuid {uid(k)}))'

for i in range(5):
    pp=[p for p in P if p.sheet==i]
    rootid=uid('root') if i==0 else uid(f'channel-{i}')
    page='"User" 420 335' if i==0 else '"User" 297 245'
    fname=NAME if i==0 else f'Channel-{i}'
    labels=[]
    if i==0:
        sections=[((15,22),(155,202),'ESP32-S3-MINI-1 / RESET'),((157,22),(300,122),'USB-C / ESD / DATA'),((302,22),(401,120),'USB VBUS SENSE'),((157,124),(300,203),'OLED / DOCK / BUTTON'),((301,124),(401,204),'PROTECTED CELL / ADC'),((16,232),(245,289),'5V DIODE OR / CHARGER'),((247,215),(403,290),'3.3V BUCK-BOOST')]
        labels.extend([title('AirKVM Pebble',15,16,3),title('Independent TX-only BLE radios',17,298,1.27),title('No USB return path through input OR.',22,285,1.12),title('USB 100 mA default; FW may choose 500 mA after authorization.',123,287,1.05)])
        for j in range(1,5):
            z=uid(f'sheet-{j}')
            x,y=20+30*(j-1),31
            labels.append(f'''(sheet (at {x} {y}) (size 27 12) (stroke (width 0.254) (type default)) (fill (color 0 0 0 0.0000)) (uuid {z})
            {prop('Sheetname',f'Channel {j}',x+12,y-1.27)} {prop('Sheetfile',f'Channel-{j}.kicad_sch',x+13,y+13.27)}
            (instances (project {q(NAME)} (path {q('/'+uid('root'))} (page {q(j+1)})))))''')
    else:
        sections=[((15,23),(142,81),'GPIO-CONTROLLED POWER'),((148,23),(277,81),'Ioff TX BUFFER'),((15,84),(140,152),'CH582F / LDO MODE'),((147,84),(277,152),'32 MHz CRYSTAL'),((15,153),(183,181),'RADIO BYPASS / BOOT'),((185,153),(277,194),'ISP / DEBUG PADS'),((15,182),(166,210),'2.4 GHz / U.FL')]
        labels.extend([title(f'BLE HID / channel {i}',15,16,3.0),title('Host TX only; PA8 receives. No host RX.',153,70,1.16),title('U.FL: series 0R; shunts DNP until tuned.',116,207,1.02),title('Use the target at 3.3V; header not fitted.',190,192,1.02)])
    for a,b,k in sections:
        labels.extend([box(a,b,f'{i} {k}'),title(k,a[0]+2.54,a[1]+3.81)])
    sch=f'''(kicad_sch (version 20231120) (generator eeschema) (uuid {rootid}) (paper {page})
    (title_block (title {q(NAME+(' / '+fname if i else ''))}) (rev "A0") (company "AirKVM") (comment 1 "Engineering prototype - not fabrication released"))
    (lib_symbols {' '.join(symbol(k,LIB+':') for k in sorted({p.symbol for p in pp}))})
    {' '.join(labels)}
    {' '.join(s for p in pp for s in place(p))}
    {'(sheet_instances (path "/" (page "1")))' if i==0 else ''}
    )\n'''
    (ROOT/(fname+'.kicad_sch')).write_text(sch)

with (ROOT/'exports'/'Schematic-BOM.csv').open('w',newline='') as fp:
    w=csv.writer(fp); w.writerow(['Reference','Value','Footprint','Manufacturer / ordering information','Populate'])
    for p in sorted(P,key=lambda p:p.ref):
        if p.symbol not in VIRTUAL: w.writerow([p.ref,p.value,S[p.symbol].footprint,p.mpn or 'generic; match value, rating and footprint','DNP' if p.dnp else 'yes'])
