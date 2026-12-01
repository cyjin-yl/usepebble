# Pebble

Pebble is an open-source, four-channel wireless input-relay prototype. The Linux host runs the viewer, screen receivers and HTTP/WebSocket/MCP bridge; the compact A0 board is designed to forward HID input through an ESP32-S3 and up to four independent CH582F Bluetooth endpoints. Video does not pass through the board. The local demo uses virtual targets and requires no board, receiver, or API key.

## Run the local demo

Requires Python 3.11+ and Node.js 22.12+. From the repository root, start the bridge in mock mode:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e packages/bridge
AIRKVM_MODE=mock python -m bridge --host 127.0.0.1 --port 8030
```

In a separate terminal, install and start the viewer:

```sh
npm --prefix apps/web ci
npm --prefix apps/web run dev
```

Open the loopback URL printed by Vite. It proxies the browser API and WebSockets to the running bridge. The bridge is not an authentication boundary; keep both processes local and only connect owned or authorized targets. See the [bridge guide](packages/bridge/) and [host API contract](packages/bridge/API.md) before attaching real devices or receivers.

For the standalone simulation, append `?demo=1` to the WebUI URL; it does not need the Python bridge. See [build and browser tests](apps/web/README.md).

![Pebble WebUI showing the selected demo channel, screen, controls and action trace](docs/assets/usepebble-web.png)

## Architecture

The host receives PNG frames from simulated displays or an external receiver. HID input travels separately: the bridge can use a configured legacy direct UART, but the A0 board does not yet ship an ESP-to-host input gateway. See [architecture and integration boundaries](docs/architecture.md) for the mock, serial, and A0 paths.

## Source layout

| Path | Contents |
| --- | --- |
| [`apps/web/`](apps/web/) | Browser viewer for the bridge and simulated targets |
| [`packages/bridge/`](packages/bridge/) | Host display/input bridge, API, MCP, receiver and slot integration |
| [`hardware/pcb/`](hardware/pcb/) | Pebble A0 KiCad 9.0.6 PCB, schematic, libraries, verification scripts and exports |
| [`hardware/sim/`](hardware/sim/) | ngspice power/interface models and host firmware fault fixtures |
| [`hardware/enclosure/`](hardware/enclosure/README.md) | Parametric A0 shell and dock, printable STEP/STL, and nominal fit checks |
| [`firmware/pebble-s3/`](firmware/pebble-s3/) | Portable forwarding core, ESP-IDF factory recovery reference and host tests |
| [`firmware/ch58x-hid/`](firmware/ch58x-hid/) | Portable HID and resident loader cores and host tests, not a flashable radio app |
| [`docs/`](docs/) | [HID UART protocol](docs/hid-protocol.md) and [flashing/recovery guide](docs/firmware-flashing-anti-brick.md) |

The A0 board is 56 × 47 mm with four layers, a single-cell power path, provision for an OLED, and bottom pogo contacts. This is the Pebble board, not the legacy AirKVM-4CH Carrier. The [layout and electrical notes](hardware/pcb/) explain the pre-fabrication checks. **Do not order or power a board based on the demo, simulations, or CAD previews.** The reports do not qualify assembly, battery charging, RF, USB, BLE pairing, physical recovery, or enclosure fit.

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
```

See the [native KiCad verification instructions](hardware/pcb/#verification-and-exports) for ERC, DRC and schematic parity. The [simulation guide](hardware/sim/) explains how to rerun the ngspice and fault campaigns and what the results do not cover. Run `make -C hardware/enclosure test` with the [CAD dependencies](hardware/enclosure/) for enclosure fit and export checks.

## License and credits

[MIT](LICENSE), except separately identified third-party assets or libraries. Project co-authors: [@cyjin-yl](https://github.com/cyjin-yl) (idea and direction) and [@maxxagent](https://github.com/maxxagent) (implementation and integration). Thanks to the AirKVM community. See [credits and upstream provenance](CREDITS.md).
