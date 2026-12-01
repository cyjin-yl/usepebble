# Pebble power model corner review

Executed with **ngspice-44.2**, 20 scenarios per run: four radios at 2 µs, four radios at 1 µs, and one radio at 2 µs with 50% of the assumed effective energy-storage capacitance. The CT timing assumption is unchanged. These are numerical sensitivity checks of the behavioral model, not measured device limits.

## Timestep sensitivity

| Observable | Largest difference | Case | Review tolerance |
| --- | ---: | --- | ---: |
| main | 14.087 mV | `usb100-bare-cold` | 20 mV |
| ch | 14.087 mV | `usb100-bare-cold` | 20 mV |
| ready_ms | 18.218 µs | `usb100-bare-cold` | 20 µs |
| bat | 0.434 mA | `weak-usb500-pack` | 1 mA |
| bq | 0.411 mA | `ilim-pack` | 1 mA |

All six sampled operating-floor classifications (RF main/CH minima, pre-mode, pre-RF, boot and late main minima) agree between 2 and 1 µs for every scenario. The 20 mV / 20 µs / 1 mA bounds are project numerical-review tolerances. A matched classification does not prove physical transient stability.

## One-radio, half-capacitance stress

Removing three radio domains also removes their switch, buffer, local reservoir and demand in the netlist; it is not only an enable mask. Bulk and local energy-storage caps receive the extra 0.5 multiplier. The host still requests 355 mA RF plus 8 mA overhead, giving 383 mA simultaneous nominal demand with one 20 mA radio (versus 443 mA with four).

| Scenario | Main RF minimum (V) | Populated CH RF minimum (V) | Main ≥3 V |
| --- | ---: | ---: | --- |
| `usb100-bare` | 1.0962 | 1.0962 | no |
| `usb100-pack` | 3.3066 | 3.3052 | yes |
| `usb500-bare` | 1.9085 | 1.9085 | no |
| `usb500-pack` | 3.3066 | 3.3052 | yes |
| `ilim-bare` | 3.3066 | 3.3052 | yes |
| `ilim-pack` | 3.3066 | 3.3052 | yes |
| `standby-bare` | 0.0000 | 0.0734 | no |
| `standby-pack` | 3.3066 | 3.3052 | yes |
| `battery-only-seq` | 3.3066 | 3.3052 | yes |
| `battery-only-warm` | 3.3066 | 3.3052 | yes |
| `battery-only-cold` | 3.3066 | 3.3052 | yes |
| `battery-low` | 3.3066 | 3.3052 | yes |
| `battery-full` | 3.3066 | 3.3052 | yes |
| `usb500-full-pack` | 3.3066 | 3.3052 | yes |
| `usb100-bare-cold` | 1.0962 | 1.0962 | no |
| `weak-usb500-bare` | 0.2081 | 0.5506 | no |
| `weak-usb500-pack` | 3.3066 | 3.3052 | yes |
| `usb500-vdpm-high` | 1.0369 | 1.0405 | no |
| `dock500-bare` | 3.3066 | 3.3052 | yes |
| `usb-dock-handoff` | 3.3066 | 3.3052 | yes |

Batteryless USB100 and USB500 still cross below the model's 3 V floor in the one-radio stress case. Fewer radio channels therefore do not establish safe batteryless operation or grant a higher source-current allowance. Pack, cable, regulator and effective-capacitance assumptions require bench validation.

Numerical inputs are in `power-metrics.json` and `corners/*.json`; regenerate this report with `python hardware/sim/power_compare.py`.
