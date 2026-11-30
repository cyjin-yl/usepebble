# CH58x HID firmware core

This is C11 code intended for the WCH CH582/CH58x MCU per AirKVM UART channel. It is an allocation-free core with a streaming UART parser, report-only keyboard/relative mouse/absolute pen HID descriptors, and a BLE pairing/slot state machine. It compiles into a static library; **there is no flashable CH58x application in this tree**. The default build is for the host, not a WCH target.

```sh
make -C firmware/ch58x-hid
make -C firmware/ch58x-hid test
```

`CC`, `AR`, `CPPFLAGS`, `CFLAGS`, and `BUILD_DIR` are configurable. For integration either compile `src/airkvm.c` and `src/hid.c` directly into the board application or build the library in a separate `BUILD_DIR` with the same WCH SDK compiler and ABI flags as the application. The source is freestanding C and does not call a C library. API: [`include/airkvm.h`](include/airkvm.h). Wire format: [`docs/hid-protocol.md`](../../docs/hid-protocol.md).

## Board/HAL work still required

1. Pick the exact CH58x part, board pin map, WCH SDK/toolchain version, startup files, clock, linker script, and flash/debug workflow. Set up the 115200 8N1 UART and a bounded IRQ RX ring. Feed bytes to `ak_core_receive` from the serialized main loop (never concurrently from IRQ and BLE callbacks), and call `ak_core_uart_reset` on overrun or inter-byte timeout after draining already received bytes. Call `ak_core_tick` with elapsed milliseconds even with no UART traffic.
2. Integrate the WCH USB Device driver. Supply a device descriptor with a legitimate VID/PID, board-specific strings and power attributes; the sample configuration assumes bus power up to 100 mA and endpoint `0x81` with a 16-byte buffer. Implement EP0 standard/HID control handling and service interrupt IN. Serve `ak_hid_report_map` as the report descriptor, and use `ak_usb_input_packet` to add the ID in front of each report. Do not advertise boot protocol or LED output support. Set `usb_ready` only while configured and available as the active input recipient.
3. Integrate the WCH BLE peripheral/GATT/security stack. Expose one HID service using the same Report Map and three Input Report characteristics with the supplied Report References and separate CCCDs. Supply HOGP information/control attributes and secure the service according to the target profile; use only report mode. `ble_ready` must confirm that the current connection is the selected peer and encrypted, with HID input delivery enabled; `hid_send` must also check the specific report's notification subscription. Notify each characteristic with the raw payload, not the USB ID prefix.
4. Restore the occupied-slot mask and selected slot from persistent storage before `ak_core_init`. Implement `ble_configure` to reconnect or advertise only as requested, disallow new bonds outside the pairing window, and disconnect or quiesce a previous peer before switching. Persist a successfully paired peer in the requested slot before calling `ak_core_bond_saved`; persist selection on `AK_BLE_RECONNECT` and deselection on `AK_BLE_IDLE`. Suppress callbacks from canceled or expired pairing attempts (an old completion for a slot can otherwise be mistaken for a new one). Make `ble_clear_bonds` remove the keys and slot metadata, cancel any in-flight bonding and prevent continued delivery under the deleted keys. Limit pairing to deliberate operator actions in the product.
5. Implement bounded, ordered TX buffering in `hid_send`; copy the payload before returning. Do not drop releases merely because the preceding endpoint transfer is busy. Flush stale queued input on disconnection or route change; arrange a neutral report to the outgoing host before a planned handoff and test disconnect/reconnect while keys, buttons, and tip are held. The core does not maintain per-host held state and cannot confirm delivery.

Host tests exercise the exact frames, recovery on corrupt/truncated input, report dimensions, transport preference, and pairing transitions using a fake HAL. WCH SDK linking, flashing, USB enumeration, BLE pairing persistence, and host compatibility (especially pen on mobile platforms) are unverified. No live hardware path is simulated by the HAL API.

The separate resident updater builds as `libairkvm-boot.a`; it is not part of the HID application entry points. See [the bootloader protocol, flash assumptions and power-loss tests](BOOTLOADER.md).
