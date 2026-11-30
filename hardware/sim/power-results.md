# Pebble A0 transient power-path simulation (task 1.1)

[Power-rail plot](power-rail-transient.png) · [ngspice subcircuits](power.cir) · [runner and stimulus](power.py)

This is a **behavioral envelope simulation**, not a vendor macromodel, firmware execution, physical measurement, or qualification. U3 source budget, battery bridging and downstream demand are coupled: the regulator does not have an independent ideal supply. Use 3.0 V for the ESP32-S3-MINI-1 supply floor and 2.3 V for the CH582F floor ([WCH v1.9](https://file.wch.cn/download/file?id=353) table 20-2, non-CH583M). Neither is an actual brownout trip point nor a guarantee of boot, enumeration, or BLE timing. On low rails the shaded TX events show requested loads, not radio operation.

## Measured in ngspice

- `First ≥3 V` is the first 3V3 crossing after the 1.00 ms cold attach, measured before the post-boot mode request. `12–13` is the minimum before that request. `15–28` is the 3V3 minimum while radio enables are applied and loads settle, before RF stress. All columns except those marked mA or ms are in volts.
- `IN` (`CHARGER_IN`), `VSYS`, `VBAT`, `3V3` and `CH min` are minima over the 28.05–34.00 ms full-load window; CH min is the lowest sample across the four switch outputs. `BQ in` and `pack` are maximum delivered currents over that window (positive pack current means discharge). A zero rounded peak does not mean zero leakage; connector inrush is not included in `BQ in`. `43–45` is the minimum 3V3 late in the run, not a guarantee of steady state. A dash indicates absent pack or no crossing before mode command.

| Case | First ≥3 V (ms) | 3V3 12–13 | 3V3 15–28 | IN | VSYS | VBAT | 3V3 | CH min | BQ in (mA) | pack (mA) | 3V3 43–45 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `usb100-bare` | 6.14 | 3.293 | 3.096 | 4.627 | 1.880 | — | 1.192 | 1.192 | 95.0 | — | 1.669 |
| `usb100-pack` | 5.58 | 3.293 | 3.291 | 4.627 | 3.582 | 3.642 | 3.274 | 3.273 | 95.0 | 387.9 | 3.292 |
| `usb500-bare` | 6.14 | 3.293 | 3.291 | 4.511 | 1.861 | — | 1.577 | 1.577 | 271.7 | — | 3.292 |
| `usb500-pack` | 5.58 | 3.293 | 3.291 | 4.511 | 3.623 | 3.672 | 3.274 | 3.273 | 271.7 | 186.7 | 3.292 |
| `ilim-bare` | 6.14 | 3.293 | 3.291 | 4.436 | 4.280 | — | 3.274 | 3.273 | 402.2 | — | 3.292 |
| `ilim-pack` | 5.58 | 3.293 | 3.291 | 4.436 | 4.280 | 3.700 | 3.274 | 3.273 | 402.5 | 0.1 | 3.292 |
| `standby-bare` | 6.14 | 3.293 | 0.019 | 4.893 | 1.831 | — | 0.002 | 0.000 | 0.0 | — | 0.000 |
| `standby-pack` | 5.58 | 3.293 | 3.291 | 4.893 | 3.604 | 3.628 | 3.274 | 3.273 | 0.0 | 478.9 | 3.292 |
| `battery-only-seq` | 5.58 | 3.293 | 3.291 | 0.000 | 3.604 | 3.628 | 3.274 | 3.273 | 0.0 | 478.9 | 3.292 |
| `battery-only-warm` | 5.58 | 3.293 | 3.289 | 0.000 | 3.604 | 3.628 | 3.274 | 3.273 | 0.0 | 478.9 | 3.292 |
| `battery-only-cold` | 5.58 | 3.292 | 3.292 | 0.000 | 3.604 | 3.628 | 3.274 | 3.273 | 0.0 | 478.9 | 3.292 |
| `battery-low` | 5.60 | 3.293 | 3.291 | 0.000 | 2.666 | 2.700 | 3.274 | 3.273 | 0.0 | 667.5 | 3.292 |
| `battery-full` | 5.57 | 3.293 | 3.291 | 0.000 | 4.116 | 4.137 | 3.274 | 3.273 | 0.0 | 419.4 | 3.292 |
| `usb500-full-pack` | 5.57 | 3.293 | 3.291 | 4.511 | 4.133 | 4.180 | 3.274 | 3.273 | 271.7 | 134.0 | 3.292 |
| `usb100-bare-cold` | 11.38 | 2.791 | 1.274 | 4.627 | 1.855 | — | 1.180 | 1.180 | 95.0 | — | 1.618 |
| `weak-usb500-bare` | — | 0.000 | 0.236 | 4.500 | 1.851 | — | 0.239 | 0.491 | 5.4 | — | 0.541 |
| `weak-usb500-pack` | 5.58 | 3.293 | 3.291 | 4.500 | 3.564 | 3.628 | 3.274 | 3.273 | 5.4 | 480.0 | 3.292 |
| `usb500-vdpm-high` | 6.19 | 3.293 | 1.242 | 4.633 | 1.864 | — | 1.126 | 1.126 | 87.4 | — | 1.275 |
| `dock500-bare` | 6.14 | 3.293 | 3.291 | 4.576 | 4.280 | — | 3.274 | 3.273 | 402.2 | — | 3.292 |
| `usb-dock-handoff` | 5.58 | 3.293 | 3.291 | 4.511 | 3.623 | 3.672 | 3.274 | 3.273 | 475.0 | 186.7 | 3.292 |

**USB without a battery:** USB100 and USB500 dip below the 3.0 V floor during the requested RF overlap (1.19 V and 1.58 V in this model). USB500 reaches only 272 mA at U3 because of VIN-DPM and the series input drops. ILIM and the modeled 5.10 V dock hold the rail, but neither result authorizes more current on USB. A 3.70 V pack bridges the limit in the USB100/500 cases and carries the board alone in standby. The low-pack model holds 3V3 but reaches 2.70 V at VBAT and 667 mA; verify protection and low-voltage shutdown on the actual pack.

**Enable timing:** Batteryless USB100's minimum during the 9.55–11.50 ms boot request is 3.29 V with branches left off, vs 1.46 V if all four are commanded at cold attach. The 3.70 V battery-only 3V3 crossing is **5.58 ms** with the branches off at cold attach versus **5.58 ms** with all four EN forced on from attach. The 15–26.9 ms warm-enable sag from the 14.99 ms baseline is **2 mV sequential** vs **4 mV simultaneous** (both include the DC shift from added branch load); the requested RF minima are 3.274 V and 3.274 V respectively. At 28.05 ms before dock attach, the USB source delivers 272 mA in the handoff case; at 30 ms with both connected, USB and dock deliver 94 and 292 mA. The OR does not guarantee preference. Standby-bare's BQ input rounds to 0.0 mA; the model still includes 42 µA typical U3 standby where VIN is valid, plus diode leakage outside the BQ measurement.

### Main 3V3 droop, overshoot and recovery after the RF load step

Baseline = 3V3 at 27.99 ms. Droop = baseline minus minimum during 28.00–34.00 ms. Overshoot = positive excursion above baseline during 34.00–45.00 ms (zero if none). Recovery = time after the commanded load release ends at 34.05 ms until 3V3 re-enters the ±5 mV baseline band and stays there through 45 ms. `Not recovered` means no sustained return by 45 ms. Cases with baseline already below the ESP 3.0 V operating floor are marked unavailable rather than measuring a normal load step from a brownout.

| Case | Baseline (V) | Droop (mV) | Overshoot (mV) | Recovery (ms) |
| --- | ---: | ---: | ---: | ---: |
| `usb100-bare` | 3.113 | 1920.18 | 179.23 | Not recovered |
| `usb100-pack` | 3.292 | 17.68 | 3.92 | 0.000 |
| `usb500-bare` | 3.292 | 1714.58 | 0.00 | 2.366 |
| `usb500-pack` | 3.292 | 17.68 | 3.92 | 0.000 |
| `ilim-bare` | 3.292 | 17.68 | 3.92 | 0.000 |
| `ilim-pack` | 3.292 | 17.68 | 3.92 | 0.000 |
| `standby-bare` | — | — | — | — |
| `standby-pack` | 3.292 | 17.68 | 3.92 | 0.000 |
| `battery-only-seq` | 3.292 | 17.68 | 3.92 | 0.000 |
| `battery-only-warm` | 3.292 | 17.68 | 3.92 | 0.000 |
| `battery-only-cold` | 3.292 | 17.68 | 3.92 | 0.000 |
| `battery-low` | 3.292 | 17.68 | 3.92 | 0.000 |
| `battery-full` | 3.292 | 17.68 | 3.92 | 0.000 |
| `usb500-full-pack` | 3.292 | 17.68 | 3.92 | 0.000 |
| `usb100-bare-cold` | 3.222 | 2042.12 | 69.46 | Not recovered |
| `weak-usb500-bare` | — | — | — | — |
| `weak-usb500-pack` | 3.292 | 17.68 | 3.92 | 0.000 |
| `usb500-vdpm-high` | — | — | — | — |
| `dock500-bare` | 3.292 | 17.68 | 3.92 | 0.000 |
| `usb-dock-handoff` | 3.292 | 17.68 | 3.92 | 0.000 |

**Timestep check (ngspice-45):** Halving the maximum step from 2 to 1 µs preserved the 3.0 V and 2.3 V floor classifications in all 20 cases. Maximum 3V3-min difference in the RF window was 0.13 mV in the 14 cases above the ESP floor and 10.50 mV in the failing cases. The USB100 cold boot minimum changed from 1.458 to 1.456 V; staged boot stayed at 3.292 V. This agreement is useful for the voltage-floor conclusions, not a tolerance for real hardware: simulated overshoot, recovery and UVLO cycling depend on the assumed averaged loop, loads, and parasitics, especially after rail loss.

## Board and assumptions

- **Board source.** The [KiCad XML](../pcb/exports/AirKVM-Pebble.xml), [PCB](../pcb/AirKVM-Pebble.kicad_pcb) and [electrical review](../pcb/ELECTRICAL.md) establish J1 → F1/D1 and J4 → F2/D2 → `CHARGER_IN` (C5, U3 IN); U3 OUT → `VSYS` (C7/C10/C11, U4 VIN/EN/PS/SYNC); U4 with L1 1.5 µH and R20/R21 312 kΩ/100 kΩ → `3V3`; four TPS22918 branches feed CH582F and their UART buffers. J2 BAT has C6; standby still permits a battery system path. Board 3V3 has 90.1 µF nominal (C3/C4/C12–C15 plus four Cx09); modeled 57.7 µF effective. `VSYS` 30 → 19 µF, C5 1 → 0.75 µF, C6 10 → 7 µF; each CH rail directly sees Cx01/Cx11/Cx12 (1.2 → 0.85 µF). Derating, aggregate ESR (8/15 mΩ) and path allowance (15 mΩ per switch) are assumptions, not extracted layout/parasitics or measured capacitance curves.
- **Inputs.** Nominal USB source 5.00 V + 0.18 Ω cable/source; weak USB 4.75 V + 0.65 Ω; nominal dock 5.10 V + 0.08 Ω contacts/source. Each includes a fixed 0.17 Ω PTC and [SS14FL Schottky](https://www.onsemi.com/pdf/datasheet/ss14fl-d.pdf) approximated by an illustrative diode equation (roughly 0.34 V at 0.10 A and 0.44 V at 0.50 A at room temperature, not a guaranteed Vf); no cable inductance, fuse tripping or detailed host-source current limiting. Inputs rise/fall over 100 µs; absent branches are 1 GΩ, and the handoff models a voltage fade on J1, not pin contact bounce or a live USB reconnect. Do not infer compliant inrush, suspend, hot plug, dock backfeed, or per-source authorization.
- **U3 and modes.** [BQ24074](https://www.ti.com/lit/ds/symlink/bq24074.pdf) §7 and §8.5 give EN1/EN2 `00`/`10`/`01`/`11` = USB100 (95 mA typ; 90–100 mA), USB500 (475 mA typ; 450–500 mA), ILIM (R13 = 2.7 kΩ, 596 mA typ), standby. USB modes alone get VIN-DPM (typ 4.50 V; tolerance 4.35–4.63 V; one 4.63 V case); a finite slope approximates the static reduction. U3 OUT target 4.40 V with 0.30 Ω IN→OUT dropout surrogate; charging uses OUT headroom above 4.30 V, R14 = 4.42 kΩ (201 mA typ fast-charge ceiling) and simplified CV taper. A 50 mΩ BAT-FET path with a 40 mV supplement-entry offset while external input is available models battery support; hysteresis, short-circuit recovery, source-valid timers, precharge, pack protection, thermal foldback and the NTC are not modeled. The 3.70 V pack proxy is a 0.15 Ω Thévenin source; the full endpoint uses 4.20 V/0.15 Ω; the low endpoint uses 3.00 V/0.45 Ω and lower 82% U4 efficiency concurrently. A protected physical pack may cut out under the imposed load before the simulated minimum.
- **U4.** [TPS63070](https://www.ti.com/lit/ds/symlink/tps63070.pdf) §6.5 and §8.4: VIN rising/falling UVLO ~2.70/1.85 V, nominal 3.296 V output, larger operating currents than this load under suitable conditions. The proxy uses an assumed 6 ms reference ramp, 20 µs controller lag, 40 mΩ effective DC regulation slope, 88% efficiency (82% for the low pack) and a 1 A soft-start/2 A running input-equivalent ceiling. It does not model the switching inductor, PFM/PWM transitions, loop stability, actual soft-start/limit timing, ripple, switching noise, CLK/EMI, or reset/restart behavior. UVLO cycles/durations and shallow droop values are particularly model-dependent.
- **Loads and schedule.** [ESP32-S3-MINI-1](https://documentation.espressif.com/esp32-s3-mini-1_mini-1u_datasheet_en.pdf) v1.7 tables 6-1, 6-4 and 6-6 inform the 3.0 V floor and 355 mA stress peak. Model assumes ESP 55 mA quiet, 85 mA boot request at 9.55–11.50 ms, and 355 mA TX; add 8 mA OLED/control. Each CH+buffer asks for 25 mA startup, 9 mA quiet and 20 mA RF; these are illustrative combined branch envelopes, not vendor worst-case curves or measurements. Maximum simultaneous demand is 443 mA on 3V3; RF loads rise in 50 µs and overlap for ~6 ms. Load current folds down outside normal voltage, rather than simulating firmware, reset or oscillators. [TPS22918](https://www.ti.com/lit/ds/symlink/tps22918.pdf) §8.3.3 table 2 gives 1.68 ms typical 10–90% at 3.3 V with 1 nF CT, modeled as a 2.10 ms linear reference gated by ≈1.0 V at VIN, with 52 mΩ typical switch R and 25 Ω QOD. The cold test holds the startup-load request until 8.8 ms so it overlaps rail rise. This simplified ramp does not represent off-state reverse leakage or guarantee behavior when EN is high into an unpowered switch. Cold simultaneous commands all four EN at 1 ms regardless of GPIO power, deliberately contrary to reset pull-downs; real startup should leave them low, then stage enables at 15/18/21/24 ms only if the host is ready. Warm simultaneous commands all at 15 ms as a separate stress case.
- **Mode eligibility.** Sources and pack proxy all cold-attach at 1 ms except dock handoff at 29 ms. All cases begin in hardware-default USB100. At 13 ms the fixture forces USB500 or ILIM, or sets EN1 then EN2 at 13.2 ms for standby (the intended transition via USB500). Post-boot mode and radio commands are scripted even when a trace drops below 3.0 V: conclusions about those modes are conditional on firmware actually being alive / externally forcing the pins. ILIM is a diagnostic only: the normal firmware must not select it; its nominal setting is above F1/F2’s 0.5 A hold rating. Dock-only starts in USB100 and 500 operation assumes a positively identified current-capable dock. No charger-input measurement represents upstream USB permission.

**Bench checks:** Probe `CHARGER_IN`, `VSYS`, common 3V3, each switched rail and USB/pack current together. Start with current-limited 5 V and radios off, qualify pack/NTC and verify USB100 without a pack, then use authorized USB500. Measure real module/CH load and caps, USB path drop and suspend, protected near-empty pack under repeated bursts, staged/warm simultaneous enable, and dock/USB source handoff. Use measured voltage/time margin, not the simulated crossings, to choose firmware sequencing and power-good policy.

## Reproduction

```sh
nix-shell -p ngspice 'python3.withPackages (p: [ p.matplotlib ])' --run 'python3 hardware/sim/power.py'
```

Run from repo root. Requires Python 3.10+, NumPy, Matplotlib and ngspice on PATH (no display or vendor files). This run: **{version}**, {len(CASES)} cases to {END:g} ms, Gear integration, requested maximum step {step:g} µs. For raw branch/rail waveforms, solver logs and the generated case decks, append `--raw-dir /tmp/pebble-power-raw` (must not exist). For a tighter timestep without overwriting repo artifacts, append `--step-us 1 --out /tmp/pebble-power-fine`.
