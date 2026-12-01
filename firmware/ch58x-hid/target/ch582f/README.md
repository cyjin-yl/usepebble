# CH582F A0 standalone target

This directory builds a real CH582F application linked with WCH's BLE V2.1 and
ISP libraries. It binds the existing UART protocol and HID report map to UART1
and an encrypted BLE GATT service. **The supported persistent bond capacity is
one, using slot 0.** No hardware has been flashed, and pairing, RF operation and
power-loss behavior have not yet been measured on a board.

## Build and outputs

Linux x86-64 with Python 3.12, Git and Make is the reproducible build environment:

```sh
make -C firmware/ch58x-hid test
make -C firmware/ch58x-hid target-deps
make -C firmware/ch58x-hid test-target
make -C firmware/ch58x-hid target-ch582f
```

`dependencies.json` pins:

| Dependency | Exact selection |
| --- | --- |
| WCH SDK | `openwch/ch583` commit `bd508ad7ceed48377619837051412a651952857f` |
| BLE library | `CH58x_BLE_LIB_V2.1`, full library rather than ROM wrapper |
| Compiler | WCH-indexed `riscv-none-embed-gcc` 8.2.0, Linux x86-64 |
| Archive SHA-256 | `967fb021e5689ff79a06a71c7e54fb7face418d5e9b27ec64f5e56687557a282` |
| MCU / ABI | CH582F, `rv32imac`, `ilp32`, 60 MHz |

The compiler archive URL/checksum come from
[WCH's board-manager index](https://github.com/openwch/board_manager_files/blob/main/package_ch32v_index.json).
The build refuses a different SDK revision, modified tracked SDK files, or an
unexpected compiler fingerprint. An existing installation can be supplied:

```sh
make -C firmware/ch58x-hid target-ch582f \
  WCH_SDK_ROOT=/absolute/path/to/ch583 \
  WCH_TOOLCHAIN_DIR=/absolute/path/to/wch_gcc_8_linux-8.2.0
```

Outputs are in `build/ch582f/`:

- `pebble-ch582f-standalone.elf`, `.hex`, `.bin` and `.map`.
- `build-manifest.json`: dependency hashes, application source hashes, image
  hashes, load range, stack reservation and remaining RAM/flash.
- WCH and linked runtime license notices.

The build checks for unresolved symbols, an ELF32 little-endian entry at zero,
load segments wholly inside user CodeFlash, and separation of static RAM from
the reserved stack. CI repeats the host tests and actual cross-link, and retains
the binaries, map and manifest as artifacts. A successful build establishes
link compatibility, not a measured BLE/HID result.

## Board binding

| Function | Implemented behavior |
| --- | --- |
| Clock | External 32 MHz oscillator, PLL 60 MHz; `HSECap_12p` initial tuning |
| UART | UART1 RX on PA8, 115200 8N1; PA9 TX driver stays disabled |
| RX buffering | 256-byte IRQ/main-loop ring; overrun/error latches and discards the damaged stream |
| Parser timing | 10 ms observed inter-byte timeout; reset on framing/overrun errors |
| Scheduler | Serialized TMOS task every 5 ms, elapsed time from the actual 0.625 ms SDK clock |
| Low-frequency clock | Calibrated internal LSI; no external 32 kHz crystal assumed |
| HID | One report-only HID service, shared report map, keyboard/mouse/pen Input Reports and individual CCCDs |
| Security | Encrypted and bonded link required before input forwarding; no fixed passkey |
| USB | Disabled; no USB descriptors, VID/PID, enumeration or USB host claim |
| Storage | Checked, read-back-verified two-bank journal around the SDK's opaque 256-byte SNV block |

The selected 9 pF crystal has external load capacitors DNP. `HSECap_12p` is the
WCH setting for 12 pF per internal capacitor, giving an estimated effective
9 pF with an assumed 3 pF stray contribution. Cold/hot startup, drive level and
frequency offset still require measurement; see the hardware component-selection
report. The target uses the actual WCH factory MAC address.

The UART IRQ only fills the bounded ring. Parser calls, core timers, BLE
callbacks, GATT submission and persistent state updates run serially through
TMOS. This image does not create a return channel: ESP32's local UART-drained
acknowledgement cannot mean that the radio accepted, paired, encrypted or
delivered a report.

## Actual bond and control semantics

The core is initialized with capacity **1**, never with a fabricated bitmap of
128/256 keys. The WCH header defines 8-bit SNV item identifiers, the bond item
region `0x20..0x6f`, and six item identifiers per bond; SDK central examples
describe a six-device bonding limit. Those public interfaces do not establish
support for the project's 128/256-key target. This binding uses one configured
SNV block so the requested slot and the single durable SDK record cannot be
confused. It does not parse or rewrite WCH's private key layout. Expanding it
requires a documented stable mapping between requested IDs and persisted peer
records, an adequate key store and supported stack APIs; a larger host registry
or occupancy bitmap supplies none of these.

On a fresh erased board, advertising remains off until an explicit PAIR command.
PAIR enables a 60-second window. Pairing uses NoInputNoOutput/Just Works because
A0 has no trusted passkey input/display path; this gives encryption without MITM
authentication. Input remains blocked during pairing. Only a successful current
connection's `GAPBOND_PAIRING_STATE_BOND_SAVED` event, a one-bond count, successful
flash commits and an encrypted link allow `ph_core_bond_saved(0)`. Expired or
canceled attempts cannot become accepted bonds through a late save callback.
Reconnects disable new pairing and filter connections through the SDK's bond
whitelist/resolving list. `GAPBOND_ERASE_AUTO` is disabled, so a full store refuses
PAIR instead of silently replacing the host.

SELECT 0 reconnects the sole stored peer. SELECT 1..255 is invalid and blocks
input through the unchanged core validation; host configurations for this image
must declare `bond_capacity: 1`. An explicit PAIR can recover from SELECT 0 on
an empty board. The host tests preserve the rule that failure to release a
previous peer still prevents pairing.

There is a copied FIFO for input reports. A notification buffer shortage keeps
the queued report for retry. Queue/RX overflow triggers neutralization and a
controlled disconnect instead of losing a key/button release silently. The
release path drops stale queued input, sends neutral reports for previously used
report types, requires an empty local queue and
`LL_GetNumberOfUnAckPacket(connection) == 0`, requests disconnection, and waits
for the actual GAP disconnect event. WCH documents this API as the count of
unacknowledged packets in the connection buffer. Its fixed-library notification
path queues these small reports synchronously into that buffer. The completion
still does not prove that a host application acted on an HID report.

For a connected peer, a core DISCONNECT/CLEAR/FORGET command can initially return
false while this asynchronous release runs. **Repeat the intended control
command after release completes**; the core never treats a queued disconnect as
success. There is no A0 return UART to announce completion. A HAL-triggered
overflow release consumes proven completion through `ph_core_disconnect`, so a
later SELECT 0 can reconnect. Missing subscriptions for a previously used report,
unexpected disconnect before neutral ACK, or the three-second release deadline
causes a failed gate and requires recovery/restart; it cannot produce a success
claim. CCCD changes and suspend behavior still need host compatibility testing.

## Persistence and recovery

The SDK sees one logical 256-byte SNV block. Flash callbacks treat the bytes as
opaque and return failure on range errors, erase/program errors or readback
mismatch. They do not use the SDK example's unconditional-success callbacks.
Separate occupied/selected flags are included in the same journal snapshot.
The occupied flag is committed only after the SDK's successful save event;
selection/deletion must also commit before success is reported.

Two 512-byte physical banks each contain version, sequence, payload and CRC-32,
with a separate commit word programmed last. The old bank remains valid until
the replacement has been written and verified. Boot picks the latest valid
snapshot. Two fully erased banks initialize an empty store; unexplained
corruption or a read failure stops initialization instead of erasing evidence.
If power is lost during the very first empty-store commit, there may be no valid
bank to recover. This deliberately stops before UART initialization; recovery
requires a physical service operation to erase just the journal region. UART
CLEAR cannot repair that startup failure.
An SDK bond count that disagrees with metadata suppresses advertising and input;
an explicit CLEAR while disconnected can remove an interrupted pairing's orphan
record. A storage fault remains latched until restart. This verifies logical
recovery; actual CH582 DataFlash erase isolation, brownout behavior, timing and
wear still need board tests.

Starting from an existing committed snapshot, the host fault test interrupts
**every one of 1,025 byte-operation boundaries**
across erase, payload write and commit. Reopening must yield exactly the prior
or new snapshot, never partial keys/selection. It also covers rejected
out-of-range writes, failed reads and both banks corrupt. RAM queue tests cover
100,000 RX cursor operations, overflow, copied payloads and neutral ordering.

## Standalone memory map and ROM rescue

The [WCH CH583/CH582 datasheet, §2.3.1](https://file.wch.cn/download/file?id=353)
defines these regions:

| Region | Addresses | This image |
| --- | --- | --- |
| User CodeFlash | `0x00000000..0x0006ffff` | Standalone entry/vector load at zero; all image load data checked to stay inside |
| DataFlash | `0x00070000..0x00077fff` | Journal only at physical `0x00077000..0x000773ff` (EEPROM offsets `0x7000..0x73ff`) |
| Vendor BootLoader | `0x00078000..0x0007dfff` | Not part of the image and not written by the application |
| InfoFlash | `0x0007e000..0x0007ffff` | Not part of the image and not written by the application |
| SRAM | `0x20000000..0x20007fff` | Static data/highcode, remaining gap, and a 4 KiB reserved stack at the top |

This image is **not** linked behind the separate resident updater in
`BOOTLOADER.md`, and it does not implement the updater's UART protocol. Flash the
standalone HEX/BIN only with a qualified CH582F service fixture and compatible
WCH tool; do not append it to an assumed resident-loader offset. The build emits
no flash command and never changes boot/debug/protection options. Preserve the
vendor BootLoader/InfoFlash and verify `CFG_BOOT_EN`/debug configuration before
depending on ROM rescue.

A0 exposes the radio's service USB and TCK/TIO pads. Use the manufacturer's
CH58x USB ISP or WCH two-wire serial debug procedure for the exact chip/fixture;
TCK/TIO is not an ARM SWD claim. The board's normal USB connector belongs to the
ESP32 and does not by itself expose each CH582's ROM ISP. No physical rescue,
erase, programming or readback test has been performed here.

Sources: pinned [SDK header and APIs](https://github.com/openwch/ch583/blob/bd508ad7ceed48377619837051412a651952857f/EVT/EXAM/BLE/LIB/CH58xBLE_LIB.h),
[WCH RTC HAL](https://github.com/openwch/ch583/blob/bd508ad7ceed48377619837051412a651952857f/EVT/EXAM/BLE/HAL/RTC.c),
[flash API definitions](https://github.com/openwch/ch583/blob/bd508ad7ceed48377619837051412a651952857f/EVT/EXAM/SRC/StdPeriphDriver/inc/ISP583.h),
and [dependency notices](NOTICE.md).
