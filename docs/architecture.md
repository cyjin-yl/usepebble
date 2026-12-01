# Pebble architecture

Pebble separates the **host software** (screen capture, input routing and automation) from the **A0 input-relay board**. A target's screen never passes through the PCB or UART. The [local demo](../README.md#run-the-local-demo) exercises the host API and WebUI with four virtual targets; it does not open a serial port or require a vision provider.

```mermaid
flowchart LR
    Viewer[Web viewer] <-->|HTTP and WebSocket| Bridge[Host bridge]
    Client[Local MCP client] <-->|MCP| Bridge
    Bridge <-->|Mock mode| Mock[Four simulated targets]
    Targets[Real targets] -->|Screen mirroring or capture| Capture[External receiver]
    Capture -->|PNG frames| Bridge
    Bridge -->|Configured legacy direct UART| Direct[External CH58x adapter]
    Direct -->|BLE HID| Targets
    Bridge -.->|A0 host input transport not shipped| ESP[A0 ESP32-S3]
    ESP -->|One UART routed to four TX-only lines| Radios[Four independent CH582F radios]
    Radios -->|BLE HID design| Targets
```

## Host API and display path

- [`apps/web/`](../apps/web/) uses the [bridge HTTP and WebSocket API](../packages/bridge/API.md) on the same origin. The bridge owns target mapping, active viewport selection, task ownership and action trace. The HTTP MCP endpoint shares this state; an independently launched stdio bridge does not. Run only one process per physical UART.
- Real display capture requires a configured [external receiver](../packages/bridge/receivers/README.md) writing complete PNGs; a missing real capture is reported unavailable, not replaced with a mock image. Keep the host API and viewer local. An optional vision provider must be explicitly configured and can receive screenshots and instructions; see the [bridge privacy notes](../packages/bridge/README.md#operator-tasks-and-privacy).
- Channel selection `1`–`4` is host state, not a BLE bond slot or a connectivity signal. The bridge accepts explicitly mapped legacy direct UARTs; `uart_submitted` proves only that a write completed, not that the target received or applied it. Unsupported power, disconnect, and recovery operations are not faked. The recovery UI exposes firmware reference information, not telemetry or flashing.

## A0 board and firmware boundary

The [A0 PCB](../hardware/pcb/README.md) routes one ESP32-S3 hardware UART to one of four TX-only branches at a time. Each branch has a separately powered CH582F; routing is serialized, but the radios are designed to maintain independent BLE bonds. The [HID wire protocol](hid-protocol.md) defines frames, not a return path or proof of delivery. The A0 USB Serial/JTAG console is for local service, not the legacy HID UART transport.

The [ESP32-S3 forwarding core and recovery reference](../firmware/pebble-s3/README.md) do not ship a working host control gateway or radio HAL. The [CH58x library](../firmware/ch58x-hid/README.md) still needs WCH SDK, board, and BLE integration to become a flashable radio application. The [anti-brick guide](firmware-flashing-anti-brick.md) separates ESP OTA/ROM recovery from the CH one-way update and physical ISP boundaries. The [simulations](../hardware/sim/README.md) and [enclosure prototype CAD](../hardware/enclosure/README.md) are engineering evidence, not board or physical fit qualification.
