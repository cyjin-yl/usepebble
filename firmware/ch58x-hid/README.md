# CH58x HID firmware core

This is C11 code intended for the WCH CH582/CH58x MCU per Pebble UART channel. It is an allocation-free core with a streaming UART parser, report-only keyboard/relative mouse/absolute pen HID descriptors, and a BLE pairing/slot state machine. It compiles into a static library; **there is no flashable CH58x application in this tree**. The default build is for the host, not a WCH target.

```sh
make -C firmware/ch58x-hid
make -C firmware/ch58x-hid test
```

`CC`, `AR`, `CPPFLAGS`, `CFLAGS`, and `BUILD_DIR` are configurable. For integration either compile `src/pebble_hid.c` and `src/hid.c` directly into the board application or build the library in a separate `BUILD_DIR` with the same WCH SDK compiler and ABI flags as the application. The source is allocation-free C11; the board toolchain supplies standard `memcpy` and `memset`. API: [`include/pebble_hid.h`](include/pebble_hid.h). Wire format: [`docs/hid-protocol.md`](../../docs/hid-protocol.md).

## Board/HAL work still required

1. Pick the exact CH58x part, board pin map, WCH SDK/toolchain version, startup files, clock, linker script, and flash/debug workflow. Set up the 115200 8N1 UART and a bounded IRQ RX ring. Feed bytes to `ph_core_receive` from the serialized main loop (never concurrently from IRQ and BLE callbacks), and call `ph_core_uart_reset` on overrun or inter-byte timeout after draining already received bytes. Call `ph_core_tick` with elapsed milliseconds even with no UART traffic.
2. Integrate the WCH USB Device driver. Supply a device descriptor with a legitimate VID/PID, board-specific strings and power attributes; the sample configuration assumes bus power up to 100 mA and endpoint `0x81` with a 16-byte buffer. Implement EP0 standard/HID control handling and service interrupt IN. Serve `ph_hid_report_map` as the report descriptor, and use `ph_usb_input_packet` to add the ID in front of each report. Do not advertise boot protocol or LED output support. Set `usb_ready` only while configured and available as the active input recipient.
3. Integrate the WCH BLE peripheral/GATT/security stack. Expose one HID service using the same Report Map and three Input Report characteristics with the supplied Report References and separate CCCDs. Supply HOGP information/control attributes and secure the service according to the target profile; use only report mode. `ble_ready` must confirm that the current connection is the selected peer and encrypted, with HID input delivery enabled; `hid_send` must also check the specific report's notification subscription. Notify each characteristic with the raw payload, not the USB ID prefix.
4. Restore the complete occupied-slot bitmap and selected slot with `ph_core_init_registry(bitmap, bitmap_len, capacity, selected)`. Select capacity 128 or 256 for a product; the bitmap consumes at most 32 bytes and does not contain keys. The four-slot `ph_core_init` helper is for older host fixtures only. Implement `ble_configure` to reconnect or advertise only as requested, disallow new bonds outside the pairing window, and implement `ble_release_disconnect`: it returns true only after neutral keyboard/mouse/pen reports drain and the old peer's disconnection event is observed. A queued request returns false and leaves BLE forwarding blocked until a successful explicit retry. Missing hooks never count as success. Persist a successfully paired peer in the requested slot before calling `ph_core_bond_saved`; persist selection on `PH_BLE_RECONNECT` and deselection on `PH_BLE_IDLE`. Suppress callbacks from canceled or expired pairing attempts (an old completion for a slot can otherwise be mistaken for a new one). Make `ble_clear_bonds` remove the keys and slot metadata, cancel any in-flight bonding and prevent continued delivery under the deleted keys. Limit pairing to deliberate operator actions in the product.
5. Implement bounded, ordered TX buffering in `hid_send`; copy the payload before returning. Do not drop releases merely because the preceding endpoint transfer is busy. Flush stale queued input on disconnection or route change; arrange a neutral report to the outgoing host before a planned handoff and test disconnect/reconnect while keys, buttons, and tip are held. The core does not maintain per-host held state and cannot confirm delivery.

Host tests exercise the exact frames, recovery on corrupt/truncated input, report dimensions, transport preference, and pairing transitions using a fake HAL. WCH SDK linking, flashing, USB enumeration, BLE pairing persistence, and host compatibility (especially pen on mobile platforms) are unverified. No live hardware path is simulated by the HAL API.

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
no return UART or host BLE gateway, so it cannot confirm or automate these
transitions on a physical board yet. The fake-HAL tests cover 128/256 capacity,
slot 255, full-store refusal, persisted deletion, failed/missing disconnect
hooks and blocked stale-target delivery. They do not establish WCH flash
capacity, radio-stack limits, or successful pairing on hardware.
