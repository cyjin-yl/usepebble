# AirKVM UART HID protocol (v1)

One link runs between the bridge and one HID MCU. Use binary UART, 115200 baud by default, 8 data bits, no parity, one stop bit (8N1), no flow control. Use the board's UART electrical levels; this is not RS-232. The MCU consumes commands only. No acknowledgement, status, or retry protocol is defined; a completed bridge write proves neither processing nor delivery to the controlled host.

## Frame

| Offset | Length | Field |
| --- | ---: | --- |
| 0 | 2 | Start of frame: `A5 5A` |
| 2 | 1 | Version: `01` |
| 3 | 1 | Opcode |
| 4 | 2 | Payload length, unsigned little-endian |
| 6 | variable | Payload (may contain any byte, including `A5 5A`) |
| 6 + length | 2 | CRC, unsigned little-endian |

The CRC is CRC-16/CCITT-FALSE (`poly=0x1021`, `init=0xFFFF`, no reflection, `xorout=0`, check `123456789` → `0x29B1`). Cover the version, opcode, both length bytes, and payload in wire order; do not include the start-of-frame bytes or CRC itself. V1 accepts only the opcodes and exact lengths below (maximum frame size 16 bytes). The MCU searches for a new start-of-frame on bad version, opcode, length or CRC and silently discards malformed commands. An inter-byte timeout or UART overrun may discard an incomplete frame.

## Commands and reports

| Opcode | Payload bytes | USB/BLE HID report ID |
| --- | --- | ---: |
| `01` Keyboard | 8: modifier mask, reserved byte (`00`), six USB HID keyboard usage IDs (`00` for unused positions) | 1 |
| `02` Relative mouse | 4: buttons (bits 0–7 = buttons 1–8), signed `dx`, `dy`, `wheel` (8-bit two's complement, −128…127) | 2 |
| `03` Absolute digitizer | 5: flags (bit 0 = tip, bit 1 = in range, others zero), X and Y as little-endian `uint16`, each `0…32767` | 3 |
| `10` Enter pairing | 0 | — |
| `11` Clear bonds | 0 | — |
| `12` Select bond | 1: slot index `0…3` | — |

Keyboard, mouse button and digitizer flags represent current state, not deltas. Follow a press with a release; e.g. all-zero keyboard payload, zero button mask, or digitizer flags zero with the same X/Y as the press. For a digitizer tap, send flags `03` then `00`. Digitizer coordinates are normalized, not pixels; the HID report map declares a single absolute pen/stylus, not a multitouch screen. Host support for that usage varies.

The UART payload has **no** report ID prefix. USB interrupt IN carries `[ID][payload]` on a single report-only HID interface; BLE HOGP notifies only `[payload]` using the input characteristic with Report Reference `[ID, 01]`. USB wins when both transports are ready; otherwise the core sends to the ready BLE peer for the selected slot, except while pairing. If no matching transport is ready, reports are not queued by the core or replayed.

Slots are per MCU, not globally numbered UARTs. The firmware allows one selected BLE peer at a time. `10` opens a 60-second window in the lowest free slot, or refreshes an open window. If all four slots are full, it does nothing. A saved bond becomes selected; expiry returns to the previously selected peer, if any. `12` selects an existing bond (and ends any pairing window). Selecting an invalid or empty slot deselects BLE so later reports do not go to the previous peer. A valid but newly selected peer may take time to become ready; input sent while it is unavailable is dropped. If multiple BLE host mappings share a UART, leave that MCU's USB HID transport disconnected so it cannot take precedence. `11` clears all local bonds and closes the window if the board confirms persistent deletion; it cannot clear the host's bond cache. These commands are fire-and-forget even when they are ignored. CRC is corruption detection, not authentication; keep the UART and bridge API on trusted links.

## Example frames (hex)

```text
A5 5A 01 01 08 00 02 00 04 00 00 00 00 00 89 9C  # Shift + A usage
A5 5A 01 02 04 00 05 80 7F FF 27 91              # Buttons 1/3, dx=-128, dy=127, wheel=-1
A5 5A 01 03 05 00 03 FF 7F 00 00 CB 13           # Tip and in range, x=32767, y=0
A5 5A 01 10 00 00 17 B1                          # Enter pairing
A5 5A 01 11 00 00 27 86                          # Clear bonds
A5 5A 01 12 01 00 02 E0 5A                       # Select slot 2
```

See [`firmware/ch58x-hid/README.md`](../firmware/ch58x-hid/README.md) for the CH58x board integration boundary. This UART carries input only, not video.
