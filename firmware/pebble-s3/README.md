# Pebble: ESP32-S3 control interface

Pebble is a thin HID forwarder: one ESP32-S3 selects among one to four independently powered CH582F BLE radios. Video capture, vision, and the Agent Slot run elsewhere. This directory contains the portable forwarding core and a separate ESP-IDF factory recovery/reference probation app. Factory recovery never powers a radio. Normal OTA execution now includes a [USB local-ACK gateway](../../docs/usb-gateway.md) with the actual ESP GPIO/UART adapter; its local operating profile is disabled by default pending measured power/startup qualification. This is not a claim of hardware bring-up.

## Build and try the factory path

Use [ESP-IDF v5.4.4](https://github.com/espressif/esp-idf/tree/v5.4.4) with the ESP32-S3 compiler:

```sh
cd firmware/pebble-s3
idf.py build
```

The checked-in defaults target the A0 BOM's `ESP32-S3-MINI-1-N8`: 8 MiB flash and **no PSRAM**. Start with a fresh `sdkconfig` when switching from another board or project. Keep the initial `idf.py flash` operation for blank/ROM recovery fixtures: the generated flash recipe also writes initial OTA metadata. Do not use it for an ordinary update. The `factory_recovery` partition is at `0x10000` (size `0x170000`) and the two OTA partitions are at `0x180000` and `0x4c0000` (size `0x340000` each). The second-stage bootloader, partition table, NVS, PHY area and dual-sector OTA metadata also fit within the actual 8 MiB.

1. With stable power, hold `PAIR_N` before reset or power-on and keep holding it until the factory boot proceeds. The bootloader checks for five seconds of sampled-low GPIO2 after initialization. USB Serial/JTAG supplies the hardware CDC console (`status`, `ap`, `off`, `reboot`, `resume`); `status` shows running and selected images, OTA state, reset reason and RTC startup count. This is not a raw OTA stream over CDC.
2. Connect USB-C (`USB_PRESENT_N` must be low), send `ap`, then join the WPA2 recovery AP using the random credentials printed on USB. The AP starts only on this local command, allows one station, and expires after ten minutes. Visit `http://192.168.4.1/`, or POST the raw app `.bin` as `application/octet-stream` to `/ota` with its exact Content-Length, `X-Pebble-Token` from USB, and `X-Pebble-SHA256` (64 hexadecimal digits). Use a trusted digest and a trusted Wi-Fi client; HTTP has no TLS and is for this isolated setup AP only. USB100 remains selected; do not assume a weak USB source without a battery can power Wi-Fi and flash writes.
3. Use **app** `build/pebble_factory.bin` as the trusted reference trial image, not the bootloader, partition table, or a merged image. Staging validates length, chip, image/app magic, streamed SHA-256, actual flashed length and SHA-256 readback, and ESP-IDF image verification before changing boot metadata. The updater only writes the inactive OTA slot before selection; recovery Wi-Fi configuration and PHY calibration are RAM-only and don't need application NVS. It preserves the selected known-good OTA and refuses to replace its fallback while a prior trial is still new or pending. There is one writer; invalid or disconnected uploads do not select a target. A failure while writing selection is reported as uncertain; inspect `status`, and do not infer the old selection from the HTTP response alone.
4. Release `PAIR_N` and send `reboot`. Staged is not confirmed. The reference app (when running from an OTA slot) keeps the radios off, subscribes to the task watchdog, and waits for at least eight timely watchdog resets and I²C checks over at least four seconds (seven-second probation deadline). Checks sample GPIO12/13 idle and make a bounded address-only probe; an absent OLED is allowed, a timeout or stuck-low bus is not. N8 has no PSRAM to test. The reference app marks a pending image valid and clears the RTC startup count only on success. On a fault it restarts without confirming so the normal IDF rollback selector runs. `resume` is a USB-only escape from a factory streak latch: it clears only the RTC startup count and restarts, without validating an image or changing OTA metadata. Use it with PAIR released if a bypassed pending trial blocks staging.

### Early boot and trust boundaries

- The linked `bootloader_after_init` hook reads GPIO2 before the normal OTA selector or any application starts. Except on a deep-sleep wake, a five-second sampled low (5 ms sample interval, after an initial 5 ms settle) boots **only** the verified factory image. Forced recovery does not read or modify OTA selection and cannot fall through to third-party code if factory is missing or invalid; use the GPIO0/EN ROM download path in that case. The 9 s boot RTC watchdog is refreshed once before sampling and again before factory image validation; it is not fed in the sampling loop.
- ESP-IDF's CRC-checked reserved RTC FAST memory counts loaded app starts, including factory, before application entry. If three prior starts did not clear that count, the next boot goes directly to factory. A verified successful stage clears it as well. The ESP32-S3 ROM aliases some chip-level brownouts and super-watchdog resets with cold power-on (`0x01`); this code clears the record for that code and the system brownout code (`0x0f`). All other reasons retain the count if its CRC remains valid. Deep sleep skips the physical gesture but still honors the streak. Power loss or corrupted RTC contents cannot disable the independent physical route. A bootloader failure before an image reaches the load step is not counted as an application start.
- Compatible apps using ESP-IDF must reserve the same RTC configuration, use the RTC API on CPU0 and only confirm/clear after their own successful health checks. The open developer build has no Secure Boot, flash encryption, immutable factory partition, or hardware write protection against arbitrary privileged app code. An owner-built image can confirm itself early, disable watchdogs, alter RTC state or overwrite recovery. The checksum proves bytes, not publisher authority or app behavior.
- Built-in USB is **USB Serial/JTAG CDC**, not TinyUSB or a CH ISP bridge. The normal application ships the bounded USB gateway and GPIO/UART radio HAL described below. Factory recovery keeps every radio off. There is no OLED rendering, normal-app Wi-Fi upload, raw OTA CDC transfer, or BLE return path. There is no per-radio power-good on A0. USB enumeration, GPIO/I²C timing, AP/WPA2 behavior, OTA/rollback and ROM recovery under interrupted power still require bench testing.

## Pinout and local controls

Pin and net source: [rev A0 KiCad netlist](../../hardware/pcb/exports/Pebble.xml), cross-checked with the [schematic source table](../../hardware/pcb/scripts/design.py). See also the [schematic contract](../../hardware/pcb/SCHEMATIC-CONTRACT.md). GPIOs below refer to the ESP32-S3 (U1).

| Function | GPIO / net | Control behavior |
| --- | --- | --- |
| CH1 radio | GPIO4 `CH1_EN`; GPIO8 `CH1_TX` | Active-high load enable, held low before firmware; dedicated TX line |
| CH2 radio | GPIO5 `CH2_EN`; GPIO9 `CH2_TX` | Same behavior, independent supply and line |
| CH3 radio | GPIO6 `CH3_EN`; GPIO10 `CH3_TX` | Same behavior, independent supply and line |
| CH4 radio | GPIO7 `CH4_EN`; GPIO11 `CH4_TX` | Same behavior, independent supply and line |
| Pair button | GPIO2 `PAIR_N` | Active-low input. The portable helper classifies single and double clicks but does not bind actions. Pairing applies only to an explicitly selected channel; a button event alone does not authorize power-off. |
| Boot pad | GPIO0 `ESP_BOOT_N` | Pulled-high boot strap, not an application control button |
| Battery monitor | GPIO1 `VBAT_ADC` | ADC1 reads the battery voltage divider; calibrate ADC and scale by the actual divider. This is not per-radio power-good, charge status, or a battery-percent estimate. |
| OLED and dock I²C | GPIO12 `I2C_SDA`; GPIO13 `I2C_SCL` | Open-drain, shared 3.3 V pullups. J3 is for the 0.42-inch 72×40 OLED; verify panel controller/address/init before writing a driver. |
| Dock GPIO | GPIO14 `DOCK_GPIO` | 3.3 V only, keep high-impedance with no internal pull until an accessory's electrical contract is known |
| Charger EN1 | GPIO15 `CHG_500_EN` | BQ24074 EN1 (U3 pin 6), pulled low at reset |
| USB-C VBUS sense | GPIO16 `USB_PRESENT_N` | Input only; Q1 pulls low when USB-C VBUS is present, with an external 10 kΩ pull-up to main 3.3 V |
| Charger EN2 | GPIO17 `CHG_MODE_EN2` | BQ24074 EN2 (U3 pin 5), pulled low at reset |
| Native USB | GPIO19 `USB_DM`; GPIO20 `USB_DP` | USB FS, not a CH UART receive path |

Keep EN1 and EN2 low for USB100 (100 mA input-current mode). Use USB500 only after verifying that the source supplying the charger is allowed to furnish 500 mA; return to USB100 if that authorization is lost or uncertain. `USB_PRESENT_N` is an active-low open-drain sense of USB-C VBUS before the diode OR, not current authorization. USB-C and dock feed the same `CHARGER_IN` node through separate diodes. There is no dock-present signal or sensing of which input supplies the OR output.

J4 pogo order: **1 GND / 2 `DOCK_5V` / 3 SDA / 4 SCL / 5 `DOCK_GPIO`**. `DOCK_5V` is a charge input, not an accessory supply; no 5 V on logic pads. Verify connector orientation, accessory bus addresses and pullups, charge-source coexistence, and hot-plug behavior before using a dock. OLED and local controls do not depend on CH rail power. A future display may show selected channel, measured battery voltage and local rail/forwarding state; it must not label a peer “paired”, “connected” or “released” based only on these signals.

## Power and UART sequence

Four TX-only lines feed per-radio partial-power-down (`Ioff`) buffers powered by their respective switched rails. A 47 kΩ resistor per channel (R102/R202/R302/R402) pulls the **ESP-side buffer input** to main 3.3 V, even when that radio's rail is off, as long as main 3.3 V is present. The pull-up is not on the radio-side RX net. Each buffer output goes to CH582F UART1 PA8 (RX); PA9 is not wired to the ESP32-S3 as an RX path. The GPIO matrix can connect one hardware UART TX to one of the four pads at a time. Use 115200 baud, 8N1, no flow control, with the shared [HID v1 protocol](../../docs/hid-protocol.md). Channels are physical **1–4**. The bond-index wire field spans **0–255**, independently of the mux selector; the current CH582F firmware implements only **slot 0**.

1. **Reset/park:** detach UART output before changing GPIO mux or changing any rail. The HAL parks all **ESP TX pads** high-impedance with internal pulls disabled, including any pad about to lose radio power. The **board nets remain pulled high**, not floating, and powered radios keep their UART idle. Verify buffer behavior and no back-power through UART; `Ioff` is a hardware safeguard, not permission to drive an off branch. Scope the transition to check for false start bits.
2. **Enable:** assert only the chosen load switch. Do not route TX until the branch rail and its buffer are power-good and the CH UART startup guard has elapsed. If there is no wired PG signal, validate worst-case startup and brownout behavior on the board before choosing a measured guard/monitoring policy. A delay or VBAT reading alone does not prove an individual rail is good. The portable core has no guessed delay and requires the HAL to indicate readiness explicitly.
3. **Forward:** start with UART idle, route only the ready destination, recheck readiness, and write one complete frame. Wait for the last stop bit to leave the shift register (not merely for a write or FIFO to accept bytes) before detaching. Only then park the pads and switch routes. Do not queue input for an unavailable channel or replay a partial write. Bound timeouts; a driver fault must abort buffered TX and park safely before recovery.
4. **Release:** end held inputs with a neutral keyboard report, neutral relative mouse report, and digitizer flags zero at the last known coordinates. On a planned handoff, try these on the outgoing channel first. If the route is not ready or a send fails, surface that release is unconfirmed; do not substitute a power cycle or rail cut. Do not auto-replay input.
5. **Explicit power-off:** `pb_disable(pb, channel, locally_confirmed)` does not send neutral reports. The local caller must separately authorize and confirm that powering off the named channel is safe. A UART write, a neutral sequence that drained locally, a timeout, or a button event alone is not confirmation. With `locally_confirmed == false` it returns `PB_NOT_AUTHORIZED` without touching hardware. For a confirmed request the core drains UART through the last stop bit without aborting, parks the pads high-impedance, and only then asks the HAL to deassert that channel's load enable. Other radio rails stay unchanged. The HAL must mark the target not ready before returning success, even if the rail has not yet discharged. Faulted controllers refuse the operation; a drain or park failure cannot invoke the load switch. A failed switch callback latches a fault; do not assume the rail is off or retry automatically. UART errors never trigger power-off.

`PB_LOCAL_OK` means a local GPIO operation completed or a frame drained and the route was parked. It does **not** prove rail voltage, CH582F command processing, BLE readiness, or a host release. There is no ACK, pairing status, response line, or delivery retry in v1. Recover a latched UART fault locally only after verifying safe pad/rail state and letting the receiver discard any partial frame via its board-defined inter-byte timeout. Reinitialize the controller before attempting any further reports; never infer a disconnect from a timeout.

### Button events

Poll `pb_button_sample` with the `PAIR_N` level (`true` = high/released) and a monotonic millisecond tick, typically every few milliseconds. A press and release must each be stable for at least 25 ms. One completed click becomes `PB_BUTTON_SINGLE` after a 300 ms window; two completed clicks before that deadline produce only `PB_BUTTON_DOUBLE`. A button held at startup is ignored until released and pressed again. These are event labels only: they don't pair, release HID, change power, or authorize another action.

## Trusted local forwarding only

There are no network listeners in the core. Keep forwarding disabled until a trusted controller is provisioned. If a companion exposes MCP, make it loopback-only by default; any Wi-Fi control link must authenticate the controller and protect traffic before accepting input, pairing, or power requests. A shared LAN, SSID, private IP or discovery packet is not authentication. Do not expose unauthenticated HTTP, WebSocket, or MCP on Wi-Fi, an AP, or the Internet. Authorize target/channel mapping locally, gate pairing/bond deletion explicitly, validate operation sizes, and serialize bounded jobs. Do not use UART CRC as authentication.

## Host test

```sh
make -C firmware/pebble-s3 test
make -C firmware/ch58x-hid test
```

[`include/pebble.h`](include/pebble.h) declares the HAL for the ESP32-S3 adapter, including the required `drain_tx` and `disable_power` hooks. The C core shares the existing CH58x v1 opcode constants and CRC routine. Host tests cover exact v1 frames, neutral reports, independent load-switch control, UART drain/park ordering and failures, and button debounce, click deadlines, and tick wraparound. The USB/GPIO/UART gateway is compiled against ESP-IDF and tested through the host-to-C protocol path. Physical USB/GPIO/UART behavior, startup qualification, ADC monitoring, OLED/pogo and BLE connections have not been exercised on hardware.

## One-to-four-channel product variants

`CONFIG_PEBBLE_FITTED_CHANNELS` is an ESP-IDF build setting, range 1–4, default
4. It identifies the actual populated CH1…CHn assembly variant; the recovery
console prints it and still leaves every rail off. A forwarding application
must call `pb_init_sku` with that trusted board count and an initial active
limit no greater than the fitted count. Host policy can reduce the active
limit, but cannot enable an unfitted channel. The firmware API validates both
channel sends and power-on requests against the installed and active limits.

`pb_set_active_limit` can raise a policy limit up to the installed count. A
reduction requires deliberate local authorization; each powered radio being
removed receives neutral keyboard, mouse and pen reports, drains its UART,
parks TX and then turns off its own load switch. Failure stops the reduction,
keeps the old logical limit and reports the failure; rails already disabled
remain off. An I/O fault latches the controller until local recovery. This is
local electrical sequencing and makes no claim that the BLE host received a
release. Tests exercise all four fitted counts and failure before power-off.

The portable CH core indexes 128/256 bond slots when a board HAL independently
implements that key capacity. The current CH582F target persists one bond at
slot 0, and the host USB profile enforces that limit by default. Host registry
capacity is independent of radio key storage and the number of fitted radios. A0 still
has TX-only radio links. Its normal application implements the USB local
HID/power gateway, while factory recovery only reports status. Host automatic
roaming remains unavailable because no BLE-status return path exists. See the
[USB gateway protocol and operating profile](../../docs/usb-gateway.md).
