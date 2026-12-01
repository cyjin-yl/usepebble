# Lightweight device companion and on-demand casting

The companion is a single Python 3.11+ process with no mandatory third-party packages, inbound socket, browser engine or resident video decoder. At its default settings it sends one authenticated HTTP request every five seconds while idle. It starts the locally configured capture program only when the bridge requests casting. The optional WebRTC sender imports its video libraries in that child process, so idle clients do not pay that cost.

## Local setup

1. Install the client on the device whose screen is being shared. For the optional WebRTC sender, install the `webrtc` extra in the same environment:

   ```sh
   python3 -m venv ~/.local/share/pebble/venv
   ~/.local/share/pebble/venv/bin/python -m pip install './packages/companion[webrtc]'
   mkdir -p ~/.config/pebble
   ```

2. Register that device in the bridge's device library. On the bridge host, enroll a companion for the **same device ID**:

   ```sh
   curl --fail-with-body -X POST http://127.0.0.1:8030/api/devices/linux/companion/enroll
   ```

   Enrollment returns `201` and a one-time bearer token. Transfer its `token` value through a trusted local channel into `~/.config/pebble/control-token.txt` on the target, with mode `0600` on POSIX systems. Enrollment replaces the old token; the bridge persists only a hash when its registry storage is configured. Each device has a separate token. Do not put the token in a command line, URL, repository or startup template.

3. Copy [the example configuration](../packages/companion/examples/companion.json) to `~/.config/pebble/companion.json`. Replace the hostnames, device ID, absolute Python executable, local screen source, dimensions and token paths. The sample is an X11 setup, not a universal platform preset. `token_file`, `state_file` and `ca_file` are resolved relative to the configuration file. Arguments inside `cast_argv` are literal; no shell, interpolation or remote arguments are added. Use absolute paths for the executable and files consumed by it. The configured program must stay in the foreground for the whole capture session and accept termination.

4. Validate, then start:

   ```sh
   ~/.local/share/pebble/venv/bin/python -m pebble_companion \
     --config ~/.config/pebble/companion.json --check
   ~/.local/share/pebble/venv/bin/python -m pebble_companion \
     --config ~/.config/pebble/companion.json
   ```

   `--check` checks local syntax, paths, token permissions and state. It neither contacts the bridge nor starts capture. A single-instance file lock prevents two launchers from sharing the same state path.

5. Once the device library shows the companion online, choose **Start casting**, or enable that device's `auto_cast` policy and select it. The default is off. The bridge's local API equivalents are:

   ```sh
   curl --fail-with-body -X POST http://127.0.0.1:8030/api/devices/linux/cast \
     -H 'Content-Type: application/json' -d '{"action":"start"}'
   curl --fail-with-body -X POST http://127.0.0.1:8030/api/devices/linux/cast \
     -H 'Content-Type: application/json' -d '{"action":"stop"}'
   ```

A `running` companion response means its configured process started. It does **not** prove OS capture permission, receiver negotiation, video freshness or BLE connectivity. The receiver's PNG stream is the media evidence. If capture exits or a lease expires, the companion requires a fresh start command; it does not relaunch the same request repeatedly.

## Host networking

The bridge keeps administrative device and cast routes local. For companion access from another machine, configure `PEBBLE_COMPANION_ALLOWED_HOSTS` with the exact hostnames used by the clients and bind the bridge to the intended interface. Only the authenticated `/api/companions/{device_id}/poll` and `/ack` mailboxes are exposed by that exception. Browser `Origin` headers are rejected on these mailbox routes. Other routes still require a loopback client.

Use a verified HTTPS endpoint and a trusted certificate, optionally setting the client's `ca_file` for a private CA. A reverse proxy must expose **only** the companion poll/ack routes; do not forward the entire API from a network listener into a loopback backend. The client rejects plaintext HTTP outside loopback unless the owner explicitly sets `allow_insecure_http: true` for a separately trusted private link. Proxy environment variables are ignored and redirects are rejected, so the bearer token is not forwarded elsewhere by an HTTP redirect. The optional video receiver has its own token and transport configuration; a companion token grants no access to another device or to arbitrary host commands.

Revoke the device on the bridge host with:

```sh
curl --fail-with-body -X DELETE http://127.0.0.1:8030/api/devices/linux/companion/enroll
```

After revocation a running client loses authenticated heartbeats and stops its capture on the local offline timeout. Stop casting first when immediate termination is wanted.

## The optional WebRTC sender

`pebble_companion.webrtc_sender` speaks the existing [receiver's SDP protocol](../packages/bridge/receivers/README.md#webrtc-receiver): one sending video track, no audio, no data channel, complete ICE gathering before the offer, and no public STUN/TURN. The receiver publishes complete PNG files for the configured target. Configure a reachable UDP path as well as the HTTPS signaling endpoint. Match aspect ratios and the bridge's configured frame dimensions.

Bind the received PNG to the **same stable device ID** in the bridge's real-mode `PEBBLE_TARGETS_FILE`. IDs need not use one of the four demonstration names. For example:

```json
{
  "study-laptop": {
    "name": "Study laptop", "kind": "desktop", "channel": 1,
    "frame_png": "/captures/study-laptop.png", "width": 1280, "height": 720
  }
}
```

An explicit local configuration also enrolls a missing device ID in the registry. Start the bridge with `PEBBLE_MODE=serial` and this targets file, run the receiver with `--target study-laptop --width 1280 --height 720`, and enroll/configure the companion as `study-laptop`. This example is capture-only; it does not configure a UART or claim a BLE connection. Select the mapped channel to view it. Keep a consistent `PEBBLE_REGISTRY_FILE` when restarting the bridge so its enrollment token hash and device preferences remain available. Adding a companion alone does not create a PNG receiver or bind its output to the viewer.

The sender accepts a local input supported by the installed PyAV/FFmpeg build. A Linux X11 example is:

```sh
~/.local/share/pebble/venv/bin/python -m pebble_companion.webrtc_sender \
  --offer-url https://PEBBLE-HOST:8040/offer \
  --source :0.0 --format x11grab \
  --option video_size=1920x1080 --option framerate=10 \
  --token-file ~/.config/pebble/receiver-token.txt
```

The existing receiver speaks HTTP itself; the HTTPS URL above assumes a TLS terminator exposing its `/offer` route. For a same-host smoke test use a loopback HTTP URL. `--allow-insecure-http` is an explicit private-link option for the video sender as well. This is separate from the same-named field in the resident client's configuration.

A valid local file can also be sent with `--source /absolute/path/demo.mkv --loop-file`. This is useful to prove signaling, codecs and reception before enabling desktop capture. Capture inputs such as `x11grab`, `avfoundation` and `gdigrab` depend on which device demuxers the installed PyAV build contains; an unsupported source fails visibly. A file test does not prove that the operating system will allow screen capture.

## Platform startup and capture boundaries

| Platform | Resident startup | Capture behavior |
| --- | --- | --- |
| Linux X11 | [systemd user unit](../packages/companion/autostart/pebble-companion.service), in the signed-in graphical session | Optional X11 sender when the local PyAV build supports it; the user service needs the same `DISPLAY`/`XAUTHORITY` environment as the desktop. |
| Linux Wayland | Same resident client and user unit | Bundled ScreenCast portal/PipeWire sender, with desktop source selection and consent; see below. Actual compositor/driver compatibility still needs a graphical-session check. |
| macOS | [LaunchAgent template](../packages/companion/autostart/dev.usepebble.companion.plist) | Set up an OS-approved screen sender and grant Screen Recording permission. Source selection and permission prompts are local. |
| Windows | [interactive logon scheduled task](../packages/companion/autostart/install-windows.ps1) | Configure a foreground sender in the logged-in user's session. Session 0 services, a locked desktop and protected content are not assumed capturable. |
| Android / Termux | Run the same Python client in Termux; optional Termux:Boot foreground startup below | The polling client is usable, but no native Android screen sender is bundled. A configured sender must obey the platform's screen-capture permission and foreground-service requirements. |
| iOS/iPadOS | No general-purpose always-running Python background client provided | Use the host's existing AirPlay receiver and the system mirroring controls; unattended background capture is not implemented. |

Linux install, after paths are configured:

```sh
mkdir -p ~/.config/systemd/user
cp packages/companion/autostart/pebble-companion.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now pebble-companion.service
```

### Wayland portal sender

Install `./packages/companion[wayland]` plus your distribution's GStreamer
tools, PipeWire source plugin and the base video conversion/scaling/rate
plugins. The graphical session must run PipeWire and an xdg-desktop-portal
backend for its compositor. Configure this foreground sender in `cast_argv`:

```sh
~/.local/share/pebble/venv/bin/python -m pebble_companion.wayland \
  --offer-url https://PEBBLE-HOST:8040/offer \
  --token-file ~/.config/pebble/receiver-token.txt \
  --width 1280 --height 720 --fps 10 \
  --restore-token-file ~/.config/pebble/wayland-restore-token
```

The desktop presents its own monitor/window selection and permission dialog.
An optional restore-token file requests persistent permission; the compositor
can refuse or revoke it. Each successful restoration atomically replaces the
single-use token with the new one at mode `0600`. Omit the option to avoid
requesting persistence. Remote commands cannot select a monitor, inject a
pipeline, or suppress desktop consent.

The sender subscribes to portal responses before sending requests, obtains a
Unix descriptor for the granted PipeWire connection, and passes only that
descriptor to GStreamer. Portal v6 object serials take precedence over reusable
node IDs. Output uses a fixed frame size/rate and the existing authenticated
WebRTC offer path; stopping the sender closes the portal session, descriptor
and capture process. Denial, timeout, compositor closure and capture EOF stop
the session. The resident polling process still imports none of the video or
D-Bus dependencies.

The selected output dimensions should have the same aspect ratio as the screen
and the bridge target configuration. GStreamer adds borders if the aspect
ratios differ; absolute HID pointer coordinates then need a matching viewport
mapping. Choose matching dimensions for input-control sessions.

Protocol sources: the official [ScreenCast interface](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.ScreenCast.html),
[request lifecycle](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.Request.html),
[D-Bus descriptor transport](https://python-dbus-next.readthedocs.io/en/latest/low-level-interface/message.html)
and [PipeWire GStreamer source](https://github.com/PipeWire/pipewire/blob/master/src/gst/gstpipewiresrc.c).

Linux CI exercises the actual D-Bus wire protocol on a private daemon, including
response-before-method-return ordering, descriptor transfer, token rotation,
denial, timeout and closure. A real child-process fixture exercises raw frame
assembly and cleanup. These tests do not claim to capture a real compositor or
verify desktop permissions on the user's machine.

The unit ties lifetime to the graphical session and uses `KillMode=control-group` for capture-child cleanup. It does not enable lingering or start a capture service before login. See the official [systemd service](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html) and [kill policy](https://www.freedesktop.org/software/systemd/man/latest/systemd.kill.html) documentation.

For macOS, replace both `/Users/USER` paths in the plist, copy it into `~/Library/LaunchAgents/`, then load it in the current GUI session with `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/dev.usepebble.companion.plist`. Keep the actual configured sender in the foreground. The template follows Apple's [LaunchAgent/process-group options](https://github.com/apple-oss-distributions/launchd/blob/main/man/launchd.plist.5).

For Windows, run the supplied script as the signed-in user with the absolute virtual-environment Python and configuration paths. It creates a limited, interactive logon task using [ScheduledTasks principals](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtaskprincipal). It does not request Administrator privileges or a stored password. Protect the token file with the current user's Windows ACL; POSIX mode checking does not apply there.

For Termux, install Python, install the package and use the same configuration with Termux-local paths. If Termux:Boot is installed and enabled, a script in `~/.termux/boot/` can `exec python -m pebble_companion --config /absolute/termux/path/companion.json`. This starts the control client only. Android background scheduling can stop it, and a capture app needs the OS's foreground capture lifecycle and consent. [Android's MediaProjection documentation](https://developer.android.com/media/grow/media-projection) describes per-session permission and resource release; this client does not bypass those requirements.

## Lifecycle and protocol limits

The control protocol carries only `start_cast` or `stop_cast` and an opaque command ID. A local configuration selects a fixed executable and fixed argument list. The client persists the last 256 command receipts atomically with private file permissions; retries and restarts within that history cannot launch the same request twice. The bridge retains a single desired-state command per device, expires an undelivered start after 20 seconds and prevents two live companion instances from sharing a device token.

Defaults are a five-second poll, a five-second request timeout, a 30-second no-heartbeat lease, a one-hour maximum cast duration and a ten-second minimum interval between launches. Network failures back off to about 30 seconds. Running capture shortens that wait so the local lease/duration is checked on time; an already-running HTTP request can add up to its configured timeout. Stopping the client terminates its owned sender process group on POSIX, and uses process-group interruption plus an owned-tree termination fallback on Windows. Foreground programs must not detach or daemonize. The systemd template provides additional group cleanup if the client is killed abruptly; macOS/Windows startup and capture behavior still need platform testing.

## Verification

From the monorepo root:

```sh
python -m pip install -r requirements-dev.txt -e 'packages/companion[webrtc]'
python -m pytest tests/test_companion.py -q
```

The tests cover literal argument execution, duplicate and lost-ACK delivery, restart handling, single-instance locking, local token permissions, redirect rejection, rate and runtime limits, actual bridge-to-client start/stop of a child, and optional real WebRTC negotiation into the existing receiver with changing PNG output. The WebRTC fixture fixes address discovery to loopback to remain independent of host interface permissions; ICE, DTLS, RTP, video decoding and PNG publication still run. It uses a generated video file. Wayland portal protocol tests are separate from graphical-session capture; real compositor behavior, wireless performance, Windows/macOS autostart and physical Android/iOS behavior remain unverified.
