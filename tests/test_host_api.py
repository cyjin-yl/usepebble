"""Web-facing channel discovery and honest local control contracts."""

import asyncio
from io import BytesIO

import pytest
from fastapi import WebSocket
from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect

from bridge import hid, targets
from bridge.app import create_app, stream_png
from bridge.targets import SerialConfig, TargetService


def test_frame_send_racing_with_transport_teardown():
    async def exercise(message):
        connected = False

        async def receive():
            nonlocal connected
            if not connected:
                connected = True
                return {"type": "websocket.connect"}
            await asyncio.Event().wait()

        async def send(event):
            if event["type"] == "websocket.send":
                raise RuntimeError(message)

        websocket = WebSocket({"type": "websocket"}, receive, send)
        await stream_png(websocket, lambda: b"sample frame")

    asyncio.run(exercise("Unexpected ASGI message 'websocket.send', after sending 'websocket.close' or response already completed."))
    with pytest.raises(RuntimeError, match="unrelated"):
        asyncio.run(exercise("unrelated"))


@pytest.fixture
def client():
    with TestClient(create_app(TargetService()), base_url="http://127.0.0.1") as client:
        yield client


def test_mock_channels_select_stream_and_apply_hid(client):
    status = client.get("/api/channels").json()
    assert status["mode"] == "mock" and status["active_channel"] == 1
    assert [(row["id"], row["label"], row["target_id"]) for row in status["channels"]] == [
        (1, "CH1", "ios"), (2, "CH2", "android"), (3, "CH3", "linux"), (4, "CH4", "web"),
    ]
    assert all(row["power_enabled"] is None and row["connected"] is None for row in status["channels"])
    assert client.post("/api/channels/3/switch").json() == {"ok": True, "active_channel": 3, "effect": "simulated"}
    assert client.get("/api/targets").json()["active_target"] == "linux"
    initial = client.get("/api/active/frame")
    assert initial.headers["content-type"] == "image/png"
    assert initial.headers["cache-control"] == "no-store"
    assert Image.open(BytesIO(initial.content)).size == (1024, 640)
    with client.websocket_connect("ws://127.0.0.1/ws/channels/3") as stream:
        assert stream.receive_bytes() == initial.content
        result = client.post("/api/channels/3/actions", json={"action": "tap_absolute", "x": 16000, "y": 15800})
        assert result.json()["effect"] == "simulated"
        assert result.json()["state"]["focused"]
        assert stream.receive_bytes() == client.get("/api/active/frame").content
    result = client.post("/api/channels/3/actions", json={"action": "type_text", "text": "secret"})
    assert result.json()["state"]["text"] == "secret"
    trace = client.get("/api/operator").json()["events"]
    assert [(e["source"], e["kind"], e["channel_id"], e["effect"]) for e in trace] == [
        ("manual", "switch", 3, "simulated"), ("manual", "action", 3, "simulated"), ("manual", "action", 3, "simulated"),
    ]
    assert "secret" not in str(trace)
    assert client.post("/api/channels/3/actions", json={"action": "clear_pairings"}).status_code == 422


def test_unconfigured_serial_does_not_present_simulated_results():
    with TestClient(create_app(TargetService("serial")), base_url="http://127.0.0.1") as client:
        status = client.get("/api/channels").json()
        assert status["mode"] == "serial" and status["active_channel"] is None
        for row in status["channels"]:
            assert row["target_id"] is row["power_enabled"] is row["connected"] is None
            assert not any(row["capabilities"].values())
            assert set(row["capabilities"]) == set(row["reasons"])
        assert client.get("/api/active/frame").status_code == 503
        assert client.get("/api/channels/2/frame").status_code == 503
        assert client.post("/api/channels/2/switch").status_code == 503
        assert client.post("/api/channels/2/actions", json={"action": "press_key", "key": "Enter"}).status_code == 503
        assert client.post("/api/channels/2/power", json={"enabled": False}).status_code == 501
        assert client.post("/api/channels/2/pair").status_code == 501
        assert client.post("/api/channels/2/disconnect").status_code == 501
        assert client.post("/api/channels/2/power", json={"enabled": "false"}).status_code == 422
        assert client.post("/api/channels/5/disconnect").status_code == 404
        with client.websocket_connect("ws://127.0.0.1/ws/channels/2") as stream, pytest.raises(WebSocketDisconnect) as exc:
            stream.receive_bytes()
        assert exc.value.code == 1013
        with client.websocket_connect("ws://127.0.0.1/ws/channels/5") as stream, pytest.raises(WebSocketDisconnect) as exc:
            stream.receive_bytes()
        assert exc.value.code == 1008


def test_explicit_serial_mapping_submits_only_supported_commands(monkeypatch):
    calls = []

    class Port:
        def __init__(self, port, baudrate, **kwargs):
            calls.append((port, baudrate))

        def write(self, data):
            calls.append(data)
            return len(data)

        def close(self):
            pass

    monkeypatch.setattr(targets.serial, "Serial", Port)
    service = TargetService("serial", {
        "android": SerialConfig(channel=4, serial_port="/dev/direct", direct_ch58x=True),
        "linux": SerialConfig(channel=3, serial_port="/dev/shared", slot=0),
        "web": SerialConfig(channel=1, serial_port="/dev/shared", slot=1),
    })
    with TestClient(create_app(service), base_url="http://127.0.0.1") as client:
        status = client.get("/api/channels").json()
        assert status["active_channel"] is None
        assert status["channels"][3]["capabilities"]["pair"]
        assert not status["channels"][0]["capabilities"]["pair"]
        assert client.post("/api/channels/4/switch").json()["effect"] == "host_selection"
        assert calls == []  # Selecting a dedicated view does not open/power the radio.
        assert client.post("/api/channels/4/pair").json() == {"ok": True, "channel_id": 4, "effect": "uart_submitted"}
        assert client.post("/api/channels/4/disconnect").status_code == 501
        assert client.post("/api/channels/4/power", json={"enabled": False}).status_code == 501
        assert client.post("/api/channels/3/pair").status_code == 501
        assert client.post("/api/channels/1/switch").json()["effect"] == "uart_submitted"
        assert client.post("/api/channels/3/actions", json={"action": "press_key", "key": "Enter"}).json() == {
            "ok": True, "channel_id": 3, "action": "press_key", "effect": "uart_submitted",
        }
        assert client.get("/api/channels").json()["active_channel"] == 1
        assert client.get("/api/channels").json()["channels"][3]["connected"] is None
    assert calls == [("/dev/direct", 115200), hid.packet(hid.START_PAIRING), ("/dev/shared", 115200),
                     hid.packet(hid.SELECT_SLOT, b"\x01"),
                     hid.packet(hid.SELECT_SLOT, b"\x00") + b"".join(hid.key_reports("Enter"))]


def test_channel_mapping_and_dedicated_pairing_are_validated():
    with pytest.raises(ValueError, match="only one target"):
        TargetService("serial", {"ios": SerialConfig(channel=1), "linux": SerialConfig(channel=1)})
    with pytest.raises(ValueError, match="explicit channel and serial_port"):
        TargetService("serial", {"ios": SerialConfig(channel=1, direct_ch58x=True)})
    with pytest.raises(ValueError, match="unshared UART"):
        TargetService("serial", {"ios": SerialConfig(channel=1, serial_port="/dev/x", slot=0, direct_ch58x=True),
                                 "linux": SerialConfig(channel=2, serial_port="/dev/x", slot=1)})


def test_pairing_write_failure_does_not_return_confirmation(monkeypatch):
    class ShortPort:
        def __init__(self, *args, **kwargs):
            pass

        def write(self, data):
            return len(data) - 1

        def close(self):
            pass

    monkeypatch.setattr(targets.serial, "Serial", ShortPort)
    service = TargetService("serial", {"ios": SerialConfig(channel=1, serial_port="/dev/x", direct_ch58x=True)})
    with TestClient(create_app(service), base_url="http://127.0.0.1") as client:
        response = client.post("/api/channels/1/pair")
        assert response.status_code == 503
        assert "write was incomplete" in response.json()["detail"]
        assert client.get("/api/operator").json()["events"] == []


def test_recovery_is_reference_not_live_telemetry(client):
    status = client.get("/api/recovery").json()
    assert status["source"] == "firmware_reference"
    assert status["esp32_s3"]["partition_layout"] == ["factory_recovery", "ota_0", "ota_1"]
    assert status["esp32_s3"]["ota_state"] is None
    assert status["ch582f"]["write_protection_verified"] is None
    assert not status["esp32_s3"]["telemetry_available"] and not status["ch582f"]["telemetry_available"]


def test_host_origin_protection_also_applies_to_new_routes(client):
    assert client.get("/api/channels", headers={"Host": "external.test:8030"}).status_code == 421
    foreign = {"Origin": "https://external.test"}
    assert client.post("/api/channels/4/switch", headers=foreign).status_code == 403
    assert client.post("/api/operator/stop", headers=foreign).status_code == 403
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect("ws://127.0.0.1/ws/channels/1", headers=foreign):
        pytest.fail("Cross-origin stream was accepted")
    assert exc.value.code == 1008


def test_built_web_can_be_served_same_origin_without_hiding_api(tmp_path):
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "main.js").write_text("// built asset")
    (tmp_path / "index.html").write_text("<!doctype html><script src=/assets/main.js></script>")
    with TestClient(create_app(TargetService(), web_dist=tmp_path), base_url="http://127.0.0.1") as client:
        assert client.get("/").headers["cache-control"] == "no-store"
        assert "/assets/main.js" in client.get("/").text
        assert client.get("/assets/main.js").text == "// built asset"
        assert client.get("/api/channels").json()["active_channel"] == 1
