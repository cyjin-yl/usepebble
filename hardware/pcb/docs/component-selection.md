# Feedback and oscillator component selection — 1 Dec 2026

All 116 fitted PCB positions now have exact manufacturer order codes and guarded
catalog mappings. This closes the *unselected order code* condition. Purchasing
availability, assembly DFM, the fabrication stack-up, impedance coupons and
physical circuit qualification remain separate conditions.

Reproduce the review using the checked schematic, not a hand-edited BOM:

```sh
python3 hardware/pcb/scripts/procurement.py --check --verify-xml --strict
python3 hardware/pcb/scripts/component_selection.py --out hardware/pcb/exports/component-selection.json
```

The [result](../exports/component-selection.json) deliberately leaves the measured
crystal tuning code empty. `component_order_codes_selected: true` describes the
design choices; it does not claim that parts have been bought or a board tested.

## R20: use a purchasable E96 feedback resistor

R20 is now **YAGEO RC0402FR-07316KL / C185427**, 316 kΩ, ±1%, 0402,
62.5 mW, ±100 ppm/°C. The exact package and order code are listed by
[JLCPCB](https://jlcpcb.com/partdetail/YAGEO-RC0402FR07316KL/C185427).
R21 remains **UNI-ROYAL 0402WGF1003TCE / C25741**, 100 kΩ, ±1%; the
[manufacturer data sheet](https://datasheet.lcsc.com/lcsc/1810111814_UNI-ROYAL-Uniroyal-Elec-0402WGF1003TCE_C25741.pdf)
gives ±100 ppm/°C for 0402 values above 10 Ω.

This is an explicit design change from 312 kΩ, with the schematic, netlist,
procurement export and behavioral model updated together. The TPS63070's
[data sheet, sections 7.5 and 9.2.2.3](https://www.ti.com/lit/ds/symlink/tps63070.pdf)
uses `Vout = 0.8 × (1 + R20/R21)`. Nominal output changes from **3.296 V to
3.328 V**. The divider draws 8 µA, above TI's 2 µA minimum guidance; R21 is
below the 400 kΩ maximum.

The reproducible calculation includes independent ±1% resistor errors, their
±100 ppm/°C drift, the **−1%/+3% PFM** feedback accuracy, and an additional
conservative ±100 nA feedback leakage allowance. PS/SYNC is connected to VSYS,
so using only the ±1% forced-PWM figure would understate the high limit.

| Static calculation | Minimum | Nominal | Maximum |
| --- | ---: | ---: | ---: |
| 25 °C resistor values | 3.213 V | 3.328 V | 3.512 V |
| −40 to +85 °C resistor envelope | 3.181 V | 3.328 V | 3.547 V |

These limits use TI's stated `VIN ≥ 3 V` accuracy condition. They exclude load
transients, start-up overshoot, droop, aging and unmodeled PCB parasitics. The
upper static limit leaves approximately 53 mV to the common 3.6 V supply limit;
scope the actual rail at turn-on, source handoff and radio bursts before hardware
qualification. A simulation of nominal voltage is not that measurement.

The R20 catalog identity was checked on 1 Dec. No current LCSC stock, MOQ or
price was retrieved for it, so those fields remain blank. A released order code
must not manufacture a purchasing quote.

## Y100–Y400: exact crystal and correct load population

The selected crystal is **LIMING 3225-32-9-10-10/A / C2981707**. The
[JLC product page](https://jlcpcb.com/partdetail/C2981707) specifies 32 MHz,
9 pF, ±10 ppm at room temperature and SMD3225-4P. Its linked manufacturer's
TX3 drawing was inspected: fundamental mode, **50 Ω maximum ESR** at 32 MHz,
10 µW typical / 200 µW maximum drive, 3.2 × 2.5 × 0.7 mm typical body, active
pads 1/3, and metal-cap ground pads 2/4. The checked KiCad land pattern has
those active/ground pin assignments and accommodates the drawing's solder pads.

The CH582 already includes configurable load capacitors. The
[WCH CH583/CH582 data sheet](https://file.wch.cn/download/file?id=353),
`R8_XT32M_TUNE` (v1.9, page 37), gives codes 0–7 for approximately 10–24 pF
in 2 pF steps. WCH's [reference schematic](https://github.com/openwch/ch583/blob/bd508ad7ceed48377619837051412a651952857f/EVT/PUB/CH583SCH.PDF)
connects the crystal directly to X32MI/X32MO without a second pair of external
load capacitors. The [SDK clock driver](https://github.com/openwch/ch583/blob/bd508ad7ceed48377619837051412a651952857f/EVT/EXAM/SRC/StdPeriphDriver/CH58x_clk.c)
updates only bits 6:4 through the protected register write; preserve the bias
bits rather than replacing the entire register.

Consequently **C104/C105, C204/C205, C304/C305 and C404/C405 are DNP**. The
12 pF 0402 footprints remain as tuning options, excluded from the fitted BOM and
placement files. At the smallest internal setting, populating both 12 pF parts
would already produce `(10+12)/2 = 11 pF` before stray capacitance, above the
selected 9 pF load.

An initial bring-up setting is `HSECFG_Capacitance(HSECap_12p)` (code 1).
For equal effective shunt capacitors the manufacturer's model is
`CL = C1 × C2 / (C1+C2) + Cstray`: 12 pF on each side plus an assumed
3 pF stray contribution gives 9 pF. **The 3 pF is an estimate.** The drawing
illustrates a 3–5 pF allowance; board, package and probe parasitics determine the
actual value. Sweep the supported internal settings and retain the measured
setting per board revision; do not call the initial code a calibration result.
Verify cold/hot start-up, crystal drive and BLE carrier offset, using a suitable
buffered clock/radio measurement instead of loading the crystal with an ordinary
scope probe. No WCH production HAL or physical measurement is claimed here.

## Population and model consequences

The eight external load capacitors become DNP; the four crystals become selected
parts. The complete schematic still has 146 designators: **116 FIT, 17 DNP,
12 bare PCB features and one optional system display**. The one-to-four-radio
variants contain **68 / 84 / 100 / 116** fitted positions, retaining all four
default-off EN pull-downs. Re-export CPL from the same board that contains the
new DNP properties before generating variants.

`power.cir` now uses a 3.328 V `VSET` parameter in both the regulator and channel
ramp models. The CAD-to-model contract rejects the old feedback value. The
resulting power scenarios remain behavioral calculations; they cannot certify
the oscillator, rail transients or an assembled device.
