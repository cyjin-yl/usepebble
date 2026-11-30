#!/usr/bin/env python3
"""Propose clearance-aware placement adjustments before routing (KiCad Python)."""
import argparse
import json
import math
from pathlib import Path
import pcbnew as k


def origin(f): return tuple(k.ToMM(f.GetPosition()))
def bbox(q): return tuple(k.ToMM(v) for v in (q.GetX(),q.GetY(),q.GetRight(),q.GetBottom()))
def union(a): return min(q[0] for q in a), min(q[1] for q in a), max(q[2] for q in a), max(q[3] for q in a)
def translate(b, x,y): return b[0]+x,b[1]+y,b[2]+x,b[3]+y
def overlap(a,b,m=.075):
    return a[0] < b[2]+m and b[0] < a[2]+m and a[1] < b[3]+m and b[1] < a[3]+m

def in_board(x,y,m=.1):
    a,b = max(0,5-x,x-51),max(0,5-y,y-42)
    return math.hypot(a,b)<=5-m


def run(board_path, config_path, output):
    b=k.LoadBoard(str(board_path)); cfg=json.loads(config_path.read_text()); orig=cfg['footprints']; objects={}
    for foot in b.GetFootprints():
        r=foot.GetReference(); x,y=origin(foot); flip=foot.IsFlipped()
        g=[bbox(z.GetBoundingBox()) for z in foot.GraphicalItems() if z.GetLayer() == (k.B_CrtYd if flip else k.F_CrtYd)]
        p=[bbox(z.GetBoundingBox()) for z in foot.Pads() if z.IsOnLayer(k.F_Cu) or z.IsOnLayer(k.B_Cu)]
        h=[bbox(z.GetBoundingBox()) for z in foot.Pads() if z.GetAttribute() in (k.PAD_ATTRIB_PTH,k.PAD_ATTRIB_NPTH)]
        if not g:g=p or [(x-.5,y-.5,x+.5,y+.5)]
        if not p:p=g
        c=translate(union(g),-x,-y); p=translate(union(p),-x,-y); h=tuple(translate(t,-x,-y) for t in h)
        objects[r] = (flip,c,p,h)
    critical = {'U1','J1',*(f'{prefix}{i*100+offset}' for i in range(1,5) for prefix,offset in [('U',0),('Y',0),('J',1),('R',4),('C',3),('C',4),('C',5)])}
    accepted = {}
    for r in critical:
        flip,c,p,h=objects[r]; x,y=orig[r][:2]
        accepted[r]=(flip,translate(c,x,y),translate(p,x,y),[translate(q,x,y) for q in h])
    priority = ['J4','SW1','J2','J3','U3','U4','L1','U2','R3','R4','R1','R2']
    other=[r for r in orig if r not in accepted and r not in priority]
    other.sort(key=lambda r:(0 if r[0]=='U' else 1,max(0,-math.prod((objects[r][1][2]-objects[r][1][0],objects[r][1][3]-objects[r][1][1]))+50),r))
    def get(x,y):
        q,pads,hs=translate(c,x,y),translate(p,x,y),[translate(a,x,y) for a in h]
        if not all(in_board(X,Y) for X in q[::2] for Y in q[1::2]):return
        if overlap(q,(20.2,0,35.8,5.4)):return
        for flip2,q2,p2,h2 in accepted.values():
            if flip==flip2:
                if overlap(q,q2): return
            elif any(overlap(hh,p2,.20) for hh in hs) or any(overlap(hh,pads,.20) for hh in h2):
                return
        return flip,q,pads,hs
    for r in priority+other:
        if r not in orig: continue
        flip,c,p,h=objects[r]; x0,y0=orig[r][:2]
        step=.25; radius=44
        sweep=sorted((ix,iy) for ix in range(-radius,radius+1) for iy in range(-radius,radius+1))
        sweep.sort(key=lambda a:(a[0]**2+a[1]**2, abs(a[1]),abs(a[0])))
        for ix,iy in sweep:
            x,y=x0+ix*step,y0+iy*step
            if r in ('J4','SW1') and y<40.6:continue
            if r=='U2' and (abs(x-28)>2.5 or y<35):continue
            if r in ('R3','R4') and (abs(x-28.4)>2.5 or y>25):continue
            if trial:=get(x,y):
                accepted[r]=trial;orig[r][:2]=[round(x,4),round(y,4)];break
        else:
            print(f'{r}: no legal position within {radius*step:g} mm of {(x0,y0)}')
            accepted[r]=(flip,translate(c,x0,y0),translate(p,x0,y0),[translate(q,x0,y0) for q in h])
    output.write_text(json.dumps(cfg,indent=2)+'\n')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('board','config','output'): p.add_argument(name,type=Path)
    a=p.parse_args(); run(a.board,a.config,a.output)
