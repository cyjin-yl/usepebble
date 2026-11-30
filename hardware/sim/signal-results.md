# Pebble A0 signal-interface simulation

These are ngspice transient sensitivity studies against the checked A0 board, not bench measurements, a field-solver impedance report, USB compliance, or an ADC characterization. Candidate reroutes and component changes are simulations only; this work does not change the PCB or BOM.

## Reproduce

Run from the repository root with ngspice, Python 3, NumPy and Matplotlib installed:

```sh
python3 hardware/sim/si_run.py
```

On NixOS:

```sh
nix shell --impure --expr 'let p = (builtins.getFlake "nixpkgs").legacyPackages.${builtins.currentSystem}; in [ p.ngspice (p.python3.withPackages (x: [ x.numpy x.matplotlib ])) ]' -c python3 hardware/sim/si_run.py
```

The runner checks KiCad XML/PCB pin agreement, extracts pad-to-pad trace lengths, writes four runnable decks (`si_usb.cir`, `si_uart.cir`, `si_adc.cir`, `si_adc_sample.cir`), runs `ngspice -b` in temporary storage, checks solver diagnostics and each waveform's stop time, and regenerates the PNGs and [`si_metrics.json`](si_metrics.json). Individual decks can be run via `ngspice -b /absolute/path/to/si_usb.cir` from a scratch directory; their `wrdata` files are not tracked. The metrics include the SHA-256 fingerprints of both design inputs. Geometry comes from `.kicad_pcb` copper centerlines and pad/via endpoints, not placement airwires. PCB pads' on-net vertices are selected by proximity within their pad extents. Nominal stack is 1.20 mm with 35 µm copper, 0.17 mm outer dielectrics, 0.70 mm core, and εr 4.2; `In1.Cu` (L2) is a ground pour with routed copper, not a continuous plane.

## USB full-speed: as routed is not an established 90 Ω pair

| Copper span | D+ | D− |
|---|---:|---:|
| U1 → R4 / R3, F.Cu | 1.706 mm | 1.540 mm |
| R4 / R3 → J1 A6 / A7, all layers | 19.517 mm | 21.134 mm |
| R4 / R3 → J1 B6 / B7, all layers | 18.267 mm | 18.750 mm |
| In1.Cu inside each connector path, two vias per leg | 17.116 mm | 15.926 mm |
| R4 / R3 → U2 pad 1 / 2 | 20.169 mm | 18.137 mm |

The dominant inner straight sections overlap for 14.22 mm at **2.351 mm center spacing** (2.171 mm edge gap) with 0.18 mm traces; they are not a close-coupled microstrip pair over uninterrupted L2. The two connector orientations and the TVS taps are separate branches in the PCB and in the model. U1 pads 24/23 are native D+/D−, and R4/R3 are populated 22 Ω parts. The [TPD2E2U06 datasheet](https://www.ti.com/lit/ds/symlink/tpd2e2u06.pdf) gives 1.5 pF typical/1.9 pF max per line and 0.02 pF typical across channels at the specified test point; the deck uses typical linear capacitances, not the ESD clamp behavior.

USB is device-transmit J→K→J at one 83.33 ns bit separation (5 ns ramp, about 4 ns source 10–90%). The model uses an assumed 18 Ω/leg source, 3 pF module pads, a D+ 1.5 kΩ pull-up, and a 1 m cable with 5 ns delay into 15 kΩ and 10 pF per leg at the host. Approximate transmission lines are cascaded LC sections (`L=Z₀·TD`, `C=TD/Z₀` per cell); inner board trunks use three, cable uses twenty, and mm-scale taps one each. Nominal propagation is 5.9 ps/mm on the outer layer and 6.5 ps/mm on the inner layer; board vias have assumed 0.2 nH / 0.2 pF proxies. The as-routed trunk impedance is **swept** (55, 75, 95 Ω per leg) rather than claimed as extracted. Its large spacing is why the model treats the legs as weakly coupled. The candidate uses 45 Ω effective odd-mode per leg to represent 90 Ω differential, length-matched F.Cu trunks over an uninterrupted reference and no trunk layer transitions; both 22 Ω and 27 Ω are compared. The latter hypothetically matches the assumed 18 Ω driver plus 45 Ω odd-mode target; the actual driver impedance is not known. Modes, connectors, unknown package, stub impedance, common-mode conversion, and cable losses are not field-extracted; this is a single edge-pair study, not an eye diagram or receiver certification.

![USB host edge and J1 reflection comparison](si_usb.png)

| Model case | Host differential excess, max of both transitions | Host 90–10% fall | J→K settling, from launch start |
|---|---:|---:|---:|
| As routed, connector A, 75 Ω/leg + 22 Ω | 377 mV | 3.82 ns | 20.07 ns |
| As routed, connector B, 75 Ω/leg + 22 Ω | 379 mV | 3.82 ns | 19.93 ns |
| As-routed geometry A, hypothetical 27 Ω | 7 mV | 4.07 ns | 10.87 ns |
| Hypothetical 90 Ω reroute + 22 Ω | 378 mV | 3.83 ns | 18.84 ns |
| Hypothetical 90 Ω reroute + 27 Ω | 6 mV | 4.07 ns | 10.84 ns |

Excess is excursion beyond the settled differential endpoint, not the per-leg absolute peak. Settling is the last exit from ±2% of the full differential swing around the settled K level. As-routed A swept 55–95 Ω/leg yields 377–379 mV differential excess here. The 90 Ω reroute alone scarcely changes the host peak in this setup; the board trunk is ~0.1 ns and the cable is 5 ns, and the assumed 40 Ω source is below the 45 Ω cable even on the reroute. Under the same driver assumption 27 Ω raises total source resistance to 45 Ω and reduces reflection from the source, even without changing the board geometry. Doubling only the cable ladder from 20 to 40 cells yielded 373–387 mV for the as-routed 22 Ω sweep, 11 mV for stock geometry with 27 Ω, and 6 mV for the reroute with 27 Ω. The direction of the result is stable; small residuals and detailed ringing depend on discretization. Reroute for return continuity and controlled impedance, but do not select a different series resistor or claim electrical compliance from this model. Validate against actual ESP32-S3 pad behavior, fab stack-up, host/cables and connector orientations on a prototype.

## UART: buffered TX, local reference sensitivity, powered-off leakage bound

| Channel | U1 → buffer A | Buffer Y → CH582F PA8 | Pull-up path from U1 |
|---|---:|---:|---:|
| CH1 | 14.510 mm (9.320 on L3) | 7.413 mm (4.670 on L3) | 14.636 mm |
| CH2 | 27.780 mm (27.138 on L3) | 6.052 mm (4.269 on L2) | 32.909 mm |
| CH3 | 24.124 mm (all L2) | 7.687 mm (all top) | 29.253 mm |
| CH4 | 43.623 mm (all L3) | 6.439 mm (all top) | 38.494 mm |

U1 pads 12–15 feed U102/U202/U302/U402 A with 47 kΩ to the main 3.3 V, not R series and not a pull-up at CH582F RX. `/OE` is grounded; Y is powered by the corresponding switched rail and drives CH582F pad 6; PA9 is not an ESP receive path. The [TI SN74LVC1G125 datasheet](https://www.ti.com/lit/ds/symlink/sn74lvc1g125.pdf) gives 4 pF input capacitance and a maximum 3.7 ns propagation delay at 3.3 V ±0.3 V, 15 pF test load. The model fits only generic RC/logic behavior, not the TI/ESP/WCH die: 1.25 ns ideal ESP source ramp, 30 Ω ESP output, buffer logic with smooth transition and RC delay, 20 Ω buffer output and assumed 5 pF PA8 load. Mid-bit checks use 0.9 V maximum low and 2.0 V minimum high for GPIO from the [WCH CH582/CH583 datasheet](https://file.wch.cn/download/file?id=353). Tests send `0x55` (8N1) at 115200 on all branches and 1 Mbit/s on the CH3 comparison branch; 1 Mbit/s is a stress case, not an alternate firmware default.

CH3's A-side line is physically in L2, not suspended over a verified continuous split/reference geometry. L2 also carries the nearby `/Channel 3/C3_RST`: 3.87 mm parallel at 0.362 mm center spacing (0.182 mm edge gap). This motivates, but does not electrically calibrate, an injected 3.3 V edge on an **artificial aggressor**. No claim is made that `C3_RST` toggles during UART. A parked, high-Z ESP pad stays pulled up through 47 kΩ; the model compares `0.8 pF / 2 nH` mutual coupling/shared return inductance (degraded reference) with `0.1 pF / 0.15 nH` (continuous-reference proxy), holding the edge and geometry scale fixed. These are explicitly assumed sensitivity parameters, not extracted crosstalk values or a guarantee that making L2 solid gives that reduction. The buffer-output waveform uses the same reference in each victim circuit, so the graph measures local receiver voltage, not the scope voltage against remote ground.

For `VCC=0` only, TI specifies Ioff ≤ ±10 µA at a 5.5 V test vector on A or Y; the deck treats 0, 1, and 10 µA as conditional input-leakage cases and conservatively directs all into a clamped-off switched rail. No input sink of exactly 10 µA is implied. Output is disconnected in that corner, and a 1 GΩ numerical reference on RX is not a PCB component. Ioff's 0 V guarantee does not model a partially powered or ramping rail, PA8 injection through a connected fixture, or external program-fixture signals. Do not use this as backfeed qualification during switching.

![UART edge, reference-path comparison and sampled bit frames](si_uart.png)

| UART measurement | As routed / degraded proxy | Continuous-reference proxy |
|---|---:|---:|
| CH3 PA8 90–10% fall at 1 Mbit/s | 2.80 ns | 2.80 ns |
| CH3 PA8 valid bit centers at 1 Mbit/s | 10/10 | 10/10 |
| CH3 parked buffer input peak droop | 337 mV | 41 mV |
| Modeled shared-ground peak absolute bounce | 115 mV | 11 mV |

Driven edges are 2.79–2.81 ns across the four routes, versus 8.68 µs/bit at 115200 and 1 µs/bit at 1 Mbit/s. Each 115200 branch had 10/10 valid bit centers with 0.90 V minimum threshold margin in the model. The separate quiet-victim test did not cause a modeled logic change; its lower input disturbance is an assumed-return improvement, not an eightfold guarantee. In the Ioff case parked A is 3.300, 3.253 and 2.830 V at 0, 1 and 10 µA respectively. Prioritize keeping L2 free of signals where it is needed as a reference; validate powered-down leakage and rail-ramp cases with a meter and scope.

## Battery ADC: divider settling and charge-bucket sensitivity

Checked XML/board wiring: J2 protected `VBAT` to R18 330 kΩ, R19 220 kΩ to ground, C8 100 nF at junction and U1:5 (GPIO1 / ADC1); U1 pad to C8 is 6.621 mm on top. Nominal divider gain 0.4, Thévenin resistance 132 kΩ, time constant 13.2 ms. Constant pack voltage gives 7.636 µA at 4.2 V, 6.727 µA at 3.7 V, and 5.455 µA at 3.0 V **through this divider alone**, not total pack standby current. The ±1% resistor endpoints give gains 0.3952–0.4048 (approximately ±20.2 mV ADC error at 4.2 V), before calibration, actual C8 effective capacitance, input leakage, PCB contamination, or ADC error. Each 100 nA of net input sink shifts this high impedance divider down by 13.2 mV, equivalent to 33 mV on the battery after scaling; reversing current reverses the sign. Bias swept 0, +0.1, and ±1 µA is hypothetical and not a specified actual input leakage.

The generic ADC sampling switch closes through 1 kΩ for 2 µs and connects a 5 or 20 pF bucket to C8, starting from 0 V each time, deliberately conservative relative to holding the previous voltage. Sampling at 1 or 100 kS/s compares isolated charge sharing with continuous load. ESP32-S3 sample capacitance, reset level and aperture under selected ADC attenuation are not assumed to match this deck. Use calibrated ADC and confirm accuracy/acquisition/cadence under load on real hardware. At cold battery insertion, allow at least the documented nominal 70 ms (or derive a guard for measured C8 and allowable error); after a pack transient, sampling sooner reads the filter state, not the instantaneous pack voltage. See [Pebble electrical review](../pcb/ELECTRICAL.md) and [ESP32-S3 hardware design guidelines](https://docs.espressif.com/projects/esp-hardware-design-guidelines/en/latest/esp32s3/).

![ADC settling, acquisition and sampling cadence comparison](si_adc.png)

| Model case | First sample to within 1% | Error at end of first 2 µs aperture | GPIO1 droop after ~50 ms |
|---|---:|---:|---:|
| 5 pF, 1 kS/s | 23 ns | 0.084 mV | 1.04 mV |
| 20 pF, 1 kS/s | 93 ns | 0.336 mV | 4.16 mV |
| 20 pF, 100 kS/s | 93 ns | 0.336 mV | 348.00 mV |

Transient nominal settling is **60.79 ms** to 1% at startup and **60.78 ms** to 1% of the downward step; GPIO1 is 1.672 V at 70 ms versus 1.680 V final. At 119 ms the modeled static pack draw from the divider is 7.637 µA (no input bias), 7.677 µA (+0.1 µA), 8.037 µA (+1 µA), or 7.237 µA (−1 µA). A low, intermittent sampling cadence is a better starting point than rapid reset-and-sample bursts; the large stress-case droop is not a prediction for ESP32-S3 hardware.
