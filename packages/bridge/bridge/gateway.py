"""USB-to-ESP local acknowledgements, separate from unobservable A0 BLE state."""

from binascii import crc_hqx
import secrets
import time
from threading import RLock

import serial

from .errors import BridgeError
from . import hid

PREFIX = b"@PB1 "
STATUS, ENABLE, SEND, DISABLE = range(4)


def request_line(token: bytes, operation: int, channel: int, payload: bytes = b"") -> bytes:
    if len(token) != 8 or len(payload) > 16:
        raise ValueError("invalid gateway request size")
    body = bytes([1]) + token + bytes([operation, channel, len(payload)]) + payload
    body += crc_hqx(body, 0xFFFF).to_bytes(2, "little")
    return PREFIX + body.hex().encode("ascii") + b"\n"


def decode_reply(line: bytes, token: bytes) -> tuple[int, dict] | None:
    if not line.startswith(PREFIX):
        return None  # Boot/recovery diagnostics share the CDC console.
    try:
        data = bytes.fromhex(line[len(PREFIX):].strip().decode("ascii"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("malformed gateway reply") from exc
    if len(data) != 19 or data[0] != 1 or crc_hqx(data[:-2], 0xFFFF) != int.from_bytes(data[-2:], "little"):
        raise ValueError("invalid gateway reply version, length or CRC")
    if data[1:9] != token:
        return None  # Never use a previous command's ACK for the current input.
    result, fitted, active, powered, ready, faulted, qualified, ble_ack = data[9:17]
    mask = (1 << fitted) - 1 if 1 <= fitted <= 4 else 0
    if not mask or not 1 <= active <= fitted or powered & ~mask or ready & ~powered or faulted > 1 or qualified > fitted or ble_ack != 0 or result > 4:
        raise ValueError("invalid gateway capability/state fields")
    return result, {"version": 1, "available": True, "local_only": True,
        "fitted_channels": fitted, "active_limit": active, "powered_mask": powered,
        "ready_mask": ready, "faulted": bool(faulted), "power_qualified": qualified > 0,
        "qualified_channels": qualified, "source": "esp_gpio_latch", "ble_ack": False}


class USBController:
    """One serialized board connection; a lost ACK never replays input."""

    def __init__(self, port: str, baudrate: int = 115200, *, timeout: float = 1.0):
        self.port, self.baudrate, self.timeout = port, baudrate, timeout
        self._serial = None
        self._lock = RLock()

    def _close_unlocked(self):
        if self._serial is not None:
            try:
                self._serial.close()
            except OSError:
                pass
            finally:
                self._serial = None

    def close(self):
        with self._lock:
            self._close_unlocked()

    def _request(self, operation: int, channel: int, payload: bytes = b"") -> dict:
        token = secrets.token_bytes(8)
        line = request_line(token, operation, channel, payload)
        with self._lock:
            try:
                if self._serial is None:
                    self._serial = serial.Serial(self.port, self.baudrate, timeout=min(self.timeout, 0.1),
                        write_timeout=self.timeout, exclusive=True)
                if self._serial.write(line) != len(line):
                    raise OSError("short USB write")
                deadline, received = time.monotonic() + self.timeout, 0
                buffer = bytearray()
                decoded = None
                while time.monotonic() < deadline and received < 4096:
                    chunk = self._serial.read_until(b"\n", size=128)
                    received += len(chunk)
                    buffer.extend(chunk)
                    if len(buffer) > 512:
                        raise ValueError("oversized gateway console line")
                    if not buffer.endswith(b"\n"):
                        continue
                    decoded = decode_reply(bytes(buffer), token)
                    buffer.clear()
                    if decoded is not None:
                        break
                if decoded is None:
                    raise TimeoutError("no matching gateway acknowledgement")
            except (OSError, ValueError) as exc:
                self._close_unlocked()
                raise BridgeError(503, "ESP USB acknowledgement unavailable; the command may have executed. Input was not retried.") from exc
        result, state = decoded
        if result:
            messages = {1: (422, "ESP rejected the command or installed channel"),
                2: (409, "Radio is off or its qualified startup guard has not elapsed"),
                3: (503, "ESP UART/GPIO fault is latched; inspect local state before reboot"),
                4: (403, "Radio control is disabled by the local board/power qualification profile")}
            status, message = messages[result]
            raise BridgeError(status, message)
        return state

    def status(self) -> dict:
        return self._request(STATUS, 0)

    def power(self, channel: int, enabled: bool) -> dict:
        return self._request(ENABLE if enabled else DISABLE, channel)

    def send(self, channel: int, reports: list[bytes], slot: int | None = None, *, bond_capacity: int = 256):
        if type(bond_capacity) is not int or not 1 <= bond_capacity <= 256:
            raise ValueError("invalid configured radio bond capacity")
        if slot is not None:
            if type(slot) is not int or not 0 <= slot < bond_capacity:
                raise ValueError(f"slot {slot} exceeds configured radio bond capacity {bond_capacity}")
            reports = [hid.packet(hid.SELECT_SLOT, bytes([slot])), *reports]
        payloads = []
        # Validate the complete batch before any report can reach hardware.
        for report in reports:
            if len(report) < 8 or report[:3] != hid.MAGIC + bytes([hid.VERSION]) or report[5] != 0 or report[4] > 8 or len(report) != report[4] + 8 or crc_hqx(report[2:-2], 0xFFFF) != int.from_bytes(report[-2:], "little"):
                raise ValueError("invalid CH HID report")
            op, data = report[3], report[6:-2]
            sizes = {1: 8, 2: 4, 3: 5, 0x10: 0, 0x11: 0, 0x12: 1, 0x13: 0, 0x14: 1}
            if len(data) != sizes.get(op, -1) or (op == 1 and data[1] != 0) or (
                op == 3 and (data[0] & 0xFC or data[2] & 0x80 or data[4] & 0x80)
            ):
                raise ValueError("invalid CH HID operation or payload")
            if op in {0x12, 0x14} and data[0] >= bond_capacity:
                raise ValueError(f"slot {data[0]} exceeds configured radio bond capacity {bond_capacity}")
            payloads.append(report[3:4] + report[6:-2])
        with self._lock:
            for payload in payloads:
                self._request(SEND, channel, payload)


class GatewayChannel:
    """One physical radio behind the shared USB controller."""

    def __init__(self, controller: USBController, channel: int, *, bond_capacity: int = 1):
        self.controller, self.number = controller, channel
        self.port, self.baudrate = controller.port, controller.baudrate
        self.bond_capacity = bond_capacity

    def send(self, reports: list[bytes], slot: int | None = None):
        self.controller.send(self.number, reports, slot, bond_capacity=self.bond_capacity)
