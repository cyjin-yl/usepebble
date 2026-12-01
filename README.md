# Pebble

Pebble is an open-source wireless input-relay prototype with a **remembered device library and one to four concurrent radio channels**. The host runs the viewer, screen receivers and HTTP/WebSocket/MCP bridge; the compact A0 board is designed to forward HID input through an ESP32-S3 and independently powered CH582F Bluetooth endpoints. Video travels directly from a target's screen sender to the host receiver. The local demo uses virtual targets and requires no board, receiver, or API key.

## Run the local demo

Requires Python 3.11+ and Node.js 22.12+. From the repository root, start the bridge in mock mode:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e packages/bridge
PEBBLE_MODE=mock python -m bridge --host 127.0.0.1 --port 8030
```

In a separate terminal, install and start the viewer:

```sh
npm --prefix apps/web ci
npm --prefix apps/web run dev
```

Open the loopback URL printed by Vite. It proxies the browser API and WebSockets to the running bridge. The bridge is not an authentication boundary; keep both processes local and only connect owned or authorized targets. See the [bridge guide](packages/bridge/) and [host API contract](packages/bridge/API.md) before attaching real devices or receivers.

For the standalone simulation, append `?demo=1` to the WebUI URL; it does not need the Python bridge. See [build and browser tests](apps/web/README.md).

![Pebble WebUI showing the selected demo channel, screen, controls and action trace](docs/assets/usepebble-web.png)

## Devices, connections and casting

The device library defaults to **256 remembered devices**, independently of the number of radio channels. It can be configured for 128 or another explicit capacity up to 4096. A one-channel product still keeps its whole device library. Reducing the active connection limit never deletes remembered devices; removing a record is an explicit operation.

These counts describe **host registry records**. The initial flashable CH582
application persists **one BLE bond per radio, slot 0**; the USB target profile
defaults to that limit. The portable core's 128/256-slot tests do not establish
256 persisted keys on a physical CH582. A larger radio profile must be explicitly
configured after its target firmware and storage are verified.

| Setting | Meaning |
| --- | --- |
| `PEBBLE_HARDWARE_CHANNELS=1..4` | Fitted radio count for the product SKU; firmware and assembly variants use the same one-to-four model. |
| `PEBBLE_ACTIVE_LIMIT=1..4` | Concurrent connection budget, at most the fitted count; also adjustable in the WebUI. |
| `PEBBLE_PAIRED_LIMIT=256` | Host registry capacity. A remembered record does not prove a radio has stored its BLE keys. |
| `PEBBLE_REGISTRY_FILE=/path/devices.json` | Override the default durable state location; preferences and companion enrollment survive host restarts. Use `:memory:` for a disposable session. |

The default state lives under the user's platform state directory, with separate mock and serial registries. The WebUI provides search, pagination, remembered-device management, pinning, per-device roaming eligibility and a live connection budget. Automatic roaming visits waiting eligible devices on idle channels, honoring idle and minimum-dwell intervals. It protects the selected input target and pinned connections, and shares the input command lock so a handoff cannot split a HID report sequence. All of this is executable in bridge mock mode. The [A0 USB gateway](docs/usb-gateway.md) acknowledges local power switching and completed UART forwarding. Its TX-only radio wiring provides no BLE return channel, so real reconnect/roaming remains unavailable and Bluetooth delivery stays unverified.

The [lightweight companion](docs/companion.md) is a Python resident client with no mandatory third-party dependencies. It polls its authenticated device mailbox and starts a locally configured screen sender only on demand. Optional WebRTC and Wayland portal/PipeWire senders deliver frames into the existing receiver. The Wayland sender uses the desktop's source selection and consent, and can retain a compositor-approved restore token. Linux, macOS and Windows startup templates are included. Native mobile screen capture and operating-system permission dialogs remain platform-specific; the guide states what is implemented and what has been tested.

See [the device and companion API](packages/bridge/API.md) and [firmware](firmware/ch58x-hid/) for the distinction between host records, radio bonds, connected peers and the focused input target.

## Architecture

The host receives PNG frames from simulated displays or an external receiver. HID input travels separately through an explicitly configured direct CH UART or the A0 ESP32-S3 USB gateway. The gateway serializes radio selection, UART drain and TX parking, and reports local state with request-matched acknowledgements. Default firmware keeps radio power disabled until a board/supply operating profile is qualified. See [architecture and integration boundaries](docs/architecture.md) for the mock, direct serial and A0 paths.

## Source layout

| Path | Contents |
| --- | --- |
| [`apps/web/`](apps/web/) | Browser viewer for the bridge and simulated targets |
| [`packages/bridge/`](packages/bridge/) | Host display/input bridge, API, MCP, receiver and slot integration |
| [`packages/companion/`](packages/companion/) | Small resident launcher, optional on-demand WebRTC sender and startup templates |
| [`hardware/pcb/`](hardware/pcb/) | Pebble A0 KiCad 9.0.x PCB, schematic, libraries, verification scripts and exports |
| [`hardware/sim/`](hardware/sim/) | ngspice power/interface models and host firmware fault fixtures |
| [`hardware/enclosure/`](hardware/enclosure/README.md) | Double-curved A0 shell and magnetic dock in CadQuery (STEP/STL), plus an OpenSCAD service fit tray and PCB fit checks |
| [`firmware/pebble-s3/`](firmware/pebble-s3/) | Forwarding core, ESP-IDF GPIO/UART adapter, USB gateway, factory recovery and native/host builds |
| [`firmware/ch58x-hid/`](firmware/ch58x-hid/) | Portable HID/loader cores plus a real CH582F UART/BLE application, durable slot 0 and locked WCH cross-build |
| [`docs/`](docs/) | [HID UART protocol](docs/hid-protocol.md) and [flashing/recovery guide](docs/firmware-flashing-anti-brick.md) |

The A0 board is 56 × 47 mm with four layers, a single-cell power path, provision for an OLED, and bottom pogo contacts. The [layout and electrical notes](hardware/pcb/) explain the routing constraints, one-to-four-radio assembly variants and pre-fabrication checks. **Do not order or power a board based on the demo, simulations, or CAD previews.** The reports do not qualify assembly, battery charging, RF, USB, BLE pairing, physical recovery, or enclosure fit.

![Pebble A0 KiCad bare-board preview, not an assembled device](hardware/pcb/exports/PCB-3D.png)

## Verify

From the repository root, with pytest, a C11 compiler, and GNU Make available:

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
make -C firmware/ch58x-hid test
make -C firmware/pebble-s3 test
sh hardware/sim/run-hid-faults.sh
sh hardware/sim/run-ch-packer.sh
python scripts/check_branding.py
```

The [software CI](.github/workflows/verify.yml) runs the host and firmware tests, fault campaigns, private D-Bus portal checks, branding check and browser smoke tests. The [ESP firmware CI](.github/workflows/firmware.yml) compiles and exports real Xtensa bootloader/application images for safe-default and qualification-fixture profiles using ESP-IDF v5.4.4. The [CH582 firmware CI](.github/workflows/ch582.yml) verifies journal/GATT behavior and cross-links the real RISC-V ELF/HEX/BIN with the pinned WCH SDK and compiler. The [hardware CI](.github/workflows/hardware.yml) reruns native KiCad ERC/DRC and schematic parity, PCB and enclosure contracts, component/impedance evidence, OpenSCAD rendering and circuit models. Native CAD success is not a fabrication release: the [PCB verification and export guide](hardware/pcb/#verification-and-exports) explains the separate manufacturing gate and review-only outputs.

See the [simulation guide](hardware/sim/) for the ngspice and fault campaigns and their limits. Run `make -C hardware/enclosure test` with the [CadQuery dependencies](hardware/enclosure/) to verify shell and dock fit and the checked-in STEP/STL exports. See the same guide for the independent OpenSCAD tray. For the WebUI build and smoke commands, see the [browser verification guide](apps/web/README.md#browser-verification).

## License and credits

[MIT](LICENSE), except separately identified third-party assets or libraries. Project co-authors: [@cyjin-yl](https://github.com/cyjin-yl) (idea and direction) and [@maxxagent](https://github.com/maxxagent) (implementation and integration). Thanks to the Pebble community. See [credits and upstream provenance](CREDITS.md).
