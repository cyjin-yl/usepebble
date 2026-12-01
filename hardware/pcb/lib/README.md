# Project footprint definitions

`Pebble.pretty` and `Pebble.kicad_sym` contain the project-specific definitions.
`PebbleVendor.pretty` pins the 21 standard footprint geometries already embedded
in the original routed A0 board at commit `51382ca`. The original board used newer
footprints than a stock KiCad 9.0.2 install (including a renamed switch), so a fresh
clone otherwise reported missing or mismatched libraries. Extraction normalizes
position, orientation, reference and library identifier; it preserves pads,
courtyards, mask, paste and model references. The electrical source table and
board use these same pinned identifiers. `vendor-manifest.json` records each
original library identifier and the SHA-256 of its normalized definition.

The standard footprints are derivatives of the **KiCad Library Community**
[footprint library](https://gitlab.com/kicad/libraries/kicad-footprints), licensed
under **CC-BY-SA-4.0 WITH KiCad-libraries-exception**. See
[KiCad's library license](https://www.kicad.org/libraries/license/) and the included
`KICAD-LICENSE.txt`. Their original library revision was not recorded by the A0
author; the manifest identifies the actual repository source instead of inventing
an upstream revision. Pinning a footprint makes verification reproducible; it
does not establish its correctness against a component manufacturer's drawing.

The original model paths still refer to optional KiCad 3D assets. Missing STEP
models affect appearance, not the footprint geometry or native electrical DRC.
