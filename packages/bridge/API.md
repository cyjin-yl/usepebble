# Pebble host API

The WebUI uses same-origin requests. To serve a built UI directly in bridge mock mode from the repository root: `PEBBLE_MODE=mock PEBBLE_WEB_DIST="$PWD/apps/web/dist" PYTHONPATH="$PWD/packages/bridge" python -m bridge`. Alternatively use a local reverse proxy or the Vite dev proxy. The bridge defaults to `127.0.0.1:8030`, restricts `Host` and browser `Origin`, and restricts administrative/HID clients to loopback or an explicit trusted peer allowlist. Only the companion mailbox has remote token authentication. Errors use FastAPI's `{"detail": ...}` format. Do not retry input or relay mutations automatically.

| Method and path | Contract |
| --- | --- |
| `GET /healthz` | `{ "ok": true, "mode": "mock" or "serial" }` is process health only. |
| `GET /api/channels` | `{ mode, active_channel, channels }`; `active_channel` is a host selection (`1`–`4` or `null`). Only installed channels appear; rows beyond the current active limit have `enabled:false`. Every row has `id` (integer `1`–`4`), `label` (`CH1`…`CH4`), `target_id`, `target_name`, `enabled`, `width`, `height`, `power_enabled`, `connected`, `capabilities`, and `reasons`. Unavailable fields are `null`; `capabilities` contains the booleans `switch`, `frame`, `hid`, `power`, `pair`, and `disconnect`; `reasons` maps unsupported capabilities to explanatory strings. Reasons distinguish an unconfigured transport from absent firmware support. |
| `POST /api/channels/{id}/switch` | Select the channel for the host viewport and, for a configured shared legacy UART, submit its slot-selection packet. Returns `{ ok, active_channel, effect }`. Selection is not a BLE connectivity claim. |
| `POST /api/channels/{id}/power` | `{ "enabled": boolean }`. A configured `pebble_usb` transport returns `{ok,channel_id,power_enabled,connected:null,gateway,effect:"local_power_changed"}` after local EN sequencing; profile denial is `403`, startup-not-ready is `409`, and a latched I/O fault or unavailable ACK is `503`. Unconfigured/raw-CH routes return `501`. A power-off operation must never be inferred from HID activity, a write, or a send failure. |
| `POST /api/channels/{id}/pair` | Submits a pairing-window request through an explicitly mapped dedicated direct CH58x UART or Pebble USB physical channel. Returns `{ ok, channel_id, effect }`; a serial write is not proof of pairing or a connection. A shared legacy UART does not qualify. USB gateway success reports `uart_drained`; BLE pairing remains unobserved. |
| `POST /api/channels/{id}/disconnect` | Returns `501` when unsupported. A0 provides no acknowledged host disconnect gateway; the bridge does not infer disconnect with slot selection, bond deletion, or a rail cut. |
| `GET /api/channels/{id}/frame`, `GET /api/active/frame` | Binary `image/png`, `Cache-Control: no-store`. A known channel without an available capture returns `503` rather than a placeholder. No active channel also returns `503`. |
| `WS /ws/channels/{id}` | Binary PNG, initially and when the frame changes. Connect to the known active channel and resubscribe if it changes. Missing capture closes with `1013`, invalid channel with `1008`. |
| `POST /api/channels/{id}/actions` | Same HID action objects as the legacy bridge: `tap_absolute`, `move_relative`, `type_text`, `press_key` only. Returns `{ ok, channel_id, action, effect }` and can include mock `state`. Mutations target the channel in the URL, never a moving active-channel pointer. |
| `GET /api/operator` | `{ run, events, history, vlm, limits }`. `run` is `null` or `{ id, mode, target, channel_id, title, status, step, total, detail, started_at, ended_at? }`. Status: `running`, `completed`, `limited`, `stopped`, or `failed`. `events` is bounded, ordered oldest first: `{ id, at, source, kind, message, target, channel_id, ... }`. `vlm` is `{ available, model }`; `limits` has `{ steps, seconds }`. |
| `POST /api/operator/runs` | Accepts `{ "mode": "demo" or "vlm", "channel_id": 1...4, "task": "..." }`; `202` plus operator state. `demo` operates only on mock screens. `vlm` requires explicit provider/model configuration and a non-empty task; it can send screenshots and task content to that provider. One bounded run at a time. |
| `POST /api/operator/stop` | Requests stop and returns operator state. A write already in flight cannot be undone. Manual switch/input during a run returns `409`. |
| `GET /api/recovery` | `{ source: "firmware_reference", esp32_s3, ch582f }`. Both objects have `telemetry_available: false` and `detail`. ESP32-S3 `partition_layout` is the reference layout, while `running_slot`, `selected_slot`, and `ota_state` are `null`. CH582F `application_slots: 1` and `update_direction: "one_way_uart"` describe the reference core; `write_protection_verified` is `null`. No OTA, flashing, or recovery mutation is exposed here. |

Capabilities describe configuration, not device liveness. `frame` can be configured while the capture file is missing; `hid` can be configured while the UART is absent. `connected` stays `null` on A0, including through USB local ACKs. `power_enabled` is `null` without an online nonfaulted USB gateway; otherwise it reflects that channel's local EN latch intent. A gateway row includes the [gateway status object](../../docs/usb-gateway.md), and its control capabilities also reflect fresh availability, profile limits and startup guard. Successful mutations label their effect `simulated` (mock only), `host_selection` (bridge state only), `uart_submitted` (complete host UART write), `uart_drained` (ESP waited through its UART stop bit and parked TX), or `local_power_changed` (ESP completed local EN sequencing). None proves BLE delivery or connection. A manually configured legacy direct UART is **not** the A0 ESP32-S3 host interface, and physical channels 1–4 are **not** BLE bond IDs 0–255. The initial four-radio mock mapping is CH1→iOS, CH2→Android, CH3→Linux, CH4→Web; it changes as devices are registered and roam; real channel-to-target mappings are explicitly configured. The legacy `/api/targets`, `/ws/frames/{target}`, and MCP routes remain compatible.

## Devices, capacity and automatic roaming

Device records are persistent host identities, not evidence of BLE pairing. IDs
match `[A-Za-z0-9][A-Za-z0-9_.-]{0,63}` and survive channel reassignment. The
`bond_state` field is `simulated` in mock mode and `unverified` in serial mode;
no API reads a radio's keys or fabricates a verified bond count.

Local target configuration can set `bond_capacity` (integer 1–256). The
`pebble_usb` default is **1**, matching the initial CH582 target's sole slot 0;
the legacy raw `ch58x` default retains its previous 0–255 range. A supplied
`slot` must fit that local profile, and an unsupported runtime `select_slot`
returns `422` before writing the UART. Explicit larger capacities describe a
separately verified radio firmware; an ESP drain ACK never verifies that the
radio accepted a slot or persisted its keys. This limit is independent of
`PEBBLE_PAIRED_LIMIT`, which counts host records.

| Route | Request / result |
| --- | --- |
| `GET /api/devices` | `{mode, active_device, devices, capacity, roaming, capabilities, events}`. Each device contains `id`, `name`, `kind`, `width`, `height`, `pinned`, `auto_connect`, `auto_cast`, `bond_state`, `source: "host_registry"`, `connected` (`boolean` in mock, `null` without telemetry), `channel` and `companion`. |
| `POST /api/devices` | `{id,name,kind?,width?,height?,pinned?,auto_connect?,auto_cast?}`; `201`, `{ok,device,effect:"registry_saved"}`. Kind is `mobile`, `desktop`, or `browser`. Defaults: desktop, 1024×640, unpinned, auto-connect on, automatic casting off. Duplicate ID or full registry: `409`. |
| `PATCH /api/devices/{id}` | Any of `{name,pinned,auto_connect,auto_cast}`. Persists user policy. |
| `DELETE /api/devices/{id}` | Requires an explicitly disconnected device. Revokes its companion token and removes the host record. It does not erase keys on a radio. |
| `POST /api/devices/{id}/connect` | Mock allocation; `{ok,device_id,channel,active_channel,effect:"simulated"}`. Uses a free enabled channel, otherwise an unpinned least-recently-used channel. Explicit connect does not focus the device. |
| `POST /api/devices/{id}/select` | Connects if needed and focuses the device. Queues casting only when this record's `auto_cast` is enabled and its companion is online/capable. |
| `POST /api/devices/{id}/disconnect` | Mock release. Suppresses automatic reconnection until an explicit connect/select or a bridge restart. Keeps the remembered record. |
| `GET /api/product` | `{paired_limit,paired_count,hardware_channels,active_limit,connected_count,record_kind,verified_ble_bonds}`. `paired_count` counts host records; `verified_ble_bonds` is `null`. |
| `PATCH /api/product` | `{active_limit?,paired_limit?}`. Installed count is immutable from HTTP. Limit range is 1–4 within the installed count; registry limit 1–4096, default 256. Cannot lower the registry limit below its count or remove pinned channel allocations. |
| `GET /api/roaming` | `{enabled,idle_seconds,min_dwell_seconds,available,reason}`. Defaults: enabled, 30 seconds idle, 15 seconds minimum dwell. |
| `PATCH /api/roaming` | Any subset of `{enabled,idle_seconds,min_dwell_seconds}`. Numeric durations are finite seconds in `[1,86400]`. |
| `POST /api/roaming/tick` | One scheduler step, also run once per second by the HTTP server. Returns `{ok,changed,...}`; unchanged reasons include `disabled`, `input_busy`, `operator_active`, `no_waiting_devices`, and `no_idle_channel`. |

The automatic scheduler considers `auto_connect` devices in least-recently
visited order. It uses free slots first, then unpinned idle slots outside the
dwell window; it never automatically replaces the focused device. Registering
more targets does not increase simultaneous capacity. Input batches and
transitions share one lock; operator runs pause roaming. Explicit manual
connection may replace an unpinned focused device and clears its focus if no
new focus was requested. A failed transition never commits the new assignment.
The in-process constructor is ephemeral for tests; CLI state is durable by
default as described in the bridge README.

Serial mode exposes and persists the registry/policy but returns `501` for
connect, disconnect and roaming: the A0 board has no acknowledged BLE gateway.
Existing configured UART input and real PNG capture still work. Host IDs are
not radio bond IDs and keys cannot be migrated between radio identities by
changing an allocation.

## Authenticated companion mailbox

Administration remains restricted to loopback peers or explicitly configured
`PEBBLE_ADMIN_CLIENTS` IPs/CIDRs. `PEBBLE_COMPANION_ALLOWED_HOSTS` permits named
LAN hostnames only on the two authenticated companion routes. Those routes
reject browser `Origin` headers. Put a trusted TLS terminator in front of a
remote listener; do not forward administrative routes. The companion uses
HTTPS remotely by default and has an explicit isolated-LAN HTTP option.

| Route | Contract |
| --- | --- |
| `POST /api/devices/{id}/companion/enroll` | Local administration; returns `201`, `{device_id,token,effect:"enrolled",replaces_previous_token:true}`. Shows a fresh 256-bit token once and invalidates the previous token. Only its SHA-256 hash is persisted. |
| `DELETE /api/devices/{id}/companion/enroll` | Revokes this device's token, mailbox and reported session. |
| `POST /api/devices/{id}/cast` | Local administration; `{action:"start"\|"stop"}`. Returns `{ok,command:{id,action:"start_cast"\|"stop_cast"},effect:"queued"}`. `503` if a requested start has no enrolled online casting companion. This is a queued request, not video confirmation. |
| `POST /api/companions/{id}/poll` | `Authorization: Bearer <per-device token>`. Body `{instance_id,capabilities:{casting,platform},session:{state:"idle"\|"running"\|"error",request_id?,detail?}}`; response `{command:null\|{id,action},poll_after:5}`. |
| `POST /api/companions/{id}/ack` | Same token; `{instance_id,command_id,state:"running"\|"stopped"\|"failed",detail?}`. The instance must hold the current poll lease. `409` on a stale instance/command; last-completed duplicate acknowledgements succeed idempotently. |

`devices[].companion` has `enrolled`, `online`, `capabilities`, `session`,
`last_seen` (wall-clock epoch seconds) and `pending`. Online leases and command
expiry use monotonic time. A token authenticates only its own device's mailbox;
it cannot enumerate devices or issue HID commands. Only one instance holds a
device token at a time, with a 20-second poll lease. An unexecuted start expires
after 20 seconds; a stop replaces it and waits for delivery. There is one
pending desired-state command per device, not an unbounded work queue. A
running state means the companion reports a locally started sender process;
receiving real frames is verified independently through the configured PNG
capture path. Command bodies contain no executable, arguments or arbitrary URL.
The companion launches only its locally configured argv without a shell.

A first online poll of an already-focused `auto_cast` device can queue its
first start. An explicit stop or error is not automatically retried by later
polls; a new selection or explicit start is required. See the
[lightweight companion](../companion/) for platform installation, permissions,
lease cleanup and sender configuration.

### Bind channel requests to the viewed device

The WebUI streams the stable `/ws/frames/{target_id}` route and sends
`X-Pebble-Target: <target_id>` on channel HID, switch, pairing and operator-run
requests. The bridge validates that identity while holding the same lock as
channel allocation and operator ownership. A reused channel returns `409`
before any input, UART submission, task, or trace event. Older clients may omit
the header, but should adopt it whenever their channel view can become stale.
The channel-number WebSocket remains available for explicit channel monitoring.
