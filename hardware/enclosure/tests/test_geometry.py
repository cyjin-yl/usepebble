"""Nominal CAD assembly checks; these do not substitute for printed coupons."""

from collections import Counter
from itertools import combinations, product
from math import dist, hypot, tau
from pathlib import Path
from struct import Struct, unpack_from

import cadquery as cq
import pytest

from hardware.enclosure.generate import HERE, Enclosure, box, centered, disc, grow, print_orientation, rounded


@pytest.fixture(scope="module")
def design():
    return Enclosure()


@pytest.fixture(scope="module")
def parts(design):
    return design.solids()


def clear(a, b, name):
    overlap = a.intersect(b).Volume()
    assert overlap < 1e-5, (name, overlap)


def contains(solid, gauge):
    assert gauge.cut(solid).Volume() < 1e-5


def test_board_source_datums(design):
    b = design.board
    assert (b.outline, b.radius, b.thickness) == ((0, 0, 56, 47), 5, 1.2)
    assert b.holes == (((3.5, 22.25), 2.7), ((52.8, 44), 2.7))
    assert [(b.footprints[k].at, b.footprints[k].side) for k in ("J1", "SW1", "J3", "J4")] == [
        ((28, 44.4), "F"), ((17, 42.5), "B"), ((31.8, 29.2), "B"), ((43, 44.3), "B")]
    assert design.usb == pytest.approx((23.53, 40.725, 32.47, 48.075))
    assert [b.footprints["J3"].pad_xy(i)[1] for i in range(1, 5)] == pytest.approx([29.2, 26.66, 24.12, 21.58])
    assert b.antenna == ((20.3, .3), (35.7, .3), (35.7, 5.5), (20.3, 5.5))
    assert [xy[0] for xy, _, _ in b.pogo] == pytest.approx([37.92, 40.46, 43, 45.54, 48.08])
    assert all(xy[1] == 44.3 and size == 1.65 for xy, size, _ in b.pogo)
    assert [net for _, _, net in b.pogo] == ["GND", "/DOCK_5V", "/I2C_SDA", "/I2C_SCL", "/DOCK_GPIO"]


def test_pebble_envelope(design, parts):
    top, bottom = parts["top-shell"], parts["bottom-shell"]
    b = cq.Compound.makeCompound([top, bottom]).BoundingBox()
    assert (b.xlen, b.ylen, b.zlen) == pytest.approx((70, 60, 23), abs=.30)
    assert (b.zmin, b.zmax) == pytest.approx((0, 23), abs=1e-5)

    # The actual shells roll in toward both ends, not just at a small fillet.
    def span(shape, z):
        b = cq.Workplane("XY").add(shape).section(z).val().BoundingBox()
        return b.xlen, b.ylen

    for (a, c, d) in zip(span(bottom, 1), span(bottom, 4), span(bottom, 11)):
        assert a+3 < c < d-3
    for (a, c, d) in zip(span(top, 22.9), span(top, 22), span(top, 16)):
        assert a+8 < c < d-3


def test_printable_and_no_assembled_interference(design, parts):
    for name, shape in parts.items():
        assert shape.isValid() and len(shape.Solids()) == 1, name
    solids = dict(parts, pcb=design.pcb(), cell=design.battery(), lens=design.lens())
    for (n, a), (m, b) in combinations(solids.items(), 2):
        clear(a, b, f"{n} / {m}")


def test_assembly_motion_and_reverse_key(design, parts):
    p = design.p
    body = box(design.usb, design.top_z, design.top_z+p.usb_body_h)
    pcb = design.pcb().fuse(body)
    lower = parts["bottom-shell"]
    lid = parts["top-shell"]
    dock = parts["dock-cradle"].fuse(parts["pogo-carrier"])
    for z in (.15, .65, 1.5, 4, 8):
        clear(lower, pcb.translate((0, 0, z)), ("board drop", z))
        clear(pcb, lid.translate((0, 0, z)), ("lid close", z))
        clear(lower, lid.translate((0, 0, z)), ("lid over lower", z))
        clear(lower.translate((0, 0, z)), dock, ("dock entry", z))
        clear(parts["pogo-carrier"].translate((0, 0, z)), parts["dock-cradle"], ("carrier removal", z))
    reversed_lower = lower.rotate((28, -23.5, 0), (28, -23.5, 1), 180)
    first_contact = p.pin_free + p.ground_lead
    assert reversed_lower.translate((0, 0, first_contact)).intersect(dock).Volume() > 10
    # Straight key walls start engaging before the longest (ground) probe.
    assert design.key_z - .35 > first_contact + .15
    for xy, d in p.key_sites:
        clear(lower, disc(xy, d + .10, -.01, design.key_z+.1), "key allowance")
        contains(parts["dock-cradle"], disc(xy, d-.05, 0, design.key_z-.36))
    pocket_center = ((design.flange_xy[0]+design.flange_xy[2])/2,
                     -(design.flange_xy[1]+design.flange_xy[3])/2, 0)
    wrong_carrier = parts["pogo-carrier"].rotate(pocket_center, (*pocket_center[:2], 1), 180)
    assert wrong_carrier.intersect(parts["dock-cradle"]).Volume() > 1


def test_dock_tracks_curved_underside(design, parts):
    lower, dock = parts["bottom-shell"], parts["dock-cradle"]
    # Sample the flanks and rear shoulders at three heights, clear of the
    # open front, finger scoop, service scallop and vertical carrier relief.
    for z, turn in product((.75, 2.5, 3.5), (0, .5, .625, .8125, .875)):
        v = design.loft.parameter_at(z)
        p = design.loft.surface.Value(tau*turn, v)
        vertex = cq.Vertex.makeVertex(p.X(), p.Y(), p.Z())
        assert vertex.distance(lower) < 1e-5
        assert .15 < vertex.distance(dock) < design.p.dock_fit+.03


def test_usb_insertion_and_screw_access(design, parts):
    p = design.p
    x0, y0, x1, mouth = design.usb
    shell = parts["top-shell"].fuse(parts["bottom-shell"])
    # Tolerance on body width/height; 3.46 top-mounted height from GCT drawing.
    clear(shell, box((x0-.16, y0-.15, x1+.16, mouth+.15), design.top_z-.15,
                     design.top_z+p.usb_body_h+.15), "USB receptacle tolerance")
    clear(shell, box((21.2, mouth-.11, 34.8, design.tool_xy[3]),
                     design.usb_center-3.30, design.usb_center+3.30), "plug overmold sweep")
    for xy, diameter in design.board.holes:
        assert diameter >= p.screw_major+.15
        engagement = p.screw_length-(p.screw_seat-p.board_bottom)
        clear(parts["top-shell"], disc(xy, 4.8, p.screw_seat+.03, p.shell_top+6), "head/tool")
        clear(parts["top-shell"], disc(xy, p.screw_major+.12, design.top_z-.25, p.shell_top), "shank")
        clear(parts["bottom-shell"], disc(xy, p.screw_pilot-.04, p.board_bottom-engagement,
                                          p.board_bottom+.2), "pilot open")
        assert 3.5 < engagement < p.pilot_depth
        # A low head is fully recessed even on the lid's sloped shoulder.
        head = disc(xy, 4.8, p.screw_seat, p.screw_seat+2.2)
        contains(design.loft.solid(p.seam, p.shell_top), head)


def test_pair_stroke_and_recess(design, parts):
    p = design.p
    lower = parts["bottom-shell"]
    sw_clear = box(design.board.footprints["SW1"].bounds("B.CrtYd"),
                   p.board_bottom-p.switch_height, p.board_bottom)
    clear(lower, sw_clear, "switch body/actuator")
    free_gap = p.board_bottom-p.switch_height-p.pair_rest
    assert free_gap == pytest.approx(.20)
    assert p.pair_stroke-free_gap == pytest.approx(.40)
    assert parts["pair-cap"].BoundingBox().zmin >= .20
    for travel in (0, .2, .4, .6):
        for name in ("pair-plunger", "pair-cap"):
            clear(lower, parts[name].translate((0, 0, travel)), (name, travel))
    assert lower.intersect(parts["pair-cap"].translate((0, 0, .66))).Volume() > .1


def test_pogo_starting_travel_and_pad_tolerance(design, parts):
    p = design.p
    keys = [xy for xy, _ in p.key_sites]
    # Worst-case residual float: two circular keys bound yaw; add configured
    # carrier XY float, Ø2.70 vs ≥Ø2.43 PCB locator shafts, and positional error
    # allowance for measured coupons. The budget must fit a circular pad.
    key_spacing = dist(*keys)
    for i, (xy, land, net) in enumerate(design.board.pogo):
        v = tuple(b-a for a, b in zip(*keys))
        t = sum((u-a)*d for u, a, d in zip(xy, keys[0], v))/key_spacing**2
        q = tuple(a + max(0, min(1, t))*d for a, d in zip(keys[0], v))
        xy_error = (p.key_fit + 2*p.key_fit*dist(xy, q)/key_spacing
                    + hypot(p.carrier_fit, p.carrier_fit) + (2.70-2.43)/2 + .08)
        assert xy_error+p.pin_tip/2 < land/2, (i, xy_error)
        clear(parts["pogo-carrier"], disc(xy, .92, -2.65, p.pin_top_support+.01), "barrel")
        for dx, dy in product((-.28, .28), repeat=2):
            clear(parts["bottom-shell"], disc((xy[0]+dx, xy[1]+dy), p.pin_tip,
                                               -.01, p.board_bottom+.1), "J4 shaft travel")
        compression = p.pin_free + (p.ground_lead if net == "GND" else 0)
        assert .45 <= compression <= 1.0  # before physical ±0.15 mm height check
    assert p.ground_lead > .30  # still first if both heights are within ±0.15


def test_oled_battery_wire_and_coax_service(design, parts):
    p = design.p
    module = box(centered(p.oled_center, p.oled_module[0]+.6, p.oled_module[1]+.6),
                 p.ceiling-p.oled_module[2]-.30, p.ceiling-.01)
    clear(parts["top-shell"], module, "remote OLED & bezel clearance")
    clear(parts["top-shell"], design.j2_plug(), "JST plug and local roof pocket")
    top = parts["top-shell"]
    bottom = parts["bottom-shell"]
    # Verify the flat lens stays below the doubly curved crown on all sides.
    pocket = rounded(grow(centered(design.oled_active, *p.oled_lens[:2]), .17), 1.1,
                     p.lens_seat, p.lens_seat+p.oled_lens[2]+.05)
    contains(design.loft.solid(p.seam, p.shell_top), pocket)
    clear(top, pocket, "lens pocket")
    x, y = p.oled_aperture
    clear(top, box(centered(design.oled_active, x-1, y-1), p.ceiling-.1,
                   p.shell_top+.1), "OLED viewing path (without lens)")
    battery = box(grow(p.cell_xy, .30), p.floor+.27, design.battery().BoundingBox().zmax+.35)
    clear(bottom, battery, "cell tolerance / removal")
    clear(design.pcb(), battery, "no PCB compression on cell")
    for ref, side, h in (("J3", "B.CrtYd", 2.60), ("J2", "F.CrtYd", 1.40)):
        tails = box(design.board.footprints[ref].bounds(side), p.board_bottom-h, p.board_bottom)
        clear(bottom, tails, f"{ref} solder tails and harness termination")
        clear(battery, tails, f"{ref} cell clearance")
    race = box((56.04, 26.4, 57.08, 30.8), p.board_bottom-1.6, p.seam+1.5)
    for part in (top, bottom, design.pcb()):
        clear(part, race, "rear side harness pass over PCB edge")
    clear(bottom, box((27.7, 32.1, 35.9, 34.9), p.floor+.05, 4.3), "floor harness race")
    for xy in design.coax_paths():
        clear(top, box(xy, p.seam+.03, 17.6), "coax seam exit")


def test_antenna_and_magnet_clearance(design, parts):
    p = design.p
    near = box(*design.rf_xyz)
    for name, part in parts.items():
        clear(part, near, (name, "air-only antenna reserve"))
    metal = box(*design.rf_metal_xyz)
    clear(metal, design.battery(), "cell outside 15 mm material reserve")
    for xy in p.magnets:
        m = disc(xy, 6.0, -2.15, 2.15)
        for name in ("bottom-shell", "dock-cradle"):
            clear(parts[name], m, (name, "magnet pocket"))
        clear(metal, m, "magnet outside RF exclusion")
        clear(design.battery(), m, "magnet to cell")
    for xy, _ in design.board.holes:
        clear(metal, disc(xy, 4.8, p.screw_seat, p.shell_top), "screw head")
        clear(metal, disc(xy, p.screw_major, p.board_bottom-4.5, p.screw_seat), "screw shaft")
    for xy in (design.wire_edge_xy, design.wire_floor_xy, *design.coax_paths()):
        clear(metal, box(xy, 2.65, 17.7), "cable outside RF exclusion")


def test_structural_15mm_walls(design, parts):
    p = design.p
    assert p.lip_wall >= 1.5
    assert p.lens_seat - p.ceiling >= 1.5
    j2 = design.j2_relief()
    roof_z = j2.BoundingBox().zmax
    contains(parts["top-shell"], j2.intersect(box(design.tool_xy, roof_z-1.50, roof_z))
             .translate((0, 0, 1.50)))
    assert (p.boss_od - p.screw_clear)/2 >= 1.5
    assert (8.55-p.pair_recess_d)/2 >= 1.5
    assert p.floor >= 1.5
    assert design.tower_xy[3]-design.pins[0][1]-p.pin_bore/2 >= 1.5-1.e-8
    for a, b in zip(design.pins, design.pins[1:]):
        assert dist(a, b)-p.pin_bore >= 1.5
    # Material witnesses after all booleans, including the thin regions where
    # the larger cutters (tongue, H2 relief, magnet and key) approach walls.
    for _, pocket in design.lip_features():
        b = pocket.BoundingBox()
        x = b.xmin-1.51 if b.xmin < design.center[0] else b.xmax+.01
        contains(parts["bottom-shell"], box((x, -b.ymax+.2, x+1.50, -b.ymin-.2), 12.6, 13.8))
    contains(parts["bottom-shell"], box((50.245, 43.98, 51.745, 44.02), 7.5, 8.3))
    contains(parts["top-shell"], box((39, 32.15, 40.50, 32.7), p.lens_seat-1.50, p.lens_seat))
    contains(parts["dock-cradle"], box((39.5, 43.2, 41.5, 44), -10.48, -8.98))
    contains(parts["bottom-shell"], box((.09, 29.35, 1.59, 29.65), .01, 2.20))  # outboard magnet wall
    for xy in p.magnets:
        contains(parts["bottom-shell"], disc(xy, p.magnet_pocket_d-.03,
                                            p.magnet_pocket_z+.025, p.magnet_pocket_z+1.525))
    for xy, d in p.key_sites:
        contains(parts["bottom-shell"], disc(xy, d+.10, design.key_z+.28, design.key_z+1.78))


def mesh_volume(path):
    data = Path(path).read_bytes()
    count, = unpack_from("<I", data, 80)
    facets = Struct("<12fH")
    assert len(data) == 84 + count*facets.size
    edges = Counter()
    signed_vol = 0
    vertices = set()
    for row in facets.iter_unpack(data[84:]):
        a, b, c = row[3:6], row[6:9], row[9:12]
        assert len({a, b, c}) == 3
        vertices.update((a, b, c))
        for i, j in ((a, b), (b, c), (c, a)):
            edges[tuple(sorted((i, j)))] += 1
        signed_vol += (a[0]*(b[1]*c[2]-b[2]*c[1]) + a[1]*(b[2]*c[0]-b[0]*c[2])
                       + a[2]*(b[0]*c[1]-b[1]*c[0])) / 6
    assert set(edges.values()) == {2}, (path, Counter(edges.values()))
    assert min(v[2] for v in vertices) == pytest.approx(0, abs=1e-5)
    return signed_vol, tuple((min(v[i] for v in vertices), max(v[i] for v in vertices)) for i in range(3))


def test_checked_exports_match_source(design, parts):
    folder = HERE / "models"
    for name, expected in parts.items():
        step = cq.importers.importStep(str(folder / f"{name}.step")).val()
        assert step.isValid() and len(step.Solids()) == 1
        # STEP can split/retrim the spline faces, changing OCCT's numerical
        # integration slightly even when the two volumes coincide geometrically.
        volume = pytest.approx(expected.Volume(), rel=1e-5, abs=1e-4)
        assert step.Volume() == volume, name
        assert step.intersect(expected).Volume() == volume, name
        stl_volume, bounds = mesh_volume(folder / f"{name}.stl")
        assert stl_volume == pytest.approx(expected.Volume(), rel=.025)
        b = print_orientation(name, expected).BoundingBox()
        assert (*bounds[0], *bounds[1], *bounds[2]) == pytest.approx(
            (b.xmin, b.xmax, b.ymin, b.ymax, b.zmin, b.zmax), abs=.04)
    assembly = cq.importers.importStep(str(folder / "pebble-a0-assembly.step")).val()
    assert len(assembly.Solids()) == len(parts)+3
