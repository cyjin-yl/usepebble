# Pebble A0 service fit tray

[`pebble.scad`](pebble.scad) implements an open service tray with locating posts, an open USB notch, switch/contact access and a floor opening under the module antenna region. Its dimensions come from [`dimensions.json`](dimensions.json) through [`generate.py`](generate.py), which checks the PCB datums, outline, thickness and hole geometry. Native OpenSCAD rendering has been checked. No populated-board fit sample has been measured; this is a prototype tray, without a battery compartment, lid, magnets, OLED window or mating dock.

The generated envelope is **60.8 × 51.8 × 9.07 mm**, with the PCB underside at `z=6.95 mm`. The XY allowance is 0.60 mm per side: 0.15 mm PCB-outline tolerance + 0.20 mm print tolerance + 0.25 mm assembly clearance. Walls and floor are 1.8 mm. The vertical stack reserves 4.0 mm for bottom components, 0.5 mm component-height tolerance, 0.5 mm clearance and 0.15 mm print tolerance. Hole-diameter and position tolerances are explicit assumptions in the contract; verify them against fabrication and print results.

From the repository root:

```sh
python hardware/enclosure/generate.py
openscad -o /tmp/pebble-fit-tray.stl hardware/enclosure/pebble.scad
```

Use the [routed PCB](../pcb/Pebble.kicad_pcb) and the actual populated assembly as sources of truth. Successful solid rendering establishes geometry, not component fit, plug clearance, thermal behavior or RF qualification.

## Shell and dock concept

The nominal handheld form factor is **56 × 47 × 22 mm**, a rounded pebble with flat mating features at the USB-C opening and underside docking plane. The A0 PCB already occupies 56 × 47 mm, so a shell with side walls cannot achieve that exact exterior footprint around A0. Treat 56 × 47 mm as the XY design target: grow the A0 fit prototype by the wall thickness and assembly clearance on both sides, or shrink the PCB in a later revision. Treat 22 mm as a target, not a qualified enclosure height; check both component faces, battery, wiring, display and clearance stack before releasing CAD.

Use a removable lower shell oriented off the locating holes, with the upper half defining the display window and outer contour. The dock is a keyed cradle with a replaceable spring-pin carrier, a USB cable exit and a shallow locating recess. Design the recess off the *measured shell*, not the bare PCB outline. Keep the magnetic/retention parts away from the antenna keepouts; define electrical power and I²C support separately from the mechanical concept.

## PCB datums and enclosure interfaces

PCB drawing coordinates below are in millimetres, viewed from the top with the origin at the upper-left board datum. Do not mirror those coordinates when transferring them to a CAD assembly; use the correct bottom-side view when checking contact and switch alignment. Gerber/drill output uses a different origin; see [PCB layout notes](../pcb/PCB-LAYOUT.md).

| Interface | A0 PCB reference | Enclosure requirement |
| --- | --- | --- |
| Board outline | 56 × 47 mm, 5 mm corner radii; nominal 1.20 mm board thickness | Use the KiCad outline as the datum. Measure the actual thickness, component heights on both faces and assembly tolerances before defining shell dimensions. |
| Locating holes | H1 `(3.5, 22.25)`, H2 `(52.8, 44.0)`; 2.7 mm non-plated | Locate support and retention at these points. Check fastener heads, boss diameters and underside clearances against assembly geometry; the holes are not ground terminals. |
| USB-C | J1 near the `y=47` edge; footprint origin `(28.0, 44.4)` | Size the opening using the connector drawing and real plug overmolds, including insertion depth and strain relief. Keep the port accessible for service and intact across plug cycles. |
| Pair / recovery switch | Bottom-side SW1 `(17.0, 42.5)` | Provide a protected, reachable actuator. It must release freely and allow a deliberate continuous five-second hold through reset/power-on. Verify actual travel and force against the assembled switch. |
| OLED provision | Bottom-side J3 `(31.8, 29.2)`; provision for a 0.42-inch, 72 × 40 module | This is the footprint datum, not the active display center. Confirm the chosen module drawing and viewing side before locating the tinted window. Keep pressure off the panel and check contrast, light leakage and readability. |
| Dock | Bottom-side J4 `(43.0, 44.3)` center; five copper lands at 2.54 mm pitch | Key the mating part against reversal, offset and shorts; inspect the underside for pin order. Provide controlled pogo travel and force, ground first/last and insulation from metal/magnets. Keep it electrically inert unless the accessory meets the [dock contract](../pcb/README.md#display-and-magnetic-expansion). |

## Clearances and service

- Reserve the ESP32-S3 module's [antenna clearance](../pcb/PCB-LAYOUT.md) in three dimensions. Keep the cell, magnets, fasteners, cables and metal outside it; a PCB copper keepout is not enough. Leave room for the four radio U.FL mate/unmate tools and pigtail bend radii, secure the external radiators, and characterize coexistence in the complete shell and dock rather than assuming four links can coexist.
- Select a protected single-cell pack and compatible 10 kΩ NTC/harness before sizing a battery compartment. Allow supplier-specified clearance and tolerance; no pinch points, compression, screw penetrations or sharp edges against the cell. Isolate terminals, secure the harness away from the USB opening and switch, and make removal/service possible without levering against the cell. Verify charging temperature with the shell closed before relying on any thermal clearance.
- Plan a removable service cover or a documented safe disassembly path that exposes ESP GPIO0/EN and the four CH ISP footprints. Do not assume these contacts are reachable in a closed enclosure. Prove factory and ROM access using the [recovery guide](../../docs/firmware-flashing-anti-brick.md); A0 cannot invoke CH ROM ISP through the ESP.

Release a shell only after a tolerance stack for the selected parts, a printed fit sample for both board faces, USB plug and button cycle checks, safe battery installation/removal, pogo alignment and continuity checks, and thermal, RF and service checks on a populated board. The open tray has explicit prototype wall and envelope dimensions; final shell material, retention, accessory envelopes, window tint and dock magnet force remain to be designed and measured. Do not infer an ingress rating, production approval, or certified battery/radio behavior from this brief.
