# Post-merge routing completion

The checked `Pebble.kicad_pcb` incorporates the routing correction from the
`db4cced` merge. `post-merge-completion.json` records the exact copper changes,
via changes, footprint positions, and associated component-field updates. The
board and this delta are local CAD artifacts; reproducing them needs no routing
service.

## Physical changes

- Move all 142 non-ground L2 segments onto F.Cu, L3 or B.Cu. Refill the existing
  GND zones, restoring the sampled L2 reference beneath both USB module launches.
- Replace long narrow power runs with 0.40 mm main-supply or 0.25 mm radio-supply
  copper. Local pin escapes remain where needed; the engineering audit includes
  copper connectivity through via barrels when checking their total length.
- Move solder-area drill overlaps into clear fanout positions and reroute the
  attached copper. Remove redundant barrels and redundant power stubs only after
  native connectivity checks. The board now has 225 through vias, versus 218 in
  the merge baseline; USB data still has no vias.
- Open the crowded supply corridors with the seven placement adjustments below.
  The channel-2 UART buffer uses the free area above and to the left of its old
  position. The final channel-4 correction jointly moves the VDCI barrel and a
  ground-return barrel, leaving a 0.25 mm supply trunk and a short pin escape.
- Preserve the USB data, RF-feed and crystal-track geometry. Board outline,
  mounting holes, USB connector, dock lands and switch datums are unchanged.

| Reference | Old center (mm) | New center (mm) |
| --- | --- | --- |
| U101 | 6.10, 15.95 | 6.10, 16.10 |
| C112 | 6.00, 18.60 | 6.00, 18.75 |
| U301 | 6.10, 38.95 | 6.10, 39.10 |
| C312 | 6.00, 41.60 | 6.00, 41.75 |
| U401 | 49.90, 29.05 | 49.90, 29.20 |
| U402 | 45.55, 29.00 | 45.55, 28.85 |
| U202 | 44.55, 6.00 | 42.05, 4.00 |

`layout-placement.json` carries these positions. As before, the placement
generator does not recreate the subsequent routed board. Use the checked PCB or
replay the recorded routing delta when the complete routing is needed.

The PCB also matches the sourcing corrections: R20 is 316 kΩ
(`YAGEO RC0402FR-07316KL`), the four crystals carry the released
`LIMING 3225-32-9-10-10/A` order code, and C104/C105, C204/C205, C304/C305 and
C404/C405 are DNP tuning positions.

## Verification

The final board passes KiCad 9.0.2 with all-track checking, all severities and
schematic parity: **0 violations, 0 unconnected items, 0 parity issues**. The
current engineering audit reports:

| Measured condition | Merge baseline | Corrected board |
| --- | ---: | ---: |
| Non-ground L2 segments | 142 | 0 |
| Long narrow power components | 46 | 0 |
| USB paths with sampled L2 reference gaps | 2 | 0 |
| Drill/solder-area overlap candidates | 132 | 0 |

These results do not supply a fabricator's stack-up approval or an impedance
coupon measurement. Those release-evidence requirements remain open, and the
manufacturing export remains blocked until they are provided. The fabrication
gate, report generation and review outputs remain owned by
`scripts/verify-export.sh`.

## Replay

From `hardware/pcb`, with KiCad 9's Python bindings installed:

```sh
git show db4cced7cd952a4bfbe267668d20a66427644a1a:hardware/pcb/Pebble.kicad_pcb > /tmp/pebble-base.kicad_pcb
/usr/bin/python3 scripts/apply_routing_delta.py \
  --source /tmp/pebble-base.kicad_pcb \
  --out /tmp/pebble-replayed.kicad_pcb
```

The replay validates the source hash and old routing items, applies the recorded
changes, and refills ground using the repository's project constraints. It writes
a separate PCB and leaves project files unchanged. Native DRC, schematic parity
and the engineering contract must still be run on any board used for review or
manufacturing.
