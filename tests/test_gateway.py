"""Exercise the actual portable C gateway through a kernel pseudo-terminal."""

from binascii import crc_hqx
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys

from fastapi.testclient import TestClient
import pytest

from bridge import gateway, hid
from bridge.app import create_app
from bridge.errors import BridgeError
from bridge.gateway import USBController, decode_reply, request_line
from bridge.targets import SerialConfig, TargetService

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def c_gateway(tmp_path_factory):
    if sys.platform == "win32":
        pytest.skip("kernel PTY integration runs on POSIX")
    build = tmp_path_factory.mktemp("gateway-c")
    executable = build / "test_gateway"
    subprocess.run(["make", "-s", "-C", str(ROOT / "firmware/pebble-s3"),
        f"BUILD_DIR={build}", str(executable)], check=True, capture_output=True, timeout=30)
    return executable


@contextmanager
def board_process(executable, *arguments):
    import tty
    master, slave = os.openpty()
    tty.setraw(slave)
    process = subprocess.Popen([str(executable), "--stdio", *arguments], stdin=master, stdout=master, stderr=subprocess.PIPE)
    try:
        yield os.ttyname(slave)
    finally:
        process.terminate()
        process.wait(timeout=3)
        os.close(master)
        os.close(slave)


def test_real_c_gateway_usb_route_power_and_no_ble_claim(c_gateway):
    with board_process(c_gateway) as port:
        transport = USBController(port)
        try:
            status = transport.status()
            assert status["fitted_channels"] == 2 and status["powered_mask"] == 0
            assert not status["ble_ack"] and status["local_only"]
            with pytest.raises(BridgeError, match="off or") as exc:
                transport.send(1, hid.key_reports("Enter"))
            assert exc.value.status == 409
            assert transport.power(1, True)["powered_mask"] == 1
            transport.send(1, hid.key_reports("Enter"), 255)
            assert transport.power(2, True)["powered_mask"] == 3
            assert transport.power(1, False)["powered_mask"] == 2
            assert transport.status()["ready_mask"] == 2
            with pytest.raises(BridgeError) as exc:
                transport.power(3, True)
            assert exc.value.status == 422
        finally:
            transport.close()


def test_unqualified_firmware_refuses_power(c_gateway):
    with board_process(c_gateway, "--unqualified") as port:
        transport = USBController(port)
        try:
            assert not transport.status()["power_qualified"]
            with pytest.raises(BridgeError, match="qualification") as exc:
                transport.power(1, True)
            assert exc.value.status == 403
            assert transport.status()["powered_mask"] == 0
        finally:
            transport.close()


def test_uart_fault_does_not_cut_power_or_report_delivery(c_gateway):
    with board_process(c_gateway, "--fail-tx") as port:
        transport = USBController(port)
        try:
            transport.power(1, True)
            with pytest.raises(BridgeError, match="fault is latched"):
                transport.power(1, False)
            state = transport.status()
            assert state["faulted"] and state["powered_mask"] == 1
            assert not state["ble_ack"]
        finally:
            transport.close()


def test_host_api_uses_local_ack_and_preserves_ble_unknown(c_gateway):
    with board_process(c_gateway) as port:
        service = TargetService("serial", {
            "ios": SerialConfig(serial_port=port, transport="pebble_usb", channel=1, slot=255, bond_capacity=256),
            "android": SerialConfig(serial_port=port, transport="pebble_usb", channel=2, slot=255, bond_capacity=256),
        }, hardware_channels=2)
        with TestClient(create_app(service), base_url="http://127.0.0.1") as client:
            channels = client.get("/api/channels").json()["channels"]
            assert channels[0]["power_enabled"] is False and channels[0]["connected"] is None
            assert not channels[0]["capabilities"]["hid"] and channels[0]["capabilities"]["power"]
            headers = {"X-Pebble-Target": "ios"}
            result = client.post("/api/channels/1/power", json={"enabled": True}, headers=headers)
            assert result.status_code == 200 and result.json()["effect"] == "local_power_changed"
            result = client.post("/api/channels/1/actions", json={"action": "press_key", "key": "Enter"}, headers=headers)
            assert result.status_code == 200 and result.json()["effect"] == "uart_drained"
            assert client.post("/api/channels/1/pair", headers=headers).json()["effect"] == "uart_drained"
            stale = client.post("/api/channels/1/power", json={"enabled": False}, headers={"X-Pebble-Target": "android"})
            assert stale.status_code == 409
            channels = client.get("/api/channels").json()["channels"]
            assert channels[0]["power_enabled"] is True and channels[0]["connected"] is None
            assert channels[1]["power_enabled"] is False and not channels[1]["gateway"]["ble_ack"]
            assert client.post("/api/devices/ios/connect", json={}).status_code == 501
            assert client.post("/api/channels/1/disconnect").status_code == 501
            assert client.post("/api/channels/1/power", json={"enabled": False}, headers=headers).status_code == 200


def test_offline_gateway_disables_controls_without_claiming_rail_off():
    service = TargetService("serial", {"ios": SerialConfig(serial_port="/no-such-pebble-port", transport="pebble_usb", channel=1)})
    channel = service.list_channels()["channels"][0]
    assert channel["power_enabled"] is None and channel["connected"] is None
    assert not channel["gateway"]["available"]
    assert not any(channel["capabilities"][key] for key in ("power", "hid", "pair"))


def test_conflicting_protocols_on_one_port_are_rejected():
    with pytest.raises(ValueError, match="cannot mix"):
        TargetService("serial", {
            "ios": SerialConfig(serial_port="/dev/pebble", transport="pebble_usb", channel=1),
            "android": SerialConfig(serial_port="/dev/pebble", channel=2),
        })
    with pytest.raises(ValueError, match="requires channel"):
        TargetService("serial", {"ios": SerialConfig(serial_port="/dev/pebble", transport="pebble_usb")})


def make_reply(token, *, result=0, change=None):
    body = bytearray(b"\x01" + token + bytes([result, 2, 2, 1, 1, 0, 2, 0]))
    if change:
        body[change[0]] = change[1]
    body += crc_hqx(body, 0xFFFF).to_bytes(2, "little")
    return gateway.PREFIX + body.hex().encode() + b"\n"


@pytest.mark.parametrize("change", [(10, 0), (10, 5), (11, 3), (12, 8), (13, 2), (14, 2), (15, 3), (16, 1), (9, 5)])
def test_invalid_or_future_capabilities_fail_closed(change):
    with pytest.raises(ValueError):
        decode_reply(make_reply(b"12345678", change=change), b"12345678")


def test_stale_and_corrupt_ack_never_confirm_input():
    assert decode_reply(make_reply(b"12345678"), b"abcdefgh") is None
    line = make_reply(b"12345678")
    with pytest.raises(ValueError, match="CRC"):
        decode_reply(line[:-3] + b"00\n", b"12345678")
    assert decode_reply(b"ESP startup diagnostic\n", b"12345678") is None


def test_lost_ack_closes_without_retry(monkeypatch):
    writes, closes = [], []
    class Port:
        def __init__(self, *args, **kwargs): pass
        def write(self, data): writes.append(data); return len(data)
        def read_until(self, *args, **kwargs): return b""
        def close(self): closes.append(True)
    monkeypatch.setattr(gateway.serial, "Serial", Port)
    transport = USBController("/fixture", timeout=0.01)
    with pytest.raises(BridgeError, match="may have executed"):
        transport.power(1, True)
    assert len(writes) == len(closes) == 1
    assert transport._serial is None


def test_entire_batch_is_validated_before_opening_port(monkeypatch):
    def forbidden(*args, **kwargs): pytest.fail("Port opened before validating the complete batch")
    monkeypatch.setattr(gateway.serial, "Serial", forbidden)
    transport = USBController("/fixture")
    with pytest.raises(ValueError, match="payload"):
        transport.send(1, [hid.keyboard_report(), hid.packet(hid.KEYBOARD, b"\x00\x01" + b"\x00" * 6)])
    with pytest.raises(ValueError, match="report"):
        transport.send(1, [hid.keyboard_report(), b"corrupt"])


def test_protocol_request_known_crc_and_size():
    encoded = request_line(b"12345678", gateway.ENABLE, 2)
    data = bytes.fromhex(encoded[5:].decode())
    assert data[:12] == b"\x0112345678\x01\x02\x00" and len(data) == 14
    assert int.from_bytes(data[-2:], "little") == crc_hqx(data[:-2], 0xFFFF)


def test_usb_default_one_bond_rejects_unsupported_slots_before_io(monkeypatch):
    def forbidden(*args, **kwargs): pytest.fail("Unsupported slot reached the UART")
    monkeypatch.setattr(gateway.serial, "Serial", forbidden)
    with pytest.raises(ValueError, match="capacity 1"):
        SerialConfig(serial_port="/fixture", transport="pebble_usb", channel=1, slot=255)
    service = TargetService("serial", {
        "ios": SerialConfig(serial_port="/fixture", transport="pebble_usb", channel=1, slot=0),
    })
    with TestClient(create_app(service), base_url="http://127.0.0.1") as client:
        result = client.post("/api/targets/ios/actions", json={"action": "select_slot", "slot": 1})
        assert result.status_code == 422 and "capacity 1" in result.json()["detail"]
    channel = gateway.GatewayChannel(USBController("/fixture"), 1)
    for reports, slot in (([hid.keyboard_report()], 255),
                          ([hid.keyboard_report(), hid.packet(hid.SELECT_SLOT, b"\xff")], None),
                          ([hid.packet(0x14, b"\x01")], None)):
        with pytest.raises(ValueError, match="capacity 1"):
            channel.send(reports, slot)
    assert SerialConfig(slot=255).effective_bond_capacity == 256  # Legacy raw transport is unchanged.
    assert SerialConfig(transport="pebble_usb", slot=255, bond_capacity=256).effective_bond_capacity == 256


@pytest.mark.parametrize("capacity", [0, 257, True, "256"])
def test_explicit_bond_capacity_requires_supported_integer(capacity):
    with pytest.raises(ValueError):
        SerialConfig(transport="pebble_usb", bond_capacity=capacity)
