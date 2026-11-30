# Pebble schematic ↔ layout/firmware contract (active)

`hardware/pcb/scripts/design.py` exposes the carrier-compatible `S` and `P`: `S[key].footprint` and `P` parts with `sheet,symbol,ref,value,nets,sch,pcb,mpn,dnp`; `pcb` is deliberately empty (layout owns placement). Read all on-board refs from KiCad XML `hardware/pcb/exports/AirKVM-Pebble.xml`, use PCB footprints from `S`; custom footprints under `hardware/pcb/lib/Pebble.pretty`. Root `AirKVM-Pebble.kicad_sch`, plus `Channel-1.kicad_sch` through `Channel-4.kicad_sch`. Cross-sheet labels are bare net names; root-only KiCad net names have `/` prefix; sheet-local names `/Channel n/…`. Do not assume net number stability.

| ESP GPIO | Net | Role |
|---:|---|---|
| 0 | ESP_BOOT_N | Strapping, boot pad, pulled high |
| 1 | VBAT_ADC | Battery voltage divider, ADC1 |
| 2 | PAIR_N | Pair/disconnect button, active low |
| 4/5/6/7 | CH1_EN / CH2_EN / CH3_EN / CH4_EN | Active-high independent switched supplies; held low before FW |
| 8/9/10/11 | CH1_TX / CH2_TX / CH3_TX / CH4_TX | Host TX-only, via per-radio Ioff buffer powered by that radio |
| 12/13 | I2C_SDA / I2C_SCL | OLED + dock pogo; board 3.3 V pullups |
| 14 | DOCK_GPIO | 3.3 V only, high impedance at reset |
| 19/20 | USB_DM / USB_DP | Native USB FS |
| 15 | CHG_500_EN | BQ24074 EN1; 500 mA mode only after authorized, low at reset |
| 16 | USB_PRESENT_N | Inverted raw USB VBUS sensing via Q1, not dock VBUS |
| 17 | CHG_MODE_EN2 | BQ24074 EN2; low at reset. High only together with EN1 high for input standby |

One UART may be routed through the ESP GPIO matrix (or per-pin software UART): establish all non-active TX GPIOs idle high; serialize whole frames, wait for TX idle before routing away, restore high idle, not simultaneous UART writes. CH582F UART1 PA8 receives only; PA9 available only as a local DNP/test access if fitted, not a host RX. Radios stay powered independently and can maintain BLE links concurrently. The user interface is independent of CH power.

Radio ref pattern copied from carrier: U100/200/300/400 CH582F, U101/201/etc. TPS22918 load switch (QOD tied to output), U102/202/etc. SN74LVC1G125 Ioff UART buffer (VCC from switched rail; OE# tied low); Y100 etc. RF clock; J101 etc. antenna U.FL and J100 etc. bare debug pads (no header). Each domain `/Channel n/CHn_3V3`. `CHn_EN`, `CHn_TX`, `3V3`, `GND` global. CH582 PA9 / chip pad 7 is NC, not a copper RX path.

- U1 ESP32-S3-MINI-1-N8, local `Pebble:ESP32-S3-MINI-1` footprint (antenna at negative local Y, no layers in intrinsic keepout; layout honors additional clearances). U1 pads 23/24 are GPIO19/20 and route D−/D+ through R3/R4 22 Ω, J1 both orientations + U2 rail-less ESD. J1 S1 shield and all GND tied to main GND. Power `J1 USB_VBUS → F1 → D1`, `J4 DOCK_5V → F2 → D2`, joined `CHARGER_IN` at cathodes → U3 BQ24074 power-path linear charger → `VSYS` → U4 TPS63070 / L1 buck-boost → `3V3`. U3 and U4 decoupling as placed by their refs; U4 custom `Pebble:TI_RNM0015A`, pads 7/8 & 12/13 internally + by footprint paired, 10 is PGND. U3 exposed pad 17 GND.
- J2 keyed JST PH 3-pin: 1 protected `VBAT` / 2 10 kΩ pack NTC `BAT_NTC` / 3 GND. R17 thermal bypass is explicitly DNP (pack thermistor is required for charging by default). No separate charger-side ideal diode needed for USB ↔ dock; D1/D2 are power Schottkys.
- J3 module solder pads: Ronboe MC042GW 0.42-inch SSD1315 72×40, 3.3 V, pin 1 GND / 2 3V3 / 3 I2C_SCL / 4 I2C_SDA, R8/R9 4.7 kΩ. Fit the module directly to the provision footprint (confirm geometry against received module); no external harness is required for routing signals. Display module/enclosure clearance is mechanical.
- J4 bare bottom contacts `Pebble:Pogo_1x05_P2.54_D1.65`: 1 GND / 2 DOCK_5V / 3 I2C_SDA / 4 I2C_SCL / 5 DOCK_GPIO. Footprint is front-local geometry; the board placement **flips J4 to B**, no paste. Also flip J100/200/300/400 bare debug pads to B if preferred. No part to populate at bare-pad refs.
- Layout: 56 × 47 mm rounded / four layers. H1 and H2 are the two `MountingHole:MountingHole_2.7mm_M2.5` NPTH locating holes. Include both refs in PCB placement/parity; they have no BOM/position entry and layout owns their coordinates. Published `exports/AirKVM-Pebble.xml` and local footprints can be used now; do not infer fab readiness from schematic ERC.
