"""Read mechanical datums straight from the checked KiCad board (drawing XY)."""

from dataclasses import dataclass
from math import cos, radians, sin, sqrt
from pathlib import Path

from sexpdata import loads

BOARD = Path(__file__).resolve().parents[1] / "pcb" / "AirKVM-Pebble.kicad_pcb"


def records(node, key):
    return [item for item in node if isinstance(item, list) and item and str(item[0]) == key]


def get(node, key):
    return records(node, key)[0][1:]


def rect_bounds(points):
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


@dataclass(frozen=True)
class Footprint:
    node: list

    @property
    def at(self):
        return tuple(get(self.node, "at")[:2])

    @property
    def side(self):
        return get(self.node, "layer")[0][0]

    def xy(self, point):
        # A flipped footprint's stored coordinates are already in board view.
        _, _, *rotation = get(self.node, "at")
        a = radians(rotation[0] if rotation else 0)
        x, y = point
        return (self.at[0] + x * cos(a) + y * sin(a),
                self.at[1] - x * sin(a) + y * cos(a))

    def bounds(self, layer):
        points = [self.xy(get(line, end)) for key in ("fp_line", "fp_rect")
                  for line in records(self.node, key) if get(line, "layer") == [layer]
                  for end in ("start", "end")]
        return rect_bounds(points)

    @property
    def pads(self):
        return {p[1]: p for p in records(self.node, "pad")}

    def pad_xy(self, number):
        return self.xy(get(self.pads[str(number)], "at")[:2])


@dataclass(frozen=True)
class Board:
    thickness: float
    edges: tuple
    outline: tuple
    radius: float
    footprints: dict
    antenna: tuple

    @property
    def holes(self):
        return tuple((self.footprints[h].at, get(self.footprints[h].pads[""], "drill")[0])
                     for h in ("H1", "H2"))

    @property
    def pogo(self):
        j4 = self.footprints["J4"]
        return tuple((j4.pad_xy(i), get(j4.pads[str(i)], "size")[0],
                      get(j4.pads[str(i)], "net")[-1]) for i in range(1, 6))


def read_board(path=BOARD):
    root = loads(path.read_text(encoding="utf-8"))
    footprints = {prop[2]: Footprint(fp) for fp in records(root, "footprint")
                  for prop in records(fp, "property") if prop[1] == "Reference"}
    edges = tuple(tuple(tuple(get(e, k)) for k in path)
                  for name, path in (("gr_line", ("start", "end")),
                                     ("gr_arc", ("start", "mid", "end")))
                  for e in records(root, name) if get(e, "layer") == ["Edge.Cuts"])
    # A0 uses four lines and four tangent quarter arcs. Do not silently replace
    # a different outline by its bounding rectangle.
    if (len(edges) != 8 or sum(len(e) == 3 for e in edges) != 4
            or len([e for e in root if isinstance(e, list) and str(e[0]).startswith("gr_")
                    and records(e, "layer") and get(e, "layer") == ["Edge.Cuts"]]) != 8):
        raise ValueError("Expected A0's rounded-rectangle Edge.Cuts")
    outline = rect_bounds([p for e in edges for p in (e[0], e[-1])])
    x0, y0, x1, y1 = outline
    r = abs(edges[-1][0][0] - edges[-1][-1][0])
    lines = [((x0 + r, y0), (x1 - r, y0)), ((x1, y0 + r), (x1, y1 - r)),
             ((x1 - r, y1), (x0 + r, y1)), ((x0, y1 - r), (x0, y0 + r))]
    if not r or {frozenset(e) for e in lines} != {frozenset(e) for e in edges if len(e) == 2}:
        raise ValueError("Expected tangent straight edges")
    ends = [(lines[i][-1], lines[(i + 1) % 4][0]) for i in range(4)]
    mids = [(x1-r+r/sqrt(2), y0+r-r/sqrt(2)), (x1-r+r/sqrt(2), y1-r+r/sqrt(2)),
            (x0+r-r/sqrt(2), y1-r+r/sqrt(2)), (x0+r-r/sqrt(2), y0+r-r/sqrt(2))]
    for arc in (edge for edge in edges if len(edge) == 3):
        k = [frozenset(p) for p in ends].index(frozenset((arc[0], arc[-1])))
        if any(abs(a-b) > 1e-5 for a, b in zip(arc[1], mids[k])):
            raise ValueError("Expected quarter-circle Edge.Cuts arcs")
    zone, = [z for z in records(footprints["U1"].node, "zone")
             if records(z, "keepout") and get(z, "name")[0].startswith("ESP antenna:")]
    # Footprint zone polygon is stored in absolute board drawing coordinates.
    antenna = tuple(tuple(p[1:]) for p in get(get(zone, "polygon"), "pts"))
    return Board(get(get(root, "general"), "thickness")[0], edges, outline, r,
                 footprints, antenna)
