# Pebble architecture

Pebble separates the **host software** (screen capture, device registry, input routing and automation) from the **A0 input-relay board**. A target's screen never passes through the PCB or UART. The [local demo](../README.md#run-the-local-demo) starts with four virtual targets and supports adding remembered targets independently of connection capacity; it does not open a serial port or require a vision provider.

```mermaid
flowchart TD
    Viewer[Web viewer] <-->|HTTP and WebSocket| Bridge[Host bridge]
    Client[Local MCP client] <-->|MCP| Bridge
    Bridge <-->|Mock mode| Mock[Four simulated targets]
    Targets[Real targets] -->|Screen mirroring or capture| Capture[External receiver]
    Capture -->|PNG frames| Bridge
    Bridge -->|Configured legacy direct UART| Direct[External CH58x adapter]
    Direct -->|BLE HID| Targets
    Bridge <-->|USB local acknowledgement protocol| ESP[A0 ESP32-S3]
    ESP -->|One UART routed to four TX-only lines| Radios[Four independent CH582F radios]
    Radios -->|BLE HID design| Targets
```

## Host API and display path

The following identities are distinct and must remain distinct across restarts and handoffs:

| Identity | Lifetime and meaning |
| --- | --- |
| Device ID | Stable key in the host library, default capacity 256. Name, pinning, roaming and casting preferences persist with the registry. |
| BLE bond slot | Radio-local bond/key record. The actual CH582F target persists one bond at slot 0; 128/256 indices belong to the portable-core tests. A host registry entry contains no key material and does not establish a bond. |
| Physical channel | One fitted CH582F power/serial branch, bounded by the one-to-four SKU and active connection budget. |
| Connection assignment | Transient association of a channel with a connected device. Mock mode executes it; A0 cannot acknowledge this operation yet. |
| Input focus | Selected target protected from automatic eviction. Changing it invalidates the WebUI frame and input-capture binding. |

Roaming uses the same command lock as HID writes and operator ownership. It chooses the least recently visited waiting eligible device and only reclaims an idle, sufficiently settled, unpinned, unfocused connection. Manual selection is explicit and can reclaim an unpinned channel sooner. The whole HID press/release batch completes before a reassignment. Lowering the active budget preserves all remembered records and rejects removal of pinned connections. Physical bond keys are local to a radio identity; a future hardware adapter must prove the requested peer is bonded to that particular radio and acknowledge detach/reconnect before committing an assignment. Host records cannot be moved between radios as if they were interchangeable BLE keys.

The [resident companion](companion.md) connects outbound to a per-device authenticated mailbox. Selection may request a fixed local capture process if `auto_cast` is enabled. Command IDs, acknowledgements, a heartbeat lease and a bounded local receipt journal prevent repeat delivery from repeatedly starting capture. Media uses a separate receiver path; a process-start acknowledgement is distinct from a fresh received frame.

- [`apps/web/`](../apps/web/) uses the [bridge HTTP and WebSocket API](../packages/bridge/API.md) on the same origin. The bridge owns target mapping, active viewport selection, task ownership and action trace. The HTTP MCP endpoint shares this state; an independently launched stdio bridge does not. Run only one process per physical UART.
- Real display capture requires a configured [external receiver](../packages/bridge/receivers/README.md) writing complete PNGs; a missing real capture is reported unavailable, not replaced with a mock image. Keep the host API and viewer local. An optional vision provider must be explicitly configured and can receive screenshots and instructions; see the [bridge privacy notes](../packages/bridge/README.md#operator-tasks-and-privacy).
- Channel selection is bounded by the fitted radio count and active budget. Explicitly mapped direct UARTs return `uart_submitted`. The A0 USB gateway returns `uart_drained` only after the ESP completes UART drain and TX parking, and `local_power_changed` after its local switch sequence. These states do not confirm Bluetooth reception. Unsupported BLE disconnect and real roaming remain unavailable. The recovery UI exposes firmware reference information, not OTA-slot telemetry or flashing.

## A0 board and firmware boundary

The [A0 PCB](../hardware/pcb/README.md) routes one ESP32-S3 hardware UART to one of four TX-only branches at a time. Each branch has a separately powered CH582F; routing is serialized, but the radios are designed to maintain independent BLE bonds. The [HID wire protocol](hid-protocol.md) defines frames, not a return path or proof of delivery. The A0 USB Serial/JTAG console carries bounded `@PB1` request/reply lines alongside local recovery commands; raw legacy CH frames cannot be sent directly to it.

The [ESP32-S3 adapter](../firmware/pebble-s3/README.md) binds the portable controller to A0 GPIO enables, the UART matrix and the USB gateway. Fresh gateway replies expose only local latch intent, configured startup delay and fault status; a failed read disables controls instead of reusing stale telemetry. Factory recovery leaves every radio off. Normal OTA operation additionally requires an explicitly qualified supply/channel/startup profile; it does not infer source-current permission from VBUS presence. See the [gateway protocol and operating profile](usb-gateway.md).

The [CH582F target](../firmware/ch58x-hid/target/ch582f/README.md) binds PA8/UART1, TMOS timing, encrypted/bonded GATT input and a read-back-verified two-bank SNV journal to the pinned WCH SDK. The cross-linked application supports one persistent bond, slot 0; the host's USB adapter enforces that capacity by default. HID buffering, neutral release, LL packet acknowledgement counts and actual disconnect events remain separate state transitions. Its standalone image starts at address zero; the portable resident updater remains a separate integration path. The [anti-brick guide](firmware-flashing-anti-brick.md) describes these image and physical ISP boundaries. The [simulations](../hardware/sim/README.md), compiled images and [enclosure prototype CAD](../hardware/enclosure/README.md) provide engineering evidence; physical power, BLE/RF, recovery and enclosure fit remain unqualified.
