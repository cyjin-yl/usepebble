# ESP USB gateway v1

The host can now address the ESP32-S3 USB Serial/JTAG console using a bounded
request/reply protocol. The ESP adapter implements the existing portable
controller with the A0 GPIO matrix, independent CH load enables and UART1 at
115200 8N1. `uart_drained` means the ESP waited through the last stop bit and
parked every TX pad. `local_power_changed` means it completed local switch
sequencing. Neither result proves that a radio accepted input or that a BLE
peer connected, disconnected, paired, or received a report.

## Board operating profile

Default builds allow status and leave all radios off. Factory recovery always
keeps this behavior, including after OTA rollback, even if the same binary
contains a forwarding profile. In a normal OTA slot, forwarding additionally
requires both local build settings:

- `CONFIG_PEBBLE_QUALIFIED_CHANNELS`: maximum populated prefix CH1…CHn qualified
  with the intended supply, battery, loads and temperature; default **0**.
- `CONFIG_PEBBLE_RADIO_STARTUP_GUARD_MS`: measured worst-case startup interval;
  default **0**. The guard is a local routing policy, not a power-good reading.

A0 has no per-radio PG or source-current negotiation. The batteryless USB100
and USB500 simulated stress cases are not qualified. USB VBUS presence, a
host request, or a default delay cannot enable the profile. The gateway never
changes the BQ24074 charger mode; GPIO15/17 remain in the existing USB100 state.
The build profile must therefore qualify that actual input/battery setup.
CI compiles a two-channel/1000 ms **fixture profile** to exercise the enabled
code path; those numbers are not board measurements or release settings.

Before enabling a profile, measure per-rail startup/brownout, current and buffer
Ioff behavior. A GPIO latch and elapsed guard cannot discover later rail loss.
If the application needs operation across changing power sources, add actual
source/rail supervision; do not simply mark all profiles qualified.

## Host configuration

Use an explicit `transport: "pebble_usb"` per target. `channel` selects a
physical CH1…CH4 output on that board. `slot`, if present, remains the bond slot
inside that radio. The initial flashable CH582 target persists **one bond per
radio**, so the USB configuration defaults to `bond_capacity: 1` and only
**slot 0** is valid. Each physical radio has its own slot 0.

```json
{
  "phone": {
    "name": "Phone",
    "serial_port": "/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit-REPLACE_ME-if00",
    "transport": "pebble_usb",
    "channel": 1,
    "bond_capacity": 1,
    "slot": 0,
    "frame_png": "/captures/phone.png",
    "width": 390,
    "height": 844
  },
  "desktop": {
    "serial_port": "/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit-REPLACE_ME-if00",
    "transport": "pebble_usb",
    "channel": 2,
    "bond_capacity": 1,
    "slot": 0
  }
}
```

`bond_capacity` is a local firmware-profile constraint, an integer from 1 to
256. A different radio firmware with independently verified multi-bond storage
can explicitly declare a larger value; it is not discovered or confirmed by
the TX-only ESP link. The host rejects an out-of-range configured slot at
startup and rejects unsupported select/forget commands before any UART write.
The portable-core and PTY tests cover slot 255 with an explicit 256-slot
fixture profile; that does not increase the flashable CH582 target's capacity.
The host's default 256 remembered device records are separate from radio keys.

All targets sharing a USB board share one exclusive serial handle and one
lock. A port cannot mix this protocol with raw CH HID frames. The host never
automatically powers on a channel before input. `POST /api/channels/{id}/power`
with `{"enabled":true}` requests explicit local enable; input remains
unavailable until the profile's startup guard elapses. `{"enabled":false}`
sends neutral keyboard, mouse and pen reports, drains, parks, then deasserts
only the named switch. A failed release/drain/park leaves the switch untouched
and reports the local fault. A local power-off never claims a BLE release ACK.

The existing `X-Pebble-Target` stale-view check and operator lock apply to power
as well as input. Real device-registry connect/disconnect/automatic roaming
remain unavailable because the A0 PCB has no CH-to-ESP return path. The host
can submit explicit pairing and slot commands, but `connected` stays `null`.

`GET /api/channels` polls each configured board once, then adds a `gateway`
object to each corresponding row. Online fields are:

| Field | Meaning |
| --- | --- |
| `version`, `available`, `local_only` | `1`, `true`, `true` |
| `fitted_channels`, `active_limit` | Firmware's local channel ceilings |
| `powered_mask` | Locally acknowledged CH EN latch intent; bit 0 is CH1 |
| `ready_mask` | Enabled outputs whose configured startup interval elapsed |
| `faulted` | Latched local UART/GPIO fault; reboot is required after inspection |
| `power_qualified`, `qualified_channels` | Whether a nonzero local operating profile is active, and its ceiling |
| `source`, `ble_ack` | `"esp_gpio_latch"`, `false` |

`power_enabled` mirrors the per-channel EN bit only while an online, nonfaulted
reply is available. Offline or faulted boards report `power_enabled:null` and
disable HID/pair/power capabilities. Offline `gateway` retains version/source/
local-only/BLE fields and adds `available:false,error`. No cached status is
substituted for a failed fresh read. Existing direct CH UART configurations
retain `uart_submitted` and unknown power/BLE state.

## Wire format and failures

Each request is `@PB1 `, lowercase hexadecimal bytes, and LF. The decoder also
accepts uppercase hex and CRLF. Invalid CRC, length, version, hex or oversized
input causes no I/O. This framing coexists with `status`, recovery commands and
boot diagnostics; CRC is an integrity check, not authentication. Access to the
local USB device and bridge remains the authorization boundary.
An incomplete machine-prefixed line expires after a 250 ms inter-byte gap, so
a later connection cannot finish a previous writer's partial frame. Human
recovery commands retain normal interactive typing behavior.

Request bytes:

| Offset | Size | Content |
| --- | --- | --- |
| 0 | 1 | Version `1` |
| 1 | 8 | Fresh opaque request token |
| 9 | 1 | Operation: `0` status, `1` enable, `2` forward, `3` neutralize/disable |
| 10 | 1 | Physical channel 1…4; status requires 0 |
| 11 | 1 | Payload byte count |
| 12 | N | Forward payload: CH opcode followed by its validated payload; other operations require zero bytes |
| 12+N | 2 | CRC16-CCITT-FALSE, little endian, covering all preceding bytes |

Reply bytes are 19 bytes: version, the same eight-byte token, local `pb_result`
code, fitted count, active limit, powered mask, ready mask, fault byte, qualified
count, BLE-ACK capability byte (always zero), and little-endian CRC over the
first 17 bytes. Result codes are `0` local success, `1` invalid, `2` not ready,
`3` local I/O fault, `4` profile not authorized. The host rejects unknown state
bits, unsupported versions and any nonzero BLE-ACK flag rather than assigning
semantics it does not implement.

Every host request has a fresh random 64-bit token. Wrong-token replies cannot
acknowledge a new request. The ESP caches eight recent exact requests/replies:
duplicates within that bounded window return the original reply without
repeating GPIO/UART actions; token reuse with different content is invalid.
This is bounded duplicate suppression, not durable exactly-once delivery.
The host does **not retry** a timeout, short write, CRC failure or lost ACK;
the API reports that the command may have executed. A new action must be an
explicit caller decision after observing the target. UART faults latch the
controller, detach the TX pads, and cannot route residual bytes to a second
radio. No command changes a power switch merely because an ACK was lost.

## Validation

`make -C firmware/pebble-s3 test` exercises framing, corrupt/truncated requests,
duplicate tokens, local profile gating, fitted channels, neutralization and
fault sequencing. `pytest tests/test_gateway.py` connects the production Python
driver through a kernel pseudo-terminal to the production C gateway and
controller with an instrumented HAL. It checks real request/reply bytes, host
API integration, slot 255 on separate radios, unavailable replies and the
absence of BLE claims. These tests validate software boundaries; they are not
an electrical or radio measurement. The separate ESP32 firmware CI compiles
the actual ESP-IDF adapter, bootloader and recovery for both default and
fixture profiles, pinned to ESP-IDF **v5.4.4**.

The 1 December 2026 local validation used the official v5.4.4 source commit
`296b6eab9445fd720e71aecab961e2d3fbca9944` and its selected
`xtensa-esp-elf esp-14.2.0_20260121` compiler. Both complete Xtensa builds linked
and generated bootloader, partition table and application images:

| Build | Fitted / qualified channels | Startup guard | App bytes | Factory partition free |
| --- | --- | --- | --- | --- |
| Safe defaults | 4 / 0 | 0 ms | 815,120 | 46% |
| CI qualification fixture | 4 / 2 | 1000 ms | 823,856 | 45% |

The bootloader occupied 21,824 bytes. The software suite passed **121 tests**,
including the 19 gateway cases, and both portable C firmware suites passed.
These build results do not qualify the fixture's supply or startup interval,
and no device was flashed as part of this validation.

ESP-IDF references: [v5.4 UART driver](https://docs.espressif.com/projects/esp-idf/en/release-v5.4/esp32s3/api-reference/peripherals/uart.html),
[GPIO configuration](https://docs.espressif.com/projects/esp-idf/en/release-v5.4/esp32s3/api-reference/peripherals/gpio.html),
and [the pinned source](https://github.com/espressif/esp-idf/tree/v5.4.4).
