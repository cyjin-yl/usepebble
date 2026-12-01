# Pebble

Pebble is the compact **HID relay**, not an SBC replacement. The board design uses an ESP32-S3 to forward input from a separate, trusted host and four independently powered CH582F Bluetooth HID endpoints. Screen capture, the MCP server and automation stay on the host. The monorepo contains the compact Pebble design; older carrier prototypes are outside this board design.

The board is 56 × 47 mm, with 5 mm corner radii, two 2.7 mm NPTH locating holes and four FR-4 copper layers. Open [`Pebble.kicad_pro`](Pebble.kicad_pro) in KiCad 9.0.2 or a later 9.0 patch (9.0.2 and 9.0.6 have been exercised). This is open CAD, not a tested device or radio-certified design. Do not order from previews. See the [electrical review](ELECTRICAL.md), [layout and stack-up notes](PCB-LAYOUT.md), and [export gate](#verification-and-exports) first.

![Pebble native KiCad 3D board view](exports/PCB-3D.png)

- [Power, interface and firmware fault simulations](../sim/): executable models, numerical results and waveforms; not bench qualification.
- [Open firmware and anti-brick recovery](../../docs/firmware-flashing-anti-brick.md): ESP OTA/ROM rescue, the A0 one-way CH582F update boundary and Rev B service proposals.
- [Parametric service fit tray](../enclosure/README.md): OpenSCAD geometry, PCB datums and explicit tolerance assumptions; physical fit remains unverified.

## ESP32-S3 pin assignment

| GPIO | Board net | Function |
| --- | --- | --- |
| 0 | `ESP_BOOT_N` | Boot strap; pull low only for ROM download mode. |
| 1 | `VBAT_ADC` | ADC1 battery divider. Calculate the voltage from the measured divider and calibrated ADC; do not treat raw ADC readings as state of charge. |
| 2 | `PAIR_N` | Rear pairing/disconnect switch, active low. The portable core can classify a debounced single/double press; the ESP-IDF integration must bind those events to local policy. |
| 4, 5, 6, 7 | `CH1_EN` … `CH4_EN` | Active-high enables for four separate radio supplies, external default-off pull-downs. |
| 8, 9, 10, 11 | `CH1_TX` … `CH4_TX` | Four physical TX-only lines to CH582F UART1 RX (`PA8`), one powered-off-protected buffer per branch. |
| 12, 13 | `I2C_SDA`, `I2C_SCL` | Local 3.3 V I²C with pull-ups; OLED and dock contacts share the bus. |
| 14 | `DOCK_GPIO` | 3.3 V dock detect/wake; define polarity in the dock contract. Leave high impedance when unused. |
| 15, 17 | `CHG_500_EN`, `CHG_MODE_EN2` | BQ24074 EN1 and EN2. Both are held low at reset for USB100. With EN2 low, EN1 selects USB500 only after the source permits it. |
| 16 | `USB_PRESENT_N` | Active-low USB VBUS presence through Q1. This does not prove source-current allowance or reliably distinguish which input supplies the OR node. |
| 19, 20 | `USB_DM`, `USB_DP` | Native USB-C full-speed data/debug pair. |

Use one ESP hardware UART through the GPIO matrix, serialized by a single executor. Route to exactly one of GPIO8–11 **at a time**. Non-selected powered branches stay at UART idle; off branches are disconnected/parked according to the buffer's powered-off specification. The board has weak 47 kΩ TX input pull-ups to main 3.3 V so a parked ESP pad can still leave the buffer input at a defined idle level. After routing, send an entire [HID protocol](../../docs/hid-protocol.md) frame at 115200 8N1, wait for the final stop bit, then detach. A single UART does not impose single-radio BLE operation: independently powered radios can remain bonded and connected simultaneously. There is no host RX or air delivery ACK; a local `sent` response means only that UART transmission finished. The [controller contract](../../firmware/pebble-s3/) specifies startup guard time, power changes, and loss-of-control behavior.

For deliberate shutdown, stop routing new events to that target, send neutral keyboard/mouse/digitizer reports and drain the UART if the channel remains available. The portable `pb_disable` requires explicit local authorization, a drained UART and a safe parked TX state before deasserting that channel's enable. A physical disconnect or fault must not be reported as proof the controlled host received the releases. The [CH582F target](../../firmware/ch58x-hid/target/ch582f/README.md) implements one persistent bond with a checked two-bank journal; actual power-cycle and BLE tests remain outstanding. A channel LED, USB descriptor, or UART receive is not a substitute for bench confirmation of a BLE connection.

Keep the OLED/status UI local. Only authorized operator action should enter pairing or clear persisted bonds. Use an authenticated, trusted link for any Wi-Fi transport; an ESP relay is not an access-control boundary. Do not expose it or the host bridge to guests or the Internet.

## Power and USB

- J1 is a USB 2.0 Type-C **device/sink**, not a USB host or PD port. Separate 5.1 kΩ `Rd` resistors terminate CC1 and CC2. Both orientations reach GPIO19/20 via 22 Ω series resistors and the TPD2E2U06 shunt ESD protection. The ESP32-S3 native USB serial/JTAG interface is separate from the four BLE UARTs. `ESP_BOOT_N` and `ESP_EN` service pads allow ROM boot recovery; test USB-C orientation, VBUS sensing, suspend and download behavior.
- USB VBUS and the dock charge contact pass through separate fuses and Schottky inputs to a shared BQ24074 PowerPath charger. `J2` is a three-pin **protected pack connector**: BAT+ / 10 kΩ pack NTC / ground. It is not a two-pin JST polarity convention. Verify the thermistor curve, polarity, charge-current/temperature limits, and absence of backfeed before attaching a battery or dock. The simulated-NTC resistor is DNP and is not a substitute for battery temperature protection in service.
- The nominal ISET charge current is about 200 mA, subject to input limiting, thermal regulation and system load. USB100 is the default; USB and dock remain subject to a source-current and thermal budget. Do not assume a dead or absent battery plus a 100 mA port can start or sustain the ESP and four active radios, or that a PTC guarantees a USB current limit. The TPS63070 single-inductor buck-boost makes the main nominal 3.3 V; four TPS22918 switches supply the isolated radio domains. A radio shutting down uses its load switch; the OLED and ESP remain on the main rail.
- The 330 kΩ / 220 kΩ ADC divider with a 100 nF reservoir ideally scales 4.2 V to 1.68 V. Allow the filter to settle, use an appropriate ADC attenuation and calibrate against measured battery voltage. This is not charge current, temperature, or a per-radio power-good input.

## Display and magnetic expansion

- **J3**, OLED: 3.3 V I²C connector/provision for a 0.42-inch 72 × 40 module using an SSD1315-compatible I²C interface. It is not a pin-compatible raw OLED glass or bare FPC interface. Confirm the module's pin order, address (often `0x3C`), internal charge pump/driver, panel offset and current. Avoid redundant strong pull-ups on the breakout. The dead-front tint and optical clearance are enclosure work, not features of the PCB.
- **J4**, bottom contacts. Read pin numbering on the PCB/fab drawing before designing the mating part. Contacts are optional and not themselves a magnetic connector. A keyed enclosure or fixture must prevent reversed or shifted docking. Make ground first and break it last. Treat the charge contact as an **input**, not a protected 5 V output.

| J4 | Function | Requirement |
| --- | --- | --- |
| 1 | Ground | Common return. |
| 2 | Dock charge input | Regulated 5 V only; never connect directly to the battery or apply USB-PD voltage. |
| 3 | SDA | 3.3 V open-drain I²C. No 5 V or drive into an unpowered board. |
| 4 | SCL | 3.3 V open-drain I²C. No 5 V or drive into an unpowered board. |
| 5 | Detect/wake | 3.3 V logic only, preferably an open-drain contact controlled by the dock. |

The dock is not a USB port. J4 comprises five copper lands on the bottom, 2.54 mm pitch, centered at PCB drawing coordinates (43.0, 44.3) mm. SW1 is also on the bottom. See the [bottom-side view](exports/PCB-bottom-3D.png). I²C hot plug and ESD performance have not been validated. Do not energize external SDA/SCL pull-ups when Pebble is off. Add system-level switch/bus isolation for an independently powered dock. Verify VBUS reverse isolation between dock and USB before populating or using both at once.

## Review before physical build

1. Use a protected single-cell Li-ion/LiPo pack rated for the selected charge current, correct connector polarity, and an enclosure with battery clearance. Do not charge a damaged cell. Validate USB current budgeting at boot, source handoff, charging, battery-only load, cutoff behavior, and regulator temperature. A bench supply and dummy load replace the battery for initial validation.
2. Inspect footprint orientation and test fixture access. Verify EN defaults off, each off rail and buffer do not backfeed, and the ESP does not brown out when all radios start. Validate that the physical switch recovers or disconnects input even when Wi-Fi is lost.
3. Agree a four-layer stack-up with the fabricator, then verify USB differential and RF feed impedance on that stack-up. Keep the ESP module antenna clearance free of copper on every layer and clear of the battery, metal shields, magnets, cables and enclosure hardware. For the CH radios, route and terminate the U.FL pigtails according to the external antenna specification; a connector at each corner does not guarantee isolation. Use a VNA, current measurement and four-concurrent-link tests in the intended enclosure. DRC cannot validate RF matching, coexistence, thermals or EMC.
4. Check availability and assembly rotation of each exact part. The optional OLED module, antenna cables/radiators, battery, dock hardware and enclosure are separate system parts, not covered by the PCB's layout previews.

## Verification and exports

Use KiCad **9.0.2 or a later 9.0 patch**. `scripts/verify-export.sh --check` runs native ERC, PCB DRC with schematic parity, report validation, critical wiring and the additional engineering audit. It returns the native-check status while recording the separate engineering verdict. `--manufacturing` requires both gates to pass and currently returns **5**; `--review` emits explicitly marked review plots without releasing fabrication data.

```sh
cd hardware/pcb
sh scripts/verify-export.sh --check
sh scripts/verify-export.sh --review
# Expected to refuse the current board:
sh scripts/verify-export.sh --manufacturing
```

The current native run has zero ERC/DRC violations, unconnected items and schematic-parity issues, and passes the independent wiring check with no ignored native rules. The [engineering report](exports/design-review.json) now records **two blockers**, both external release evidence: fabricator-approved stack-up and impedance-coupon verification. The former 142 non-ground L2 segments, 46 continuous long narrow-power spans, USB launch reference gaps and 132 conservative drill/solder-pad overlap candidates are cleared. Exact fitted component order codes are documented and released. See [verification](exports/verification.txt), [ERC](exports/ERC.rpt), [DRC](exports/DRC.rpt) and [layout details](PCB-LAYOUT.md).

Both USB connector trunks use F.Cu, with no USB vias. Their main coupled section uses 0.28 mm traces and a 0.18 mm gap; routed skew is 0.4967/0.4865 mm for the two connector orientations, below the unchanged 0.5 mm project target. The trunks and ESP-to-series-resistor launches have complete sampled L2 ground coverage. Power routes meet the project's continuous-neckdown limit, including connections across vias. These geometric results do not establish controlled impedance; the [stack-up and impedance review](docs/impedance-review.md) supplies candidate calculations and identifies the fabricator and measurement evidence still required.

Old manufacturing Gerbers have been removed. The current [Gerber/Excellon files](exports/review-gerbers/) are **review-only**, as are the [assembly CPL](exports/CPL.csv) and bare-board views.

### One-to-four-radio assembly variants

[`scripts/variants.py`](scripts/variants.py) generates reviewed population BOM/CPL pairs in [`exports/variants/`](exports/variants/). Pebble-1/2/3/4 have **68/84/100/116** fitted positions respectively. The eight external crystal-load capacitors are DNP because the selected crystal uses the CH582 internal tunable capacitors. Unused radio branches are DNP, while **R101, R201, R301 and R401 remain fitted in every variant** to keep all EN lines default-off. The validator checks BOM quantities and placement coverage, with the through-hole J2 connector handled separately. These variants reduce physical radio count independently of remembered-device capacity; they inherit the same blocked PCB manufacturing status.

### Parts and budget

The [engineering BOM](exports/BOM.csv) covers 146 schematic designators. All **116 standard fitted positions** have exact manufacturer order codes and LCSC/JLC mappings. R20 uses YAGEO `RC0402FR-07316KL` / `C185427`; the four crystals use LIMING `3225-32-9-10-10/A` / `C2981707`. The [selection report](docs/component-selection.md) records the divider tolerance calculation and the corrected crystal loading. Component selection is complete; oscillator tuning and hardware performance still require measurement. R20's current quote is unknown, so no complete current board price is claimed. See the [procurement note](docs/procurement.md) for the dated price snapshot, missing quote, stock and MOQ effects. The [JLC-style BOM](exports/JLC-review-BOM.csv) remains a review file, not an assembly purchase order.
