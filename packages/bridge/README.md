# Pebble host bridge

From the repository root, with Python 3.11 or newer:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e packages/bridge
python -m bridge
```

The bridge listens on `127.0.0.1:8030` by default. Keep it on loopback (including the WebUI proxy); administration and HID are local-only. The per-device companion mailbox has scoped token authentication. Run one bridge process per UART: active selection, task ownership and trace are process-local. The package's Dockerfile binds inside the container; `docker compose -f packages/bridge/compose.yaml up --build` publishes the bridge port on host loopback only.

After building `apps/web`, serve its production assets and the API on the same local origin with `PEBBLE_WEB_DIST="$PWD/apps/web/dist" python -m bridge` from the repository root. Without `PEBBLE_WEB_DIST`, use the Vite dev proxy or another loopback reverse proxy.

The [Pebble WebUI API](API.md) adds CH1–CH4 discovery, explicit transport capabilities, live PNG inputs where configured, HID commands, a task runner, action trace and firmware reference metadata. The [receiver guide](receivers/README.md) documents optional screen capture. The new routes coexist with the legacy API and MCP clients below.

## Legacy bridge API and MCP

- `GET /healthz` checks that the bridge process is responding.
- `GET /api/targets` returns `{ "targets": [{"id", "name", "kind", "width", "height"}], "active_target": "ios" }`. Initial target IDs are `ios`, `android`, `linux`, `web`; arbitrary registered IDs are supported; use the reported dimensions for aspect ratio, not for HID coordinate calculations.
- `GET /api/targets/{id}/frame` returns a PNG. `WS /ws/frames/{id}` sends an initial binary PNG and sends another only when the frame changes. It is a target-specific stream, not an active-target stream.
- `POST /api/targets/{id}/switch` returns `{ "ok": true, "active_target": id }`. `POST /api/targets/{id}/actions` accepts the actions below and returns `{ "ok": true, "target_id": id, "action": action }`. An action applies only to the named target; it does not change the API's active target. For touch, send `Math.round(fraction * 32767)` after clamping each fraction to `[0,1]`.
- Actions: `{ "action": "tap_absolute", "x": 0, "y": 0 }`, `{ "action": "move_relative", "dx": 1, "dy": -1 }`, `{ "action": "type_text", "text": "Hello" }`, `{ "action": "press_key", "key": "Enter" }`, `{ "action": "start_pairing" }`, `{ "action": "clear_pairings" }`, `{ "action": "select_slot", "slot": 0 }`.
- Streamable HTTP MCP: `/mcp`; legacy SSE: `/sse` with its SDK-advertised `/messages/` POST endpoint. Both use the official MCP Python SDK and share target state with REST and WebSockets. Run `python -m bridge --stdio` to launch a separate, standalone MCP bridge subprocess with the same tools and environment configuration. It does not connect to a running HTTP bridge or share its state. Do not run stdio and HTTP against the same UART concurrently; use the HTTP MCP endpoint to share the running bridge.
- MCP tools are `list_targets()`, `switch_target(target_id)`, `capture_frame(target_id)` (PNG image content), `tap_absolute(target_id,x,y)`, `move_relative(target_id,dx,dy)`, `type_text(target_id,text)`, `press_key(target_id,key)`, `start_pairing(target_id)`, `clear_pairings(target_id)`, and `select_slot(target_id,slot)`.
- In mock mode actions also return `state` with `screen`, `text`, `focused`, and `action_count` (and `history` for the Linux terminal). Demo taps use `(7200, 9400)` for iOS Notes and Android Keep, `(16000, 15800)` for the Linux terminal, and `(17100, 16500)` for the Web Explore page. In the simulated terminal, type `help`, `pwd`, `echo some text`, or `clear` and press `Enter`. The terminal never invokes a shell or executes real commands.

## Device configuration

`PEBBLE_MODE=auto` (default) uses mock mode if there is no `PEBBLE_TARGETS_FILE`, `PEBBLE_SERIAL_PORT`, or `PEBBLE_FRAME_PNG`; otherwise it uses serial mode. `PEBBLE_MODE=mock` uses simulated displays and never opens a serial port; it starts with four named targets and supports additional remembered devices. `PEBBLE_MODE=serial` forces real mode even if no hardware is configured. Set `PEBBLE_TARGETS_FILE` to a JSON file mapping target IDs to device settings. This legacy/raw UART example assumes a separately verified adapter with at least two persistent slots:

```json
{
  "ios": {"serial_port": "/dev/ttyACM0", "bond_capacity": 2, "slot": 0, "frame_png": "/captures/ios.png", "width": 390, "height": 844},
  "android": {"serial_port": "/dev/ttyACM0", "bond_capacity": 2, "slot": 1, "frame_png": "/captures/android.png", "width": 412, "height": 915}
}
```

Each target may set `transport` (`ch58x` by default, or `pebble_usb` with an explicit physical `channel`), `name`, `kind` (`mobile`, `desktop`, `browser`), `serial_port`, `baudrate` (default `115200`), optional `slot` for a shared UART, `frame_png`, `width`, and `height`. Paths in the file are resolved relative to its directory (`serial_port` is passed directly to pyserial). Targets can use a dedicated serial port without a slot. For a raw CH UART shared by targets, explicitly assign each a different slot. A `pebble_usb` port is shared by physical channels; the same slot number on different radios is valid. For a single iOS target, `PEBBLE_SERIAL_PORT`, `PEBBLE_SERIAL_BAUD`, and `PEBBLE_FRAME_PNG` supply defaults if not set in the file. The container needs access to the actual UART (`devices:` or `--device`) and the configuration and display paths inside it.

The UART only carries input; it does not capture or carry display data. Run an external capture pipeline for each real target (e.g. platform screen mirroring or an HDMI capture device), writing a complete PNG and atomically renaming it over `frame_png` within the same filesystem. Configure `width` and `height` to match the PNG. Unconfigured or unavailable real displays fail explicitly (`503` for HTTP; `1013` on WebSocket), rather than showing simulated frames. Input routes without a serial mapping also return `503`. UART writes are not device acknowledgements; successful responses report that the bridge sent the complete request, not that the target applied it.

For shared UARTs, use only the adapter's provisioned BLE slot numbers and keep the adapter's USB HID host disconnected: firmware prioritizes USB HID over BLE. `bond_capacity` accepts an integer from 1 to 256 and rejects unsupported selections before writing; raw legacy transports retain their existing 0–255 range when this field is omitted. The flashable CH582 target initially stores **one bond, slot 0**. A `pebble_usb` target therefore defaults to `bond_capacity:1`; use `transport:"pebble_usb",channel:1,slot:0` for its first radio, following the [USB configuration example](../../docs/usb-gateway.md). Set a larger capacity only for another radio firmware whose storage you have verified. Confirm pairing and reconnection before sending input. The firmware blocks input after an unoccupied selection; an explicit pairing request can recover only after its old-peer release/disconnect checks pass. Neither a host UART write nor the ESP's local drain ACK confirms radio selection or BLE reconnection. `start_pairing` opens the firmware pairing window for its first free slot, and `clear_pairings` clears every bond on that UART. Neither operation is limited to one target.

In serial mode, `type_text` maps printable US-layout ASCII, tab, and newline to USB HID key reports; make sure your controlled device uses a matching keyboard layout. `press_key` supports named keys such as `Enter` and chords like `Ctrl+Shift+A`. `move_relative` sends mouse movement only (no buttons or wheel); `tap_absolute` is a separate digitizer press/release.

Administrative and HID routes have no bearer-token remote access: the network peer must be loopback or in the explicit `PEBBLE_ADMIN_CLIENTS` IP/CIDR list. Host and browser Origin checks accept localhost, loopback, and the Compose service name `kvm-bridge` by default. A trusted reverse proxy may supply an additional comma-separated hostname list in `PEBBLE_ALLOWED_HOSTS` (no ports), and explicitly trusted browser origins in `PEBBLE_ALLOWED_ORIGINS` (scheme, hostname, and optional port). These are rebinding/Origin safeguards, not authentication or CORS. Keep the bridge local or protect it with an authenticated gateway.

### WebUI channel mapping

The simulator initially maps known targets onto the installed/enabled CH1–CHn slots and may reassign idle slots during roaming. Serial mode never assumes a physical channel from a target name or BLE slot. Add `channel` (`1`–`4`, unique) to entries in `PEBBLE_TARGETS_FILE` to make them available to the WebUI, for example:

```json
{
  "linux": {"channel": 3, "frame_png": "/captures/linux.png"},
  "web": {"channel": 4, "serial_port": "/dev/ttyUSB0", "direct_ch58x": true}
}
```

CH3 in this example is capture-only. CH4 submits HID v1 commands to an explicitly provisioned direct CH58x UART; verify this is the correct dedicated interface before enabling pairing. `direct_ch58x` is optional and opts the specified unshared UART into the channel pairing route. It cannot be used on a shared UART; the legacy `start_pairing` and `clear_pairings` tools retain their UART-wide scope. Do not use a Pebble A0 USB Serial/JTAG or factory console as a HID v1 device. Use the separate `transport: "pebble_usb"` configuration for the [ESP USB local-ACK gateway](../../docs/usb-gateway.md). It reports local GPIO intent and UART drain completion, retains `connected:null`, and keeps real BLE disconnect/roaming unavailable. The bridge does not flash either MCU.

### Operator tasks and privacy

The built-in deterministic demo planner operates on simulated displays only. To use a vision provider, explicitly set `PEBBLE_VLM_BASE_URL` (OpenAI-compatible `/v1` base URL), `PEBBLE_VLM_MODEL`, and `PEBBLE_VLM_API_KEY` (optional only for loopback providers). Non-loopback providers require HTTPS. In serial mode also set `PEBBLE_VLM_ALLOW_LIVE=1` only if you intend to allow the chosen provider to see target screenshots and propose HID actions. A task sends screenshots, its instruction, and previous actions to that provider. Do not use sensitive displays or tasks with a provider you do not trust. Live unattended operations are not verified; supervise the target and confirm outcomes independently. No provider is enabled by default.

One run at a time; manual mutations via the same bridge return `409` while it owns commands, including calls from legacy REST and HTTP MCP. A separate stdio process does not share that guard or state. Stop cannot undo a write. The browser's action trace is bounded and kept in memory; typed text is not included in the trace action row, but it may appear in the supplied task title or target screen.

Optional webhook agent examples run alongside the bridge. For example, set `PEBBLE_WEBHOOK_TOKEN`, then run `docker compose -f packages/bridge/compose.yaml -f packages/bridge/slot-examples/generic-mcp-agent.yml up --build` to start the token-gated example on loopback port 8031. External local MCP clients can connect directly to port 8030 without the example.

## Remember devices independently of radio count

The host registry defaults to **256 remembered devices**, with a configurable
limit (128 is supported). It stores names, dimensions and user preferences,
not cryptographic BLE keys. Hardware capacity is independent:

```sh
PEBBLE_HARDWARE_CHANNELS=2 PEBBLE_PAIRED_LIMIT=128 python -m bridge
```

This describes a two-radio assembly. Runtime `PATCH /api/product` can reduce
`active_limit` to one and restore it to two; it cannot enable CH3/CH4. The
physical assembly count must match firmware `CONFIG_PEBBLE_FITTED_CHANNELS`.
A full registry refuses another record instead of deleting a pairing. Lowering
its limit requires explicit forget operations. Disconnecting keeps its record;
forgetting requires disconnect and also revokes its companion token.

CLI mode persists state atomically to `$XDG_STATE_HOME/pebble/devices-mock.json`
or `devices-serial.json` (fallback `~/.local/state`; macOS uses
`~/Library/Application Support`, Windows `%LOCALAPPDATA%`). Separate mode files
keep demo policy out of real-device state. `PEBBLE_REGISTRY_FILE=/path/state.json`
overrides the path; `:memory:` explicitly disables persistence. Enrollment token
hashes live in the adjacent `.companions.json` file. Saved SKU identity must
match the configured physical count; use a separate state file per board.
The Compose example uses a persistent volume and private `172.29.90.0/24`
network with explicit admin peer allowance; adjust that subnet if it conflicts
with your LAN. Keep host port publication on loopback.

HTTP automatic roaming runs once per second, fills available enabled slots,
then visits waiting devices fairly using unpinned idle channels (default
30-second idle, 15-second dwell). It never evicts the focused device
implicitly. HID command batches and operator runs exclude reassignment. Manual
connect/select may replace an unpinned device immediately; explicit disconnect
suppresses automatic reconnection until a new manual connect or restart.

Registry, capacity, pinning and all mock transitions are executable. In serial
mode the same registry exposes `bond_state:unverified` and refuses physical
connection/roaming with `501` because A0 lacks an acknowledged BLE gateway.
The portable CH core can manage a 128/256-entry bond occupancy bitmap. The
initial flashable CH582 integration persists one bond per radio; expanding its
key storage requires separate target work. Host registry capacity does not
change either limit.

## Lightweight casting companions

Use [the standalone standard-library companion](../companion/) on each target.
Enroll it locally with `POST /api/devices/<id>/companion/enroll`, configure its
returned token and a locally chosen casting sender command, then enable
`auto_cast` on that record. Selection queues a finite `start_cast`; release
queues `stop_cast`. Manual start/stop is also available. A companion opens no
inbound listener and accepts no remote executable or argument list. Process
start is reported separately from receipt of real video frames.

For a real target with a custom ID, configure the same ID's capture path and
optional UART in `PEBBLE_TARGETS_FILE`; explicit configuration also enrolls the
ID if absent. For example:

```json
{
  "study-laptop": {
    "name": "Study laptop", "kind": "desktop", "channel": 1,
    "frame_png": "/captures/study-laptop.png", "width": 1280, "height": 720
  }
}
```

Explicit dimensions in this file override persisted dimensions, and the frame
reader is constructed with that same resolved size. Captures must atomically
replace a complete matching PNG. This capture-only example does not fabricate
an HID or BLE connection. For remote companion polling, allow the endpoint
hostname in `PEBBLE_COMPANION_ALLOWED_HOSTS` and use HTTPS via a trusted proxy;
only `/api/companions/<id>/poll` and `/ack` are exposed to that remote token.
The normal host/origin rules and peer restrictions still cover administration.
See the [complete API](API.md) for enrollment, lease, queue and ACK semantics.
