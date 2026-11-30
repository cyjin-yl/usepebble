#!/usr/bin/env python3
"""Generate placement JSON for Pebble; repeat qualified RF/clock channel geometry."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

MODULES = {1: (10, 11, 0), 2: (46, 11, 180), 3: (10, 34, 0), 4: (46, 34, 180)}


def make_config(netlist):
    doc = ET.parse(netlist)
    components = {c.get('ref'): c for c in doc.findall('./components/comp') if not c.get('ref').startswith('#')}
    con, by_net = {}, defaultdict(list)
    for n in doc.findall('./nets/net'):
        for p in n:
            con[p.get('ref'), p.get('pin')] = n.get('name')
            by_net[n.get('name')].append((p.get('ref'),p.get('pin')))
    cfg = {'footprints': {}, 'traces': [], 'vias': [], 'legends': []}
    loc = cfg['footprints']
    # Rotate copies, never mirror PCB paddle numbers. North is y=0.
    for i, (x,y,angle) in MODULES.items():
        n = i*100
        def q(dx,dy):
            return [round(x+dx*(1 if angle==0 else -1),5), round(y+dy*(1 if angle==0 else -1),5)]
        def part(ref, dx,dy,rot=0,side='F'):
            if ref in components: loc[ref] = q(dx,dy)+[(angle+rot)%360,side]
        def trace(pin, points, width=.15):
            name = con.get((f'U{n}', str(pin)))
            if name:
                cfg['traces'].append({'net': name, 'pts': [q(*p) for p in points], 'width': width, 'lock': True})
        def by_role(pin, prefix, ignore=()):
            name = con.get((f'U{n}', str(pin)))
            return sorted({r for r,_ in by_net[name] if r.startswith(prefix) and r not in ignore and n <= int(re.sub('[A-Z]+','',r)) < n+100})
        def footname(ref): return components[ref].findtext('footprint') or ''
        def usable(*refs):
            return all(r in components for r in refs)

        part(f'U{n}', 0,0,90); part(f'Y{n}',1.1,-5.4,270)
        part(f'U{n+1}', -3.90,4.45,90); part(f'U{n+2}', 1.45,4.5,270)
        part(f'J{n}', 0,-.05,0,'B') if f'J{n}' in components and 'ISP_2x04' in footname(f'J{n}') else part(f'J{n}', 3.8,5.5,90,'B'); part(f'J{n+1}', -7.1,-4.15,180)
        if usable(f'U{n}',f'Y{n}') and '3225-4Pin' in footname(f'Y{n}'):
            mi=by_role(19,'C'); mo=by_role(18,'C')
            part(mi[0], -1.75,-6.5,180) if mi else None
            part(mo[0], 4.03,-4.3,0) if mo else None
            trace(19, [(-.4,-1.9625),(-.4,-2.9),(-1.05,-3.55),(-1.05,-5.90),(-.45,-6.5),(.25,-6.5)])
            trace(18, [(0,-1.9625),(0,-2.75),(.53,-3.28),(1.6,-3.28),(1.95,-3.63),(1.95,-4.3)])
            if mi: trace(19, [(-1.27,-6.5),(-.45,-6.5)])
            if mo: trace(18, [(1.95,-4.3),(3.55,-4.3)])
        for j,ref in enumerate(by_role(20,'C')):
            part(ref,-1.6-j*1.8,-3.95,90)
            if j==0: trace(20,[(-.8,-1.9625),(-.8,-2.67),(-1.6,-3.47)])
        # Exposed-pad ground uses a filled/capped via-in-pad; do not leave it open during reflow.
        if usable(f'U{n}'):
            name=con[f'U{n}','29']; cfg['vias'].append({'net':name,'at':q(0.0,0.0),'lock':True})
        rf=by_role(21,'R')
        if rf and usable(f'J{n+1}'):
            part(rf[0],-3.85,-4.15,180)
            trace(21,[(-1.2,-1.9625),(-1.2,-2.18),(-2.78,-3.76),(-3.17,-4.15),(-3.34,-4.15)],.16)
            for j,r in enumerate(by_role(21,'C')): part(r,-3.65-j*1.0,-5.95,90)
            out=con.get((f'J{n+1}','1'))
            if out:
                cfg['traces'].append({'net':out,'pts':[q(-4.36,-4.15),q(-6.05,-4.15)],'width':.16,'lock':True})
                for j,(r,pin) in enumerate(sorted({(r,p) for r,p in by_net[out] if r.startswith('C')})):
                    part(r,-4.30-j*1.2,-2.02,270)
        boot=by_role(17,'R')
        if boot: part(boot[0],3.6,-2.35,180)
        for j,ref in enumerate(by_role(3,'C')):
            part(ref,-3.6-j*1.85,1.3,0)
        pp=by_role(5,'C')
        for j,ref in enumerate(pp):
            part(ref,-.8-j*1.6,3.60 if j<2 else 6.35,0)
        missing=[r for r,c in sorted(components.items()) if c.find('sheetpath').get('names','').startswith(f'/Channel {i}/') and r not in loc and r[0] in 'CRLT']
        fill=[(3.8,1.6),(4.60,-.2),(4.80,4.25),(-1.40,5.6),(-5.8,1.1),(-6.7,1.1),(-6.5,3.6),(-5.3,3.45),(0,6.8),(2.0,6.8),(3.8,6.8),(4.9,6.8)]
        for r,(sx,sy) in zip(missing,fill): part(r,sx,sy)

    # Provisional host anchors; high-density USB and power components are filled from net roles below.
    anchors = {'U1': (28,12.95,0), 'J1': (28,44.4,0), 'J2': (42,24,270), 'J3': (28,24.0,0,'B'), 'J4': (28,33.5,0,'B')}
    loc.update({r:a for r,a in anchors.items() if r in components})
    return cfg


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('netlist',type=Path); p.add_argument('output',type=Path)
    p.add_argument('--patch',type=Path,help='placement or route overrides, append traces and vias')
    a=p.parse_args(); config=make_config(a.netlist)
    if a.patch:
        for key,v in json.loads(a.patch.read_text()).items():
            if isinstance(v,dict): config.setdefault(key,{}).update(v)
            elif isinstance(v,list): config.setdefault(key,[]).extend(v)
            else: config[key]=v
    a.output.write_text(json.dumps(config,indent=2)+'\n')

if __name__=='__main__':
    main()
