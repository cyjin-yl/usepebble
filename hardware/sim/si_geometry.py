"""Read signal geometry from the checked KiCad 9 PCB and wiring from its XML export."""
import heapq
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

PEBBLE = Path(__file__).resolve().parents[1] / 'pcb'
PCB = PEBBLE / 'Pebble.kicad_pcb'
XML = PEBBLE / 'exports/Pebble.xml'
LAYER_ORDER = ('F.Cu', 'In1.Cu', 'In2.Cu', 'B.Cu')


def sexpr(text):
    stack = []
    root = None
    for token in re.finditer(r'"(?:[^"\\]|\\.)*"|[^\s()"]+|[()]', text):
        value = token[0]
        if value == '(':
            if root is not None:
                raise ValueError('trailing data after KiCad expression')
            stack.append([])
        elif value == ')':
            if not stack:
                raise ValueError('unbalanced KiCad expression')
            result = stack.pop()
            if not stack:
                root = result
            else:
                stack[-1].append(result)
        else:
            if not stack:
                raise ValueError('data outside KiCad expression')
            stack[-1].append(value.strip('"'))
    if stack or root is None:
        raise ValueError('incomplete KiCad PCB')
    return root


def items(node, name):
    return (item for item in node if isinstance(item, list) and item[0] == name)


def one(node, name):
    return next(items(node, name))


def floats(node, name):
    return tuple(map(float, one(node, name)[1:]))


def pad_xy(offset, angle, local):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    x, y = local[:2]
    return (round(offset[0] + c*x + s*y, 6), round(offset[1] - s*x + c*y, 6))


def point_in_pad(point, center, size, angle, shape='rect', margin=1e-6):
    """Test a rotated pad instead of its circumscribed circle.

    Round-rectangle corners are conservatively treated as rectangular; native
    KiCad connectivity/DRC remains authoritative. Circle and oval tests are exact.
    """
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    dx, dy = point[0] - center[0], point[1] - center[1]
    x, y = abs(c * dx - s * dy), abs(s * dx + c * dy)
    hx, hy = size[0] / 2 + margin, size[1] / 2 + margin
    if shape == 'circle':
        return (x / hx) ** 2 + (y / hy) ** 2 <= 1
    if shape == 'oval':
        r = min(hx, hy)
        return max(x - (hx - r), 0) ** 2 + max(y - (hy - r), 0) ** 2 <= r * r
    if shape not in {'rect', 'roundrect'}:
        raise ValueError(f'unsupported pad geometry: {shape}')
    return x <= hx and y <= hy


class Board:
    def __init__(self, pcb_path=PCB, netlist_path=XML):
        pcb = sexpr(Path(pcb_path).read_text())
        xml = ET.parse(netlist_path)
        self.raw = pcb
        self.values = {c.get('ref'): c.findtext('value') for c in xml.findall('./components/comp')}
        self.net_names = {n[1]: n[2] for n in items(pcb, 'net')}
        self.xml_nets = {f'{p.get("ref")}:{p.get("pin")}': n.get('name')
                         for n in xml.findall('./nets/net') for p in n}
        self.pads = {}
        self.pad_shapes = {}
        for fp in items(pcb, 'footprint'):
            ref = next(p[2] for p in items(fp, 'property') if p[1] == 'Reference')
            loc = floats(fp, 'at')
            layer = one(fp, 'layer')[1]
            for p in items(fp, 'pad'):
                net = next(items(p, 'net'), None)
                if net:
                    at = floats(p, 'at')
                    self.pads[f'{ref}:{p[1]}'] = (net[2], pad_xy(loc, loc[2] if len(loc) > 2 else 0,
                                                            at), floats(p, 'size'), layer)
                    self.pad_shapes[f'{ref}:{p[1]}'] = (p[3], at[2] if len(at) > 2 else 0)
        self.graph = {}
        for s in items(pcb, 'segment'):
            name = self.net_names[one(s, 'net')[1]]
            a, b, layer = floats(s, 'start'), floats(s, 'end'), one(s, 'layer')[1]
            self.add(name, (*a, layer), (*b, layer), math.dist(a, b), floats(s, 'width')[0])
        for v in items(pcb, 'via'):
            name, point = self.net_names[one(v, 'net')[1]], floats(v, 'at')
            lo, hi = (LAYER_ORDER.index(layer) for layer in one(v, 'layers')[1:])
            # All pairwise transitions here are on the same barrel; the graph
            # counts using a barrel once (not once per crossed layer).
            for i in range(lo, hi):
                for j in range(i+1, hi+1):
                    self.add(name, (*point, LAYER_ORDER[i]), (*point, LAYER_ORDER[j]), 0, None)
        self.arc_nets = {self.net_names[one(a, 'net')[1]] for a in items(pcb, 'arc')}
        self.ground = []
        for z in items(pcb, 'zone'):
            if one(z, 'net_name')[1] == 'GND':
                for p in items(z, 'filled_polygon'):
                    if one(p, 'layer')[1] == 'In1.Cu':
                        coords = [(float(c[1]), float(c[2])) for c in one(p, 'pts')[1:]]
                        xs, ys = zip(*coords)
                        self.ground.append((min(xs), max(xs), min(ys), max(ys), coords))

    def add(self, name, a, b, length, width):
        graph = self.graph.setdefault(name, {})
        graph.setdefault(a, []).append((b, length, width))
        graph.setdefault(b, []).append((a, length, width))

    def same(self, *pins):
        names = {self.pads[p][0] for p in pins} | {self.xml_nets[p] for p in pins}
        if len(names) != 1:
            raise ValueError(f'PCB/XML net mismatch: {pins}: {names}')
        return names.pop()

    def endpoint(self, pin, graph):
        _, point, size, layer = self.pads[pin]
        shape, angle = self.pad_shapes[pin]
        candidates = [p for p in graph if p[2] == layer and
                      point_in_pad(p[:2], point, size, angle, shape)]
        if not candidates:
            raise ValueError(f'{pin}: no track vertex inside SMD pad {point}')
        nearest = min(candidates, key=lambda p: math.dist(p[:2], point))
        return nearest

    def paths(self, source, *targets):
        name = self.same(source, *targets)
        if name in self.arc_nets:
            raise ValueError(f'{name}: curved tracks are not supported')
        graph = self.graph[name]
        start = self.endpoint(source, graph)
        queue, visited = [(0, start, [])], set()
        pending = {self.endpoint(p, graph): p for p in targets}
        result = {}
        while queue and pending:
            d, a, path = heapq.heappop(queue)
            if a in visited:
                continue
            visited.add(a)
            if a in pending:
                result[pending.pop(a)] = path
            for b, length, width in graph[a]:
                if b not in visited:
                    heapq.heappush(queue, (d + (length if width is not None else 0.2),
                                           b, path + [(a, b, length, width)]))
        if pending:
            raise ValueError(f'{name}: unrouted pad(s): {list(pending.values())}')
        return result

    def over_ground(self, x, y):
        for xmin, xmax, ymin, ymax, coords in self.ground:
            if xmin <= x <= xmax and ymin <= y <= ymax:
                inside = False
                x0, y0 = coords[-1]
                for x1, y1 in coords:
                    if (y0 > y) != (y1 > y) and x < (x1-x0)*(y-y0)/(y1-y0)+x0:
                        inside = not inside
                    x0, y0 = x1, y1
                if inside:
                    return True
        return False

    def geometry(self, path):
        lengths = {}
        widths = set()
        vias = 0
        top_with_ground = 0.0
        for a, b, length, width in path:
            if width is None:
                vias += 1
            else:
                lengths[a[2]] = lengths.get(a[2], 0.0) + length
                widths.add(width)
                if a[2] == 'F.Cu' and length > 0:
                    steps = math.ceil(length / 0.05)
                    for i in range(steps):
                        f = (i + 0.5) / steps
                        if self.over_ground(a[0]+f*(b[0]-a[0]), a[1]+f*(b[1]-a[1])):
                            top_with_ground += length / steps
        return {'mm': sum(lengths.values()), 'layers_mm': dict(sorted(lengths.items())),
                'widths_mm': sorted(widths), 'via_transitions': vias,
                'top_over_l2_gnd_mm': top_with_ground}


def extract():
    board = Board()
    cases = {}
    for sign, ref, a, b, esd, esp in [('dp', 'R4', 'A6', 'B6', 1, 24), ('dm', 'R3', 'A7', 'B7', 2, 23)]:
        assert board.values[ref] == '22R'
        rp = board.paths(f'{ref}:1', f'J1:{a}', f'J1:{b}', f'U2:{esd}')
        # The same-net routes form a tree; locate taps by matching path prefixes.
        def branch(path, trunk):
            return next((i for i, (x, y) in enumerate(zip(path, trunk)) if x != y),
                        min(len(path), len(trunk)))
        cases[sign] = {'source': f'{ref}:1', 'routes': rp, 'contacts': (f'J1:{a}', f'J1:{b}'),
                       'esd': f'U2:{esd}', 'branch': branch,
                       'esp': board.paths(f'U1:{esp}', f'{ref}:2')[f'{ref}:2']}
    uart = {}
    for channel in range(1, 5):
        n = channel * 100
        assert board.values[f'R{n+2}'] == '47k'
        assert board.values[f'U{n+2}'] == 'SN74LVC1G125'
        assert board.same(f'R{n+2}:2', 'U1:3') == '3V3'
        assert board.same(f'U{n+2}:1', f'U{n+2}:3', 'U1:1') == 'GND'
        board.same(f'U{n+2}:5', f'U{n+1}:6', f'U{n}:5')
        uart[channel] = (board.paths(f'U1:{11+channel}', f'U{n+2}:2', f'R{n+2}:1'),
                         board.paths(f'U{n+2}:4', f'U{n}:6')[f'U{n}:6'])
    assert [board.values[r] for r in ('R18', 'R19', 'C8')] == ['330k 1%', '220k 1%', '100nF']
    board.same('J2:1', 'R18:1', 'U3:2', 'U3:3')
    board.same('C8:2', 'R19:2', 'U1:1')
    adc = board.paths('U1:5', 'R18:2', 'R19:1', 'C8:1')
    return board, cases, uart, adc


if __name__ == '__main__':
    board, usb, uart, adc = extract()
    for sign, case in usb.items():
        print(sign, {p: board.geometry(v) for p, v in case['routes'].items()}, 'ESP:', board.geometry(case['esp']))
        for p, v in case['routes'].items():
            print(p, [(a, b, round(length, 3), w) for a, b, length, w in v])
    for i, (paths, rx) in uart.items():
        print('UART', i, {p: board.geometry(v) for p, v in paths.items()}, 'RX:', board.geometry(rx))
    print('ADC', {p: board.geometry(v) for p, v in adc.items()})
