# 1.2 mm stackup and impedance review

This packet identifies real public fabrication choices and quantifies candidate
trace widths. It does **not** release the PCB for manufacture. Both
`fabricator_stackup_approved` and `impedance_coupon_verified` remain false. The
public template lookup did not create a fabrication order or contact a supplier.

## Reproducible inputs

`data/jlcpcb-1p2mm-stackups.json` records 17 distinct JLCPCB public four-layer,
1.2 mm nominal templates retrieved on 2026-12-01: external 1 oz copper and
internal 0.5 oz or 1 oz. It retains the public endpoint, request bodies, template
codes and response-payload hashes. Duplicate “No requirement” entries are
omitted. The sources are [JLC's stackup page](https://jlcpcb.com/impedance) and its
[calculator documentation](https://jlcpcb.com/help/article/user-guide-to-the-jlcpcb-impedance-calculator).

Regenerate the geometry inventory after every PCB change:

```sh
python hardware/pcb/scripts/impedance_review.py \
  --out hardware/pcb/exports/impedance-review.json
```

The report hashes the actual PCB and public-input snapshot, reads stackup
thicknesses from KiCad, and inventories every straight segment on the four
ESP32 USB nets and eight radio RF nets by layer, width and length. It does not
infer pair spacing from unrelated nearby traces. Differential gap and actual
solved impedance remain explicitly null. The existing layout audit checks
continuity and the L2 reference separately.

## Concrete fabrication candidates

These are public choices, not supplier commitments. JLC's listed compression
thickness is distinct from the nominal finished-board selection. A drawing must
specify the finished 1.2 mm requirement and its tolerance, with a manufacturer
confirmed accounting of copper, resin and soldermask.

| Public template | L1–L2 dielectric | Published dielectric constant | Inner copper | Listed compression thickness |
| --- | ---: | ---: | ---: | ---: |
| JLC04121H-7628 | 0.21040 mm | 4.4 | 0.0152 mm | 1.1212 mm |
| JLC04121H-3313 | 0.09940 mm | 4.1 | 0.0152 mm | 1.1642 mm |
| JLC04121H-1080B | 0.16040 mm, two 1080 plies | 3.91 | 0.0152 mm | 1.1212 mm |
| JLC041211-1080A | 0.15300 mm, two 1080 plies | 3.91 | 0.0300 mm | 1.1360 mm |

The last two are sensible candidates to review against the repository's original
0.17 mm outer dielectric / 0.7 mm core. The 1 oz inner option avoids halving the
inner copper weight. Neither matches the original generic FR-4 stackup exactly;
changing the KiCad properties alone would not validate the routes. Mixed-prepreg
options are preserved in the data, but the screening script deliberately does
not average their dielectric constants.

JLC's public stackup table lists outer copper as 0.035 mm; its impedance
calculator instead models **1.6 mil = 0.04064 mm finished outer copper**. The
calculator also models a 0.7 mil difference between trace base and top widths,
and soldermask above and between conductors. These are separate inputs, not
interchangeable definitions of “1 oz.” The supplier must confirm which geometry
will be delivered for this order.

## Quantitative screening, with its limits

The script uses the uncoated rectangular microstrip approximations in
[TI SNLA187, Figure 5-1, p.39](https://www.ti.com/lit/ug/snla187/snla187.pdf):

\[
Z_0=\frac{87}{\sqrt{\epsilon_r+1.41}}
\ln\!\left(\frac{5.98h}{0.8w+t}\right),\qquad
Z_\mathrm{diff}=2Z_0\left(1-0.48e^{-0.96s/h}\right).
\]

Here `s` is the **edge-to-edge gap**, not centerline pitch. All geometry uses mm.
The reported screening widths use 0.04064 mm rectangular copper and exclude
soldermask and etch taper. They are starting dimensions for a supplier field
solve; they are not final routing rules or JLC calculator results.

| Candidate | Approximate width for 50 Ω | Approximate width for 90 Ω differential, assumed 0.15 mm gap |
| --- | ---: | ---: |
| JLC04121H-7628 | 0.343 mm | 0.253 mm |
| JLC04121H-3313 | 0.142 mm | 0.138 mm |
| JLC04121H-1080B | 0.268 mm | 0.221 mm |
| JLC041211-1080A | 0.253 mm | 0.213 mm |

The arithmetic is tested against TI's independent published 64 Ω single-ended
and 105 Ω differential examples. [TI AN-905, Appendix A](https://www.ti.com/lit/an/snla035/snla035.pdf)
warns that empirical differential estimates can have errors up to ±10%. That
uncertainty alone cannot certify this project's ±10% USB target. Soldermask,
coplanar ground, varying gaps, bends and pad launches further limit a simple
formula. In particular, the original 0.16/0.18 mm RF segments are roughly
67/64 Ω in the **uncoated 0.17 mm / Er 4.2 / 0.035 mm copper approximation**;
this is a reason to obtain the real cross-section solve, not a measurement of
their actual impedance.

## Fabricator review and coupon specification

The review drawing should name the board revision/hash and the chosen exact
template, dielectric material, finished thickness tolerance, finished copper,
trace base/top widths and soldermask. Request two structures on L1 referenced
to the uninterrupted L2 ground plane: USB **90 Ω differential ±10%**, and RF
**50 Ω single-ended** with the supplier's proposed tolerance recorded for
engineering acceptance. Use the actual signal-to-coplanar-ground gap for each
structure. If the routes use coplanar ground, select that model in the field
solver; do not submit the non-coplanar estimates above as the final solution.

After the supplier returns dimensions, update the physical routes, KiCad
stackup/netclass rules and the report, then rerun native DRC, length/skew,
reference-plane and power-geometry audits. Confirm any narrow pad launches
separately. The CH582 matching network and printed antennas still require
RF tuning; a 50 Ω feed coupon does not characterize the antenna.

Ask the fabricator to place both coupon structures on the **same production
panel**, using the final copper, mask, width, spacing and coplanar geometry.
Coupon length and probe launches must suit its calibrated TDR fixture. Retain
the coupon drawing/CAM revision, measured TDR traces and acceptance limits,
panel/lot identifier, measured cross-section or delivered stackup, and the board
revision. A public stackup listing, a calculated width, or a standalone coupon
made with another stackup cannot satisfy `impedance_coupon_verified`.
