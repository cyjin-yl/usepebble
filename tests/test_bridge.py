import json
import os
from io import BytesIO
from select import select

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect

from bridge import hid, targets
from bridge.app import create_app
from bridge.targets import TargetService


@pytest.fixture
def client():
    with TestClient(create_app(TargetService()), base_url="http://localhost") as client:
        yield client


def apply(client, target, action, **fields):
    return client.post(f"/api/targets/{target}/actions", json={"action": action, **fields})


def test_rest_discovery_and_independent_frames(client):
    assert client.get("/healthz").json() == {"ok": True, "mode": "mock"}
    result = client.get("/api/targets").json()
    assert result["active_target"] == "ios"
    assert [info["id"] for info in result["targets"]] == ["ios", "android", "linux", "web"]
    frames = {}
    for info in result["targets"]:
        response = client.get(f'/api/targets/{info["id"]}/frame')
        assert response.headers["content-type"] == "image/png"
        assert response.headers["cache-control"] == "no-store"
        with Image.open(BytesIO(response.content)) as image:
            assert image.format == "PNG" and image.size == (info["width"], info["height"])
        frames[info["id"]] = response.content
    assert len(set(frames.values())) == 4
    assert client.post("/api/targets/web/switch").json() == {"ok": True, "active_target": "web"}
    assert apply(client, "ios", "tap_absolute", x=7200, y=9400).json()["state"]["screen"] == "Notes"
    assert client.get("/api/targets").json()["active_target"] == "web"
    assert client.get("/api/targets/ios/frame").content != frames["ios"]
    assert client.get("/api/targets/android/frame").content == frames["android"]


def test_actions_update_mock_and_validate(client):
    assert apply(client, "android", "tap_absolute", x=7200, y=9400).json()["state"]["screen"] == "Keep"
    assert apply(client, "web", "tap_absolute", x=17100, y=16500).json()["state"]["screen"] == "Explore"
    assert apply(client, "linux", "tap_absolute", x=16000, y=15800).json()["state"]["focused"]
    state = apply(client, "linux", "type_text", text="Hello from Shark.").json()["state"]
    assert state == {"action_count": 2, "focused": True, "screen": "Terminal", "text": "Hello from Shark.", "history": []}
    assert apply(client, "linux", "press_key", key="Backspace").json()["state"]["text"] == "Hello from Shark"
    assert apply(client, "linux", "move_relative", dx=128, dy=-20).json()["ok"]
    for action, fields in [
        ("tap_absolute", {"x": -1, "y": 0}), ("tap_absolute", {"x": "1", "y": 0}),
        ("tap_absolute", {"x": True, "y": 0}), ("press_key", {"key": "NotAKey"}),
        ("press_key", {"key": "Enter", "x": 0}), ("select_slot", {"slot": 256}), ("bad", {}),
    ]:
        assert apply(client, "linux", action, **fields).status_code == 422
    assert apply(client, "unknown", "press_key", key="Enter").status_code == 404
    assert client.get("/api/targets/unknown/frame").status_code == 404


def test_linux_terminal_simulates_commands_without_executing(client):
    apply(client, "linux", "tap_absolute", x=16000, y=15800).raise_for_status()
    apply(client, "linux", "type_text", text="pwd").raise_for_status()
    state = apply(client, "linux", "press_key", key="Enter").json()["state"]
    assert state["text"] == "" and state["history"][-1] == "/home/operator"
    state = apply(client, "linux", "type_text", text="echo $(pwd)\nprintf payload\n").json()["state"]
    assert "$(pwd)" in state["history"]
    assert state["history"][-1] == "Not available in the simulator: printf"
    response = client.get("/api/targets/linux/frame")
    with Image.open(BytesIO(response.content)) as image:
        assert image.getpixel((int(image.width * .5), int(image.height * .44))) == (17, 28, 49)
    state = apply(client, "linux", "type_text", text="clear\n").json()["state"]
    assert state["history"] == []


def test_websocket_initial_and_changed_png(client):
    first = client.get("/api/targets/ios/frame").content
    with client.websocket_connect("ws://localhost/ws/frames/ios") as ws:
        assert ws.receive_bytes() == first
        apply(client, "android", "tap_absolute", x=7200, y=9400).raise_for_status()
        apply(client, "ios", "tap_absolute", x=7200, y=9400).raise_for_status()
        changed = ws.receive_bytes()
        assert changed != first
        assert changed == client.get("/api/targets/ios/frame").content
    with client.websocket_connect("ws://localhost/ws/frames/nope") as ws, pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_bytes()
    assert exc.value.code == 1008


def test_network_host_and_origin_checks(client):
    assert client.get("/healthz", headers={"Host": "kvm-bridge:8030"}).status_code == 200
    assert client.get("/api/targets", headers={"Host": "other.test:8030"}).status_code == 421
    assert client.post("/api/targets/linux/switch", headers={"Origin": "https://untrusted.test"}).status_code == 403
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("ws://localhost/ws/frames/ios", headers={"Origin": "https://untrusted.test"}):
            pass
    assert exc.value.code == 1008


def test_serial_routes_and_real_display(tmp_path, monkeypatch):
    config = tmp_path / "targets.json"
    config.write_text(json.dumps({
        "ios": {"serial_port": "/dev/kvm", "slot": 0, "frame_png": "current.png", "width": 10, "height": 20},
        "android": {"serial_port": "/dev/kvm", "slot": 1},
    }))
    calls = []

    class FakeSerial:
        def __init__(self, port, baud, **kwargs):
            calls.append((port, baud))

        def write(self, data):
            calls.append(data)
            return len(data)

        def close(self):
            calls.append("close")

    monkeypatch.setattr(targets.serial, "Serial", FakeSerial)
    service = TargetService.from_env({"PEBBLE_REGISTRY_FILE": ":memory:", "PEBBLE_TARGETS_FILE": str(config)})
    assert service.mode == "serial"
    with TestClient(create_app(service), base_url="http://localhost") as client:
        assert client.get("/api/targets/ios/frame").status_code == 503
        assert client.get("/api/targets/web/frame").status_code == 503
        assert apply(client, "web", "tap_absolute", x=0, y=0).status_code == 503
        with client.websocket_connect("ws://localhost/ws/frames/android") as ws, pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_bytes()
        assert exc.value.code == 1013
        frame_path = tmp_path / "current.png"
        Image.new("RGB", (10, 20), "red").save(frame_path)
        assert client.get("/api/targets/ios/frame").content == frame_path.read_bytes()
        with client.websocket_connect("ws://localhost/ws/frames/ios") as ws:
            assert ws.receive_bytes() == frame_path.read_bytes()
            replacement = tmp_path / "replacement.png"
            Image.new("RGB", (10, 20), "blue").save(replacement)
            replacement.replace(frame_path)
            assert ws.receive_bytes() == frame_path.read_bytes()
        frame_path.write_bytes(b"Not a PNG")
        assert client.get("/api/targets/ios/frame").status_code == 503
        assert client.post("/api/targets/android/switch").json()["active_target"] == "android"
        assert apply(client, "ios", "type_text", text="é").status_code == 422
        assert apply(client, "ios", "tap_absolute", x=123, y=456).json()["ok"]
        assert apply(client, "ios", "start_pairing").json()["ok"]
        assert apply(client, "android", "select_slot", slot=2).json()["ok"]
    assert calls == [
        ("/dev/kvm", 115200), hid.packet(hid.SELECT_SLOT, b"\x01"),
        hid.packet(hid.SELECT_SLOT, b"\x00") + b"".join(hid.tap_reports(123, 456)),
        hid.packet(hid.START_PAIRING), hid.packet(hid.SELECT_SLOT, b"\x02"), "close",
    ]


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="Unix pseudo-terminal required")
def test_real_pyserial_emits_bytes_to_terminal():
    master, slave = os.openpty()
    try:
        service = TargetService.from_env({"PEBBLE_REGISTRY_FILE": ":memory:", "PEBBLE_SERIAL_PORT": os.ttyname(slave)})
        expected = b"".join(hid.tap_reports(16, 32767))
        with TestClient(create_app(service), base_url="http://localhost") as client:
            response = apply(client, "ios", "tap_absolute", x=16, y=32767)
            assert response.json() == {"ok": True, "target_id": "ios", "action": "tap_absolute"}
            data = b""
            while len(data) < len(expected):
                assert select([master], [], [], 1)[0], "timed out waiting for UART bytes"
                data += os.read(master, len(expected) - len(data))
            assert data == expected
    finally:
        os.close(master)
        os.close(slave)


def test_serial_open_failure_never_falls_back(client, tmp_path):
    assert TargetService.from_env({"PEBBLE_REGISTRY_FILE": ":memory:", }).mode == "mock"
    assert TargetService.from_env({"PEBBLE_REGISTRY_FILE": ":memory:", "PEBBLE_MODE": "serial"}).mode == "serial"
    assert TargetService.from_env({"PEBBLE_REGISTRY_FILE": ":memory:", "PEBBLE_MODE": "mock", "PEBBLE_SERIAL_PORT": "garbage"}).mode == "mock"
    service = TargetService.from_env({"PEBBLE_REGISTRY_FILE": ":memory:", "PEBBLE_SERIAL_PORT": str(tmp_path / "not-a-tty")})
    with TestClient(create_app(service), base_url="http://localhost") as real:
        assert real.get("/healthz").json()["mode"] == "serial"
        assert apply(real, "ios", "press_key", key="Enter").status_code == 503
        assert real.post("/api/targets/ios/switch").status_code == 503
        assert real.get("/api/targets/ios/frame").status_code == 503
    assert client.get("/api/targets/ios/frame").status_code == 200
