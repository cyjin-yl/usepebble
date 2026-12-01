"""Parametric Pebble A0 printable enclosure. All design XY is KiCad top view.

Solids are assembled in a right-handed frame (x, -y, z), with Z=0 at the
shell-to-dock seat. STEP preserves that frame; STL parts are oriented for print.
"""

from argparse import ArgumentParser
from dataclasses import dataclass
from math import cos, sin, tau
from pathlib import Path
from struct import Struct, pack

import cadquery as cq
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge, BRepBuilderAPI_MakeFace
from OCP.BRepLib import BRepLib
from OCP.Geom import Geom_BSplineCurve, Geom_BSplineSurface
from OCP.TColgp import TColgp_Array1OfPnt, TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.gp import gp_Pnt

if __package__:
    from .pcb_datums import read_board, rect_bounds
else:  # direct script invocation
    from pcb_datums import read_board, rect_bounds

HERE = Path(__file__).resolve().parent


def box(bounds, z0, z1):
    x0, y0, x1, y1 = bounds
    return cq.Solid.makeBox(x1 - x0, y1 - y0, z1 - z0, (x0, -y1, z0))


def grow(bounds, amount):
    x0, y0, x1, y1 = bounds
    return x0 - amount, y0 - amount, x1 + amount, y1 + amount


def centered(xy, width, depth):
    x, y = xy
    return x-width/2, y-depth/2, x+width/2, y+depth/2


def disc(xy, diameter, z0, z1):
    x, y = xy
    return cq.Solid.makeCylinder(diameter/2, z1-z0, (x, -y, z0))


def rounded(bounds, radius, z0, z1):
    return cq.Workplane(obj=box(bounds, z0, z1)).edges("|Z").fillet(radius).val()


def clipped_rect(bounds, corner, z0, z1):
    x0, y0, x1, y1 = bounds
    return (cq.Workplane("XY", origin=(0, 0, z0))
            .polyline([(x0, -y0), (x1, -y0), (x1, -y1),
                       (x0+corner, -y1), (x0, -(y1-corner))])
            .close().extrude(z1-z0).val())


class PebbleLoft:
    """Tensor-product loft: one periodic plan spline along a C2 meridian.

    These are cubic B-spline control rows, not cross sections. Each row gives
    two semi-axes, a Y shift from the PCB center, and a height. The lower rows
    roll out tangentially from the dock seat. The upper rows close to a convex
    crown with a horizontal tangent; there are no exterior fillet faces.
    """

    rows = (
        (28.15, 22.4, 2.5, 0.0),  # flat seat under the outboard magnet
        (29.2, 24.5, 2.5, 0.0),
        (31.9, 27.1, 2.2, 2.7),
        (34.0, 29.1, 1.3, 6.2),
        (35.04, 30.0, .3, 10.3),
        (35.04, 30.0, 0., 14.5),
        (34.2, 29.5, 0., 18.0),
        (32.7, 28.1, 0., 22.05),
        (28.1, 23.6, 0., 22.94),
        (17.5, 14.7, 0., 23.0),
        (0., 0., 0., 23.0),
    )

    def __init__(self, center, height, allowance=0):
        # Blend a squircle and ellipse radially: broad corners clear the PCB
        # and the ellipse component keeps curvature along the four sides.
        samples = 32
        plan_poles = TColgp_Array1OfPnt(1, samples)
        plan_knots = TColStd_Array1OfReal(1, samples+1)
        plan_mults = TColStd_Array1OfInteger(1, samples+1)
        for i in range(samples+1):
            plan_knots.SetValue(i+1, i*tau/samples)
            plan_mults.SetValue(i+1, 1)

        def planar_point(i):
            angle = i*tau/samples
            c, s = cos(angle), sin(angle)
            r = .18 + .82 * (c**4 + s**4)**(-.25)
            return cq.Vector(r*c, r*s, 0)

        # With simple periodic knots the cubic is C2 even across its seam.
        # Precompensate once for the spline's 1/6, 4/6, 1/6 smoothing at knots.
        points = [planar_point(i) for i in range(samples)]
        for i, point in enumerate(points):
            chord = (points[i-1] + points[(i+1) % samples])/2
            plan_poles.SetValue(i+1, (point+(point-chord)/3).toPnt())
        plan = Geom_BSplineCurve(plan_poles, plan_knots, plan_mults, 3, True)
        cx, cy = center
        count = len(self.rows)
        poles = TColgp_Array2OfPnt(1, plan.NbPoles(), 1, count)
        for i in range(1, plan.NbPoles()+1):
            point = plan.Pole(i)
            for j, (a, b, dy, z) in enumerate(self.rows, 1):
                pad = allowance if a else 0  # preserve the crown pole
                poles.SetValue(i, j, gp_Pnt(cx+(a+pad)*point.X(), -cy-dy+(b+pad)*point.Y(),
                                           z*height/self.rows[-1][-1]))
        knots = TColStd_Array1OfReal(1, count-2)
        mults = TColStd_Array1OfInteger(1, count-2)
        for i in range(1, count-1):
            knots.SetValue(i, i-1)
            mults.SetValue(i, 4 if i in (1, count-2) else 1)
        self.surface = Geom_BSplineSurface(poles, plan.Knots(), knots, plan.Multiplicities(),
                                          mults, plan.Degree(), 3, True, False)
        self.height = height

    def parameter_at(self, z):
        # Z is monotone and independent of the circumferential parameter.
        _, _, lo, hi = self.surface.Bounds()
        if z == 0:
            return lo
        if z == self.height:
            return hi
        for _ in range(48):
            mid = (lo+hi)/2
            if self.surface.Value(0, mid).Z() < z:
                lo = mid
            else:
                hi = mid
        return (lo+hi)/2

    def wire_at(self, v):
        edge = cq.Edge(BRepBuilderAPI_MakeEdge(self.surface.VIso(v)).Edge())
        return cq.Wire.assembleEdges([edge])

    def solid(self, z0, z1):
        u0, u1, _, _ = self.surface.Bounds()
        v0, v1 = self.parameter_at(z0), self.parameter_at(z1)
        faces = [cq.Face(BRepBuilderAPI_MakeFace(self.surface, u0, u1, v0, v1, 1e-7).Face()),
                 cq.Face.makeFromWires(self.wire_at(v0))]
        # The nominal loft has a pole rather than a planar cap at the crown.
        if z1 < self.height:
            faces.append(cq.Face.makeFromWires(self.wire_at(v1)))
        solid = cq.Solid.makeSolid(cq.Shell.makeShell(faces))
        BRepLib.OrientClosedSolid_s(solid.wrapped)
        return solid


@dataclass(frozen=True)
class Params:
    board_bottom: float = 11.0
    seam: float = 14.0
    shell_top: float = 23.0
    ceiling: float = 19.8
    floor: float = 2.65
    pcb_xy_clear: float = 0.45
    lower_skin: float = 1.65
    lip_wall: float = 1.55
    lip_gap: float = 0.25
    lip_height: float = 1.40
    screw_major: float = 2.50
    screw_clear: float = 2.75
    screw_pilot: float = 2.10
    boss_od: float = 5.80
    head_d: float = 5.10
    screw_seat: float = 18.80  # below the curved H2 shoulder
    screw_length: float = 12.0
    pilot_depth: float = 5.10
    usb_body_h: float = 3.31  # GCT USB4105 rev B4, not defined by the land pattern
    usb_center_h: float = 1.73
    usb_overmold: tuple = (14.0, 7.0)
    oled_center: tuple = (33.0, 32.4)
    oled_active_offset: tuple = (0.0, 0.0)  # measure glass vs module on receipt
    oled_module: tuple = (22.0, 17.0, 2.30)
    oled_aperture: tuple = (11.4, 6.6)
    oled_lens: tuple = (15.8, 10.8, 0.90)
    lens_seat: float = 21.85
    cell_xy: tuple = (11.0, 22.0, 28.0, 37.5)
    cell_h: float = 4.50  # inclusive of pack wrap/protection; not a selected SKU
    switch_height: float = 4.30
    plunger_d: float = 2.30
    pair_bore: float = 2.80
    pair_rest: float = 6.50
    pair_stroke: float = 0.60
    pair_cap_d: float = 4.80
    pair_recess_d: float = 5.40
    pair_recess_z: float = 2.35
    pin_bore: float = 1.00
    pin_tip: float = 0.40
    pin_top_support: float = 9.00
    pin_free: float = 0.65
    ground_lead: float = 0.35
    dock_low: float = -10.50
    dock_rim: float = 4.00
    dock_front: float = 8.40
    dock_fit: float = 0.35
    key_fit: float = 0.12  # radial, tuned after printing
    carrier_fit: float = 0.12  # per side, tuned after printing
    key_sites: tuple = (((6.4, 37.5), 5.0), ((48.8, 36.2), 4.4))
    magnets: tuple = ((4.8, 29.5), (48.0, 27.5))
    magnet_pocket_d: float = 6.35
    magnet_pocket_z: float = 2.25


class Enclosure:
    def __init__(self, board=None, params=Params()):
        self.board = board if board is not None else read_board()
        self.p = p = params
        self.top_z = p.board_bottom + self.board.thickness
        x0, y0, x1, y1 = self.board.outline
        self.center = ((x0+x1)/2, (y0+y1)/2)
        self.loft = PebbleLoft(self.center, p.shell_top)
        # Bounds for through-cutters, including the dock wall.
        self.tool_xy = centered(self.center, 80, 70)
        self.inner = grow(self.board.outline, p.pcb_xy_clear)
        fp = self.board.footprints
        self.usb = fp["J1"].bounds("F.Fab")
        self.usb_center = self.top_z + p.usb_center_h
        self.switch = fp["SW1"].at
        self.pins = tuple(xy for xy, _, _ in self.board.pogo)
        self.oled_active = tuple(a+b for a, b in zip(p.oled_center, p.oled_active_offset))
        self.tower_xy = grow(rect_bounds(self.pins), p.pin_bore/2 + 1.50)
        x0, y0, x1, y1 = self.tower_xy
        self.tower_slot = (x0-0.30, y0-0.38, x1+0.30, y1+0.43)
        self.flange_xy = (x0-3.20, y0-3.40, x1+3.10, y1+2.15)
        self.key_z = 1.60
        self.rf_xyz = (grow(rect_bounds(self.board.antenna), 0.70), 7.50, 19.35)
        self.rf_metal_xyz = (grow(rect_bounds(self.board.antenna), 15), -15, 28)
        self.wire_edge_xy = (55.55, 26.2, 57.12, 31.0)
        self.wire_floor_xy = (27.55, 32.0, 36.00, 35.0)
        self.pair_rest_pad = p.pair_recess_z - p.pair_stroke

    def board_profile(self, offset, z0, z1):
        return rounded(grow(self.board.outline, offset), self.board.radius+offset, z0, z1)

    def usb_cutters(self):
        p = self.p
        x0, y0, x1, mouth = self.usb
        x = (x0+x1)/2
        w, h = p.usb_overmold
        # J1 mounts on the top face, but the insertion zone crosses the seam.
        return (box((x0-.45, y0-.45, x1+.45, self.tool_xy[3]),
                    self.top_z-.45, self.top_z+p.usb_body_h+.45),
                box((x-w/2, mouth-.225, x+w/2, self.tool_xy[3]),
                    self.usb_center-h/2, self.usb_center+h/2))

    def j2_plug(self):
        x0, y0, x1, y1 = self.board.footprints["J2"].bounds("F.CrtYd")
        return box((x0-.18, y0-.25, x1+.22, y1+.35), self.top_z, 21.2)

    def j2_relief(self):
        x0, y0, x1, y1 = self.board.footprints["J2"].bounds("F.CrtYd")
        return rounded((x0-.60, y0-.70, x1+.60, y1+.85), .50,
                       self.p.ceiling-.10, 21.24)

    def coax_paths(self):
        for ref in ("J101", "J201", "J301", "J401"):
            x, y = self.board.footprints[ref].at
            x0, x1 = (self.tool_xy[0], x+.5) if x < self.center[0] else (x-.5, self.tool_xy[2])
            yield (x0, y-1.90, x1, y+1.90)

    def lip_features(self):
        p = self.p
        # Four wide, straight locating tongues, not delicate snap hooks. The
        # bottom's wall behind each tongue retains at least 1.5 mm of material.
        for x, sign, y in ((self.inner[0], 1, 15), (self.inner[0], 1, 34),
                           (self.inner[2], -1, 9.5), (self.inner[2], -1, 34.0)):
            a, b = sorted((x-(p.lip_wall+.07)*sign, x-.03*sign))
            xy = (a, y-2, b, y+2)
            yield (box(xy, p.seam-p.lip_height, p.seam+.33),
                   box(grow(xy, p.lip_gap), p.seam-p.lip_height-.18, p.seam+.10))

    def pcb(self):
        p = self.p
        return self.board_profile(0, p.board_bottom, self.top_z).cut(
            *(disc(xy, d, p.board_bottom-1, self.top_z+1) for xy, d in self.board.holes))

    def top(self):
        p = self.p
        shell = self.loft.solid(p.seam, p.shell_top).cut(
            self.board_profile(p.pcb_xy_clear, p.seam-1, p.ceiling), self.j2_relief())
        shell = shell.fuse(*(lip for lip, _ in self.lip_features()),
                          *(disc(xy, p.boss_od, self.top_z, p.ceiling+.4)
                            for xy, _ in self.board.holes))
        x, y = p.oled_center
        _, depth, _ = p.oled_module
        gap = 0.40
        rails = [box((x-10.5, a, x+10.5, b), p.ceiling-2.55, p.ceiling+.25)
                 for a, b in ((y-depth/2-gap-1.55, y-depth/2-gap),
                              (y+depth/2+gap, y+depth/2+gap+1.55))]
        shell = shell.fuse(*rails)
        cuts = list(self.usb_cutters()) + [box(xy, p.seam-.1, 17.7) for xy in self.coax_paths()]
        cuts += [box(self.wire_edge_xy, p.seam-.10, p.seam+1.6)]
        cuts += [rounded(centered(self.oled_active, *p.oled_aperture), .65, p.ceiling-1, p.shell_top+1),
                 rounded(grow(centered(self.oled_active, *p.oled_lens[:2]), .17), 1.1,
                         p.lens_seat, p.shell_top+1)]
        for xy, _ in self.board.holes:
            cuts += [disc(xy, p.screw_clear, self.top_z-1, p.shell_top+1),
                     disc(xy, p.head_d, p.screw_seat, p.shell_top+1)]
        return shell.cut(*cuts).clean()

    def battery(self):
        p = self.p
        return box(p.cell_xy, p.floor+.35, p.floor+.35+p.cell_h)

    def battery_rails(self):
        p = self.p
        x0, y0, x1, y1 = grow(p.cell_xy, .60)
        w = 1.55
        rails = [(x0-w, y0, x0, y1), (x1, y0, x1+w, y1),
                 (x0-w, y0-w, x1+w, y0), (x0-w, y1, x1+w, y1+w)]
        rail = box(rails[0], p.floor-.2, 4.35).fuse(*(box(b, p.floor-.2, 4.35) for b in rails[1:]))
        # Interrupt a keeper rail for a radiused harness turn and a pull tab.
        return rail.cut(box(self.wire_floor_xy, p.floor-.03, 5.2),
                        box((x0+4, y1-.1, x0+11, y1+w+.1), p.floor-.03, 5.2)).clean()

    def bottom(self):
        p = self.p
        outer = self.loft.solid(0, p.seam)
        # Keep the board drop vertical, but pull the lower cavity in and up
        # where the underside rolls away from the flat battery and PCB datums.
        inset = PebbleLoft(self.center, p.shell_top, -p.lower_skin)
        inner = inset.solid(p.floor-p.lower_skin, p.seam+1-p.lower_skin).translate((0, 0, p.lower_skin))
        cavity = self.board_profile(p.pcb_xy_clear, p.floor-.1, p.seam+1).intersect(inner)
        shell = outer.cut(cavity)
        shell = shell.fuse(self.battery_rails(), disc(self.switch, 8.55, p.floor-.2, p.pair_rest-1.50),
                          *(disc(xy, p.boss_od, p.floor-.2, p.board_bottom) for xy, _ in self.board.holes),
                          *(disc(xy, d+3.15, p.floor-.2, self.key_z+.26+1.55)
                            for xy, d in p.key_sites),
                          *(disc(xy, p.magnet_pocket_d+3.10, p.floor-.2, p.magnet_pocket_z+1.55)
                            for xy in p.magnets))
        # Pass-through only removes the floor; the relief above it is limited to
        # the carrier snout so H2 retains a full seating land at the PCB.
        keep = self.tower_xy
        snout_sweep = box(grow(keep, .16), p.floor-.05, p.pin_top_support+.15)
        cuts = [*self.usb_cutters(), *(slot for _, slot in self.lip_features()),
                box(self.wire_edge_xy, p.board_bottom-1.75, p.seam+.1),
                box(self.tower_slot, -1, p.floor+.03), snout_sweep,
                disc(self.switch, p.pair_bore, -1, p.pair_rest),
                disc(self.switch, p.pair_recess_d, -1, p.pair_recess_z)]
        for xy, _ in self.board.holes:
            cuts += [disc(xy, p.screw_pilot, p.board_bottom-p.pilot_depth, p.board_bottom+.1),
                     # H2's lid post reaches the rounded inner side wall.
                     disc(xy, p.boss_od+.35, self.top_z-.05, p.seam+.1)]
        cuts += [disc(xy, d+2*p.key_fit, -1, self.key_z+.26) for xy, d in p.key_sites]
        cuts += [disc(xy, p.magnet_pocket_d, -1, p.magnet_pocket_z) for xy in p.magnets]
        # Boss and pocket reinforcements must never protrude into the curved skin.
        return shell.intersect(outer).cut(*cuts).clean()

    def carrier(self):
        p = self.p
        flange = clipped_rect(self.flange_xy, 2.7, -2.60, -.28)
        tower = box(self.tower_xy, -2.8, p.pin_top_support)
        return flange.fuse(tower).cut(*(disc(xy, p.pin_bore, -3.1, p.pin_top_support+.2)
                                       for xy in self.pins)).clean()

    def dock(self):
        p = self.p
        rim = PebbleLoft(self.center, p.shell_top, p.dock_fit+2.15)
        wire = rim.wire_at(rim.parameter_at(p.dock_rim)).translate((0, 0, p.dock_low-p.dock_rim))
        outer = cq.Solid.extrudeLinear(wire, [], (0, 0, p.dock_rim-p.dock_low))
        x0, _, x1, y1 = self.tool_xy
        outer = outer.intersect(box((x0, p.dock_front, x1, y1), p.dock_low-1, p.dock_rim+1))
        outer = cq.Workplane(obj=outer).faces("<Z").edges().chamfer(.60).val()
        # The recess is the same meridian with XY clearance at every height.
        recess = PebbleLoft(self.center, p.shell_top, p.dock_fit).solid(0, p.dock_rim+1)
        dock = outer.cut(recess)
        keys = [cq.Workplane(obj=disc(xy, d, -.40, self.key_z)).faces(">Z")
                .edges().chamfer(.35).val() for xy, d in p.key_sites]
        dock = dock.fuse(*keys)
        # Carry the flange clearance through the curved rim so the carrier
        # still installs and lifts straight up without catching the flank.
        flange = clipped_rect(grow(self.flange_xy, p.carrier_fit), 2.7,
                              -2.60, p.dock_rim+1)
        # Open terminal well below carrier; a separate wire race runs out the
        # back. It is not a USB power design or a strain-relief connector.
        x0, y0, x1, y1 = self.tower_xy
        well = box((x0-.27, y0-.65, x1+.27, y1+.58), -8.55, .2)
        cable = box((x0+1.0, y0+1.7, x0+8.4, self.tool_xy[3]), -7.95, -3.00)
        scallop = box((18, 50.15, 37, self.tool_xy[3]), 1.25, p.dock_rim+1)
        finger_scoop = box((self.tool_xy[0], 16, .4, 23.0), .55, p.dock_rim+1)
        return dock.cut(flange, well, cable, scallop, finger_scoop,
                        *(disc(xy, p.magnet_pocket_d, -p.magnet_pocket_z, .1)
                          for xy in p.magnets)).clean()

    def plunger(self):
        p = self.p
        return disc(self.switch, p.plunger_d, .95, p.pair_rest-.45).fuse(
            disc(self.switch, 4.90, p.pair_rest-1.50, p.pair_rest)).clean()

    def pair_cap(self):
        p = self.p
        return disc(self.switch, p.pair_cap_d, self.pair_rest_pad-1.5, self.pair_rest_pad).cut(
            disc(self.switch, p.plunger_d+.15, .83, self.pair_rest_pad+.1)).clean()

    def lens(self):
        p = self.p
        w, d, h = p.oled_lens
        return rounded(centered(self.oled_active, w, d), .95, p.lens_seat, p.lens_seat+h)

    def solids(self):
        return {"top-shell": self.top(), "bottom-shell": self.bottom(), "dock-cradle": self.dock(),
                "pogo-carrier": self.carrier(), "pair-plunger": self.plunger(), "pair-cap": self.pair_cap()}


def print_orientation(name, shape):
    if name == "pair-plunger":
        shape = shape.rotate((0, 0, 0), (1, 0, 0), 180)
    b = shape.BoundingBox()
    return shape.translate((-(b.xmin+b.xmax)/2, -(b.ymin+b.ymax)/2, -b.zmin))


def tidy_step(path):
    # OCCT emits trailing spaces in Part 21 records; newlines still separate
    # tokens and are preserved. Keep the committed ASCII models diff-clean.
    path.write_bytes(b"\n".join(line.rstrip() for line in path.read_bytes().splitlines()) + b"\n")


def tidy_stl(path):
    # The double-precision mesher can place two vertices that collapse to the
    # same float32 near the crown pole. Discard only these zero-area facets;
    # the mesh regression verifies that the remaining triangles are watertight.
    data = path.read_bytes()
    facet = Struct("<12fH")
    kept = bytearray()
    for i, row in enumerate(facet.iter_unpack(data[84:])):
        a, b, c = row[3:6], row[6:9], row[9:12]
        if a != b and b != c and a != c:
            start = 84+i*facet.size
            kept.extend(data[start:start+facet.size])
    if len(kept) != len(data)-84:
        path.write_bytes(data[:80] + pack("<I", len(kept)//facet.size) + kept)


def export(design, output):
    output.mkdir(parents=True, exist_ok=True)
    parts = design.solids()
    for name, shape in parts.items():
        if not shape.isValid() or len(shape.Solids()) != 1:
            raise ValueError(f"{name} must be one valid printable solid")
        step = output / f"{name}.step"
        cq.exporters.export(shape, str(step))
        tidy_step(step)
        stl = output / f"{name}.stl"
        print_orientation(name, shape).exportStl(str(stl), tolerance=.025, angularTolerance=.12, relative=False)
        tidy_stl(stl)
    assembly = cq.Assembly(name="Pebble-A0")
    colors = ((.17, .35, .47), (.22, .46, .60), (.29, .31, .34),
              (.92, .92, .92), (.91, .43, .08), (.91, .43, .08))
    for (name, shape), color in zip(parts.items(), colors):
        assembly.add(shape, name=name, color=cq.Color(*color))
    assembly.add(design.pcb(), name="A0-PCB-datum", color=cq.Color(.12, .48, .16))
    assembly.add(design.battery(), name="battery-envelope-not-a-part", color=cq.Color(.75, .59, .13))
    assembly.add(design.lens(), name="OLED-lens-envelope", color=cq.Color(.10, .10, .10))
    assembly_step = output / "pebble-a0-assembly.step"
    assembly.export(str(assembly_step))
    tidy_step(assembly_step)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "models")
    args = parser.parse_args()
    export(Enclosure(), args.out)


if __name__ == "__main__":
    main()
