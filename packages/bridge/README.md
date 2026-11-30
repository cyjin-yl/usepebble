# Pebble host bridge

From the repository root, with Python 3.11 or newer:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e packages/bridge
python -m bridge
```

The bridge listens on `127.0.0.1:8030` by default. Keep it on loopback (including the WebUI proxy); the bridge has no remote authentication. Run one bridge process per UART: active selection, task ownership and trace are process-local. The package's Dockerfile binds inside the container; `docker compose -f packages/bridge/compose.yaml up --build` publishes the bridge port on host loopback only.

After building `apps/web`, serve its production assets and the API on the same local origin with `AIRKVM_WEB_DIST="$PWD/apps/web/dist" python -m bridge` from the repository root. Without `AIRKVM_WEB_DIST`, use the Vite dev proxy or another loopback reverse proxy.

The [Pebble WebUI API](API.md) adds CH1–CH4 discovery, explicit transport capabilities, live PNG inputs where configured, HID commands, a task runner, action trace and firmware reference metadata. The [receiver guide](receivers/README.md) documents optional screen capture. The new routes coexist with the legacy API and MCP clients below.

## Legacy bridge API and MCP

- `GET /healthz` checks that the bridge process is responding.
- `GET /api/targets` returns `{ "targets": [{"id", "name", "kind", "width", "height"}], "active_target": "ios" }`. Target IDs are `ios`, `android`, `linux`, `web`; use the reported dimensions for aspect ratio, not for HID coordinate calculations.
- `GET /api/targets/{id}/frame` returns a PNG. `WS /ws/frames/{id}` sends an initial binary PNG and sends another only when the frame changes. It is a target-specific stream, not an active-target stream.
- `POST /api/targets/{id}/switch` returns `{ "ok": true, "active_target": id }`. `POST /api/targets/{id}/actions` accepts the actions below and returns `{ "ok": true, "target_id": id, "action": action }`. An action applies only to the named target; it does not change the API's active target. For touch, send `Math.round(fraction * 32767)` after clamping each fraction to `[0,1]`.
- Actions: `{ "action": "tap_absolute", "x": 0, "y": 0 }`, `{ "action": "move_relative", "dx": 1, "dy": -1 }`, `{ "action": "type_text", "text": "Hello" }`, `{ "action": "press_key", "key": "Enter" }`, `{ "action": "start_pairing" }`, `{ "action": "clear_pairings" }`, `{ "action": "select_slot", "slot": 0 }`.
- Streamable HTTP MCP: `/mcp`; legacy SSE: `/sse` with its SDK-advertised `/messages/` POST endpoint. Both use the official MCP Python SDK and share target state with REST and WebSockets. Run `python -m bridge --stdio` to launch a separate, standalone MCP bridge subprocess with the same tools and environment configuration. It does not connect to a running HTTP bridge or share its state. Do not run stdio and HTTP against the same UART concurrently; use the HTTP MCP endpoint to share the running bridge.
- MCP tools are `list_targets()`, `switch_target(target_id)`, `capture_frame(target_id)` (PNG image content), `tap_absolute(target_id,x,y)`, `move_relative(target_id,dx,dy)`, `type_text(target_id,text)`, `press_key(target_id,key)`, `start_pairing(target_id)`, `clear_pairings(target_id)`, and `select_slot(target_id,slot)`.
- In mock mode actions also return `state` with `screen`, `text`, `focused`, and `action_count` (and `history` for the Linux terminal). Demo taps use `(7200, 9400)` for iOS Notes and Android Keep, `(16000, 15800)` for the Linux terminal, and `(17100, 16500)` for the Web Explore page. In the simulated terminal, type `help`, `pwd`, `echo some text`, or `clear` and press `Enter`. The terminal never invokes a shell or executes real commands.

## Device configuration

`AIRKVM_MODE=auto` (default) uses mock mode if there is no `AIRKVM_TARGETS_FILE`, `AIRKVM_SERIAL_PORT`, or `AIRKVM_FRAME_PNG`; otherwise it uses serial mode. `AIRKVM_MODE=mock` forces four simulated displays and never opens a serial port. `AIRKVM_MODE=serial` forces real mode even if no hardware is configured. Set `AIRKVM_TARGETS_FILE` to a JSON file mapping target IDs to device settings. For example:

```json
{
  "ios": {"serial_port": "/dev/ttyACM0", "slot": 0, "frame_png": "/captures/ios.png", "width": 390, "height": 844},
  "android": {"serial_port": "/dev/ttyACM0", "slot": 1, "frame_png": "/captures/android.png", "width": 412, "height": 915}
}
```

Each target may set `serial_port`, `baudrate` (default `115200`), optional `slot` for a shared UART, `frame_png`, `width`, and `height`. Paths in the file are resolved relative to its directory (`serial_port` is passed directly to pyserial). Targets can use a dedicated serial port without a slot. If targets share a port, explicitly assign each a different slot. For a single iOS target, `AIRKVM_SERIAL_PORT`, `AIRKVM_SERIAL_BAUD`, and `AIRKVM_FRAME_PNG` supply defaults if not set in the file. The container needs access to the actual UART (`devices:` or `--device`) and the configuration and display paths inside it.

The UART only carries input; it does not capture or carry display data. Run an external capture pipeline for each real target (e.g. platform screen mirroring or an HDMI capture device), writing a complete PNG and atomically renaming it over `frame_png` within the same filesystem. Configure `width` and `height` to match the PNG. Unconfigured or unavailable real displays fail explicitly (`503` for HTTP; `1013` on WebSocket), rather than showing simulated frames. Input routes without a serial mapping also return `503`. UART writes are not device acknowledgements; successful responses report that the bridge sent the complete request, not that the target applied it.

For shared UARTs, use the provisioned BLE slot numbers (`0`–`3`), and keep the adapter's USB HID host disconnected: firmware prioritizes USB HID over BLE. Confirm pairing and reconnection before sending input. The current firmware clears the previous BLE selection when asked to use an unbonded slot. The UART does not acknowledge that decision or BLE reconnection; check the actual target before typing. `start_pairing` opens the firmware pairing window for its first free slot, and `clear_pairings` clears every bond on that UART. Neither operation is limited to one target.

In serial mode, `type_text` maps printable US-layout ASCII, tab, and newline to USB HID key reports; make sure your controlled device uses a matching keyboard layout. `press_key` supports named keys such as `Enter` and chords like `Ctrl+Shift+A`. `move_relative` sends mouse movement only (no buttons or wheel); `tap_absolute` is a separate digitizer press/release.

The bridge is unauthenticated. Host and browser Origin checks accept localhost, loopback, and the Compose service name `kvm-bridge` by default. A trusted reverse proxy may supply an additional comma-separated hostname list in `AIRKVM_ALLOWED_HOSTS` (no ports), and explicitly trusted browser origins in `AIRKVM_ALLOWED_ORIGINS` (scheme, hostname, and optional port). These are rebinding/Origin safeguards, not authentication or CORS. Keep the bridge local or protect it with an authenticated gateway.

### WebUI channel mapping

The simulator labels its four known targets CH1–CH4. Serial mode never assumes a physical channel from a target name or BLE slot. Add `channel` (`1`–`4`, unique) to entries in `AIRKVM_TARGETS_FILE` to make them available to the WebUI, for example:

```json
{
  "linux": {"channel": 3, "frame_png": "/captures/linux.png"},
  "web": {"channel": 4, "serial_port": "/dev/ttyUSB0", "direct_ch58x": true}
}
```

CH3 in this example is capture-only. CH4 submits HID v1 commands to an explicitly provisioned direct CH58x UART; verify this is the correct dedicated interface before enabling pairing. `direct_ch58x` is optional and opts the specified unshared UART into the channel pairing route. It cannot be used on a shared UART; the legacy `start_pairing` and `clear_pairings` tools retain their UART-wide scope. Do not use a Pebble A0 USB Serial/JTAG or factory console as a HID v1 device. No ESP32-S3 radio control gateway ships in the current firmware. The bridge does not report radio rail or BLE connection telemetry, disconnect a peer, or flash either MCU.

### Operator tasks and privacy

The built-in deterministic demo planner operates on simulated displays only. To use a vision provider, explicitly set `AIRKVM_VLM_BASE_URL` (OpenAI-compatible `/v1` base URL), `AIRKVM_VLM_MODEL`, and `AIRKVM_VLM_API_KEY` (optional only for loopback providers). Non-loopback providers require HTTPS. In serial mode also set `AIRKVM_VLM_ALLOW_LIVE=1` only if you intend to allow the chosen provider to see target screenshots and propose HID actions. A task sends screenshots, its instruction, and previous actions to that provider. Do not use sensitive displays or tasks with a provider you do not trust. Live unattended operations are not verified; supervise the target and confirm outcomes independently. No provider is enabled by default.

One run at a time; manual mutations via the same bridge return `409` while it owns commands, including calls from legacy REST and HTTP MCP. A separate stdio process does not share that guard or state. Stop cannot undo a write. The browser's action trace is bounded and kept in memory; typed text is not included in the trace action row, but it may appear in the supplied task title or target screen.

Optional webhook agent examples run alongside the bridge. For example, set `AIRKVM_WEBHOOK_TOKEN`, then run `docker compose -f packages/bridge/compose.yaml -f packages/bridge/slot-examples/generic-mcp-agent.yml up --build` to start the token-gated example on loopback port 8031. External local MCP clients can connect directly to port 8030 without the example.
