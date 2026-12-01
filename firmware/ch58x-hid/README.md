# CH58x HID core and CH582F application

The allocation-free C11 core provides a streaming UART parser, report-only
keyboard/relative mouse/absolute pen descriptors, and a BLE pairing/slot state
machine. The default build remains a host library. There is now also a real
**CH582F standalone application** using a pinned WCH SDK and compiler, with
UART1 PA8 reception, encrypted BLE GATT notifications and checked local bond
persistence. It produces ELF, HEX and BIN images; it has not been flashed or
physically qualified. Its actual persistent capacity is **one bond, slot 0**.
The portable core's 128/256-slot tests do not enlarge that hardware capacity.

```sh
make -C firmware/ch58x-hid
make -C firmware/ch58x-hid test
make -C firmware/ch58x-hid target-deps
make -C firmware/ch58x-hid test-target
make -C firmware/ch58x-hid target-ch582f
```

`CC`, `AR`, `CPPFLAGS`, `CFLAGS`, and `BUILD_DIR` are configurable. For integration either compile `src/pebble_hid.c` and `src/hid.c` directly into the board application or build the library in a separate `BUILD_DIR` with the same WCH SDK compiler and ABI flags as the application. The source is allocation-free C11; the board toolchain supplies standard `memcpy` and `memset`. API: [`include/pebble_hid.h`](include/pebble_hid.h). Wire format: [`docs/hid-protocol.md`](../../docs/hid-protocol.md).

See [CH582F target build, memory map, persistence and recovery](target/ch582f/README.md)
for dependency pins and the current physical limits. `target-ch582f` accepts
`WCH_SDK_ROOT` and `WCH_TOOLCHAIN_DIR` for an existing locked installation.
The target explicitly returns `usb_ready=false`: A0's CH582 USB signals are
service pads, and this image does not claim USB HID enumeration.

## Portable HAL integration contract

The following requirements remain applicable to additional board targets. The
CH582F binding implements UART/BLE/runtime/storage for one bond; it does not
provide a 128/256-key WCH store or the optional USB HID backend below.

1. Pick the exact CH58x part, board pin map, WCH SDK/toolchain version, startup files, clock, linker script, and flash/debug workflow. Set up the 115200 8N1 UART and a bounded IRQ RX ring. Feed bytes to `ph_core_receive` from the serialized main loop (never concurrently from IRQ and BLE callbacks), and call `ph_core_uart_reset` on overrun or inter-byte timeout after draining already received bytes. Call `ph_core_tick` with elapsed milliseconds even with no UART traffic.
2. Integrate the WCH USB Device driver. Supply a device descriptor with a legitimate VID/PID, board-specific strings and power attributes; the sample configuration assumes bus power up to 100 mA and endpoint `0x81` with a 16-byte buffer. Implement EP0 standard/HID control handling and service interrupt IN. Serve `ph_hid_report_map` as the report descriptor, and use `ph_usb_input_packet` to add the ID in front of each report. Do not advertise boot protocol or LED output support. Set `usb_ready` only while configured and available as the active input recipient.
3. Integrate the WCH BLE peripheral/GATT/security stack. Expose one HID service using the same Report Map and three Input Report characteristics with the supplied Report References and separate CCCDs. Supply HOGP information/control attributes and secure the service according to the target profile; use only report mode. `ble_ready` must confirm that the current connection is the selected peer and encrypted, with HID input delivery enabled; `hid_send` must also check the specific report's notification subscription. Notify each characteristic with the raw payload, not the USB ID prefix.
4. Restore the complete occupied-slot bitmap and selected slot with `ph_core_init_registry(bitmap, bitmap_len, capacity, selected)`. Select the implemented physical key capacity: 1 for this CH582F target, or 128/256 only for an independently implemented store. The bitmap consumes at most 32 bytes and does not contain keys. The four-slot `ph_core_init` helper is for older host fixtures only. Implement `ble_configure` to reconnect or advertise only as requested, disallow new bonds outside the pairing window, and implement `ble_release_disconnect`: it returns true only after neutral keyboard/mouse/pen reports drain and the old peer's disconnection event is observed. A queued request returns false and leaves BLE forwarding blocked until a successful explicit retry. Missing hooks never count as success. Persist a successfully paired peer in the requested slot before calling `ph_core_bond_saved`; persist selection on `PH_BLE_RECONNECT` and deselection on `PH_BLE_IDLE`. Suppress callbacks from canceled or expired pairing attempts (an old completion for a slot can otherwise be mistaken for a new one). Make `ble_clear_bonds` remove the keys and slot metadata, cancel any in-flight bonding and prevent continued delivery under the deleted keys. Limit pairing to deliberate operator actions in the product.
5. Implement bounded, ordered TX buffering in `hid_send`; copy the payload before returning. Do not drop releases merely because the preceding endpoint transfer is busy. Flush stale queued input on disconnection or route change; arrange a neutral report to the outgoing host before a planned handoff and test disconnect/reconnect while keys, buttons, and tip are held. The core does not maintain per-host held state and cannot confirm delivery.

Host tests exercise exact frames, corrupt/truncated input recovery, report
dimensions, transport preference and pairing transitions. Additional CH582
runtime tests cover ring wrap/overrun, copied ordered reports, actual ACK-count
and disconnect-event gates, and 1,025 journal power-cut points. The target is
cross-compiled and linked with the real WCH BLE/ISP libraries. Flashing, BLE
pairing across real power cycles, RF behavior and host compatibility (especially
pen on mobile platforms) remain unverified.

The separate resident updater builds as `libpebble-boot.a`; it is not part of the HID application entry points. See [the bootloader protocol, flash assumptions and power-loss tests](BOOTLOADER.md).

## Remembered bonds and handoff

`PH_BOND_SLOTS` is 256, independent of the number of radios assembled on the
controller. Bond IDs 0–255 fit the existing one-byte SELECT payload; the
internal `PH_NO_SLOT` is `0xffff` so slot 255 is usable. HAL slot parameters are
`uint16_t`. A full store refuses pairing without overwriting a key. A successful
`ph_core_bond_saved` reserves exactly the pending slot only after the board has
persisted the key. Per-peer `ph_core_forget_bond` / opcode `0x14` changes the
bitmap only after durable HAL deletion; `0x13` requests an acknowledged local
disconnect. Failed neutralization or disconnect blocks later BLE input rather
than directing it to the previous peer. Invalid or unoccupied selection also
blocks BLE forwarding until a valid explicit selection.

A radio still has only one active BLE peer. The controller may operate 1–4
separate radios simultaneously. Bond keys belong to the radio that created
them; they cannot be copied or reassigned by changing a host registry ID.
The host's many-device registry and scheduler are complete in mock mode. A0 has
no return UART, so the ESP32 cannot confirm these radio transitions. The real
CH582 target exposes one key slot; the fake-HAL tests cover 128/256 capacity,
slot 255, full-store refusal, persisted deletion, failed/missing disconnect
hooks and blocked stale-target delivery. They do not establish WCH flash
capacity, radio-stack limits, or successful pairing on hardware. An explicit
PAIR can recover from selecting an empty slot, but it still must successfully
quiesce any previous peer. Invalid selection never permits stale-host input.
