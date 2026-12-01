# Pebble companion

A Python 3.11+ resident client with **zero mandatory third-party dependencies**. It makes one authenticated outbound poll every five seconds while idle. Capture libraries and encoders are loaded only by a separately started sender process.

Install and configure using the [companion guide](../../docs/companion.md). The bridge can request only `start_cast` and `stop_cast`; the device owner chooses the executable and every argument locally. `running` reports a child process, not proof that video arrived at the host.

```sh
python -m pip install ./packages/companion
python -m pebble_companion --config /path/to/companion.json --check
python -m pebble_companion --config /path/to/companion.json
```

An optional `webrtc` extra supplies a sender compatible with the monorepo's existing PNG receiver. There is no always-running browser, UI framework, WebRTC stack or inbound listener in the resident client.
