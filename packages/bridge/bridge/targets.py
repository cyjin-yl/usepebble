"""Target state shared by REST, WebSockets, and MCP."""

import json
import logging
import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from threading import Lock
from typing import Annotated

import serial
from pydantic import Field

from . import hid
from .actions import Action, HIDAction, Input, Slot, StartPairing
from .frames import FileFrame, FrameUnavailable, MockScreen

log = logging.getLogger(__name__)


class BridgeError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class TargetInfo:
    id: str
    name: str
    kind: str
    width: int
    height: int


TARGETS = (
    TargetInfo("ios", "iOS", "mobile", 390, 844),
    TargetInfo("android", "Android", "mobile", 412, 915),
    TargetInfo("linux", "Linux Desktop", "desktop", 1024, 640),
    TargetInfo("web", "Web Browser", "browser", 1100, 700),
)


ChannelID = Annotated[int, Field(strict=True, ge=1, le=4)]
NO_POWER = "Pebble A0 has no shipped host gateway for its radio load switches."
NO_DISCONNECT = "CH58x HID v1 has no disconnect command; no host gateway provides one."
NO_PAIR = "Pairing is UART-wide and requires an explicitly configured dedicated direct CH58x UART."


class SerialConfig(Input):
    serial_port: str | None = Field(default=None, min_length=1)
    baudrate: int = Field(default=115200, gt=0)
    slot: Slot | None = None
    frame_png: str | None = Field(default=None, min_length=1)
    width: int | None = Field(default=None, gt=0, le=8192)
    height: int | None = Field(default=None, gt=0, le=8192)
    channel: ChannelID | None = None
    direct_ch58x: bool = False


class SerialChannel:
    """One UART, serialized so a slot selection cannot interrupt a report sequence."""

    def __init__(self, port: str, baudrate: int):
        self.port = port
        self.baudrate = baudrate
        self._serial = None
        self._lock = Lock()

    def send(self, reports: list[bytes], slot: int | None = None):
        if slot is not None:
            reports = [hid.packet(hid.SELECT_SLOT, bytes([slot])), *reports]
        with self._lock:
            try:
                if self._serial is None:
                    self._serial = serial.Serial(self.port, self.baudrate, write_timeout=5, exclusive=True)
                if reports:
                    data = b"".join(reports)
                    if self._serial.write(data) != len(data):
                        raise serial.SerialException("short UART write")
            except (OSError, ValueError) as exc:
                self._close_unlocked()
                log.warning("UART %s failed: %s", self.port, exc)
                raise BridgeError(503, "UART input is unavailable or the write was incomplete") from exc

    def _close_unlocked(self):
        if self._serial is not None:
            try:
                self._serial.close()
            except OSError as exc:
                log.warning("Failed to close UART %s: %s", self.port, exc)
            finally:
                self._serial = None

    def close(self):
        with self._lock:
            self._close_unlocked()


def _reports(action: dict) -> list[bytes]:
    match action["action"]:
        case "tap_absolute":
            return hid.tap_reports(action["x"], action["y"])
        case "move_relative":
            return hid.relative_reports(action["dx"], action["dy"])
        case "type_text":
            return hid.text_reports(action["text"])
        case "press_key":
            return hid.key_reports(action["key"])
        case "start_pairing":
            return [hid.packet(hid.START_PAIRING)]
        case "clear_pairings":
            return [hid.packet(hid.CLEAR_PAIRINGS)]
        case "select_slot":
            return [hid.packet(hid.SELECT_SLOT, bytes([action["slot"]]))]
    raise ValueError("unsupported action")


@dataclass
class Target:
    info: TargetInfo
    frame_source: FileFrame | MockScreen | None = None
    channel: SerialChannel | None = None
    slot: int | None = None
    direct_ch58x: bool = False

    def serial_channel(self) -> SerialChannel:
        if self.channel is None:
            raise BridgeError(503, f"UART input for {self.info.id} is not configured")
        return self.channel


class TargetService:
    def __init__(self, mode: str = "mock", config: Mapping[str, SerialConfig] | None = None, config_dir: Path = Path(".")):
        if mode not in {"mock", "serial"}:
            raise ValueError("AIRKVM_MODE must be auto, mock, or serial")
        self.mode = mode
        self._targets: dict[str, Target] = {}
        self._channels: dict[str, SerialChannel] = {}
        self._channel_targets: dict[int, str] = {}
        self._active_lock = Lock()
        self._command_lock = Lock()
        self._operator: object | None = None
        self._active = TARGETS[0].id
        channel_slots: dict[str, list[int | None]] = {}
        config = config or {}
        unknown = set(config) - {info.id for info in TARGETS}
        if unknown:
            raise ValueError(f"Unknown configured targets: {', '.join(sorted(unknown))}")
        for channel_id, info in enumerate(TARGETS, 1):
            if mode == "mock":
                self._channel_targets[channel_id] = info.id
                self._targets[info.id] = Target(info, MockScreen(info.id, (info.width, info.height)))
                continue
            settings = config.get(info.id, SerialConfig())
            if settings.channel is not None:
                if settings.channel in self._channel_targets:
                    raise ValueError(f"CH{settings.channel} can map to only one target")
                self._channel_targets[settings.channel] = info.id
            if settings.direct_ch58x and (settings.channel is None or not settings.serial_port):
                raise ValueError(f"{info.id}: direct_ch58x requires an explicit channel and serial_port")
            info = replace(info, width=settings.width or info.width, height=settings.height or info.height)
            frame = FileFrame(config_dir / settings.frame_png, (info.width, info.height)) if settings.frame_png else None
            channel = None
            if settings.slot is not None and not settings.serial_port:
                raise ValueError(f"{info.id}: slot requires a serial_port")
            if settings.serial_port:
                port = settings.serial_port
                channel = self._channels.get(port)
                if channel is None:
                    channel = self._channels[port] = SerialChannel(port, settings.baudrate)
                elif channel.baudrate != settings.baudrate:
                    raise ValueError(f"Shared UART {port} requires one baudrate")
                channel_slots.setdefault(port, []).append(settings.slot)
            self._targets[info.id] = Target(info, frame, channel, settings.slot, settings.direct_ch58x)
        for port, slots in channel_slots.items():
            if len(slots) > 1 and (None in slots or len(set(slots)) != len(slots)):
                raise ValueError(f"Shared UART {port} requires a different explicit slot for every target")
        for target in self._targets.values():
            if target.direct_ch58x and len(channel_slots[target.serial_channel().port]) != 1:
                raise ValueError(f"{target.info.id}: direct_ch58x requires an unshared UART")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "TargetService":
        env = os.environ if env is None else env
        mode = env.get("AIRKVM_MODE", "auto").strip().lower()
        if mode == "auto":
            hardware_env = ("AIRKVM_TARGETS_FILE", "AIRKVM_SERIAL_PORT", "AIRKVM_FRAME_PNG")
            mode = "serial" if any(env.get(key) for key in hardware_env) else "mock"
        if mode != "serial":
            return cls(mode)
        filename = env.get("AIRKVM_TARGETS_FILE")
        config_dir = Path(".")
        raw_config = {}
        if filename:
            path = Path(filename)
            config_dir = path.absolute().parent
            raw_config = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw_config, dict) or any(not isinstance(value, dict) for value in raw_config.values()):
                raise ValueError("AIRKVM_TARGETS_FILE must map target IDs to configuration objects")
        defaults = {}
        if port := env.get("AIRKVM_SERIAL_PORT"):
            defaults["serial_port"] = port
        if baudrate := env.get("AIRKVM_SERIAL_BAUD"):
            defaults["baudrate"] = int(baudrate)
        if frame_png := env.get("AIRKVM_FRAME_PNG"):
            defaults["frame_png"] = str(Path(frame_png).absolute())
        if defaults:
            raw_config["ios"] = defaults | raw_config.get("ios", {})
        return cls(mode, {key: SerialConfig.model_validate(value) for key, value in raw_config.items()}, config_dir)

    def _target(self, target_id: str) -> Target:
        if target_id not in self._targets:
            raise BridgeError(404, f"Unknown target: {target_id}")
        return self._targets[target_id]

    def list_targets(self) -> dict:
        with self._active_lock:
            return {"targets": [asdict(target.info) for target in self._targets.values()], "active_target": self._active}

    def claim_operator(self, operator: object):
        if not self._command_lock.acquire(blocking=False):
            raise BridgeError(409, "Wait for the current input command to finish")
        try:
            if self._operator is not None:
                raise BridgeError(409, "An operator run is already active")
            self._operator = operator
        finally:
            self._command_lock.release()

    def release_operator(self, operator: object):
        with self._command_lock:
            if self._operator is operator:
                self._operator = None

    def _check_operator(self, operator: object | None):
        if self._operator is not operator:
            raise BridgeError(409, "Stop the operator run before sending other commands")

    def _select(self, target: Target, legacy: bool = False) -> str:
        effect = "simulated" if self.mode == "mock" else "host_selection"
        if self.mode == "serial" and (legacy or target.slot is not None):
            target.serial_channel().send([], target.slot)
            if target.slot is not None:
                effect = "uart_submitted"
        with self._active_lock:
            self._active = target.info.id
        return effect

    def switch(self, target_id: str) -> dict:
        with self._command_lock:
            self._check_operator(None)
            self._select(self._target(target_id), legacy=True)
        return {"ok": True, "active_target": target_id}

    def channel_for_target(self, target_id: str) -> int | None:
        return next((number for number, name in self._channel_targets.items() if name == target_id), None)

    def _channel(self, number: int) -> Target | None:
        if number not in range(1, 5):
            raise BridgeError(404, "Unknown channel; expected CH1 through CH4")
        name = self._channel_targets.get(number)
        return self._target(name) if name is not None else None

    def channel_target(self, number: int) -> str:
        target = self._channel(number)
        if target is None:
            raise BridgeError(503, f"CH{number} is not mapped to a target")
        return target.info.id

    def list_channels(self) -> dict:
        def describe(number: int) -> dict:
            target = self._channel(number)
            info = target.info if target is not None else None
            reasons = {"power": NO_POWER, "disconnect": NO_DISCONNECT}
            if target is None:
                for control in ("switch", "frame", "hid", "pair"):
                    reasons[control] = "No target is configured for this physical channel."
            else:
                if target.frame_source is None:
                    reasons["frame"] = "No display capture path is configured."
                if self.mode == "serial" and target.channel is None:
                    reasons["hid"] = "No HID v1 UART is configured."
                if not target.direct_ch58x:
                    reasons["pair"] = NO_PAIR
            return {
                "id": number, "label": f"CH{number}", "target_id": info.id if info else None,
                "width": info.width if info else None, "height": info.height if info else None,
                "power_enabled": None, "connected": None,
                "capabilities": {key: key not in reasons for key in ("switch", "frame", "hid", "power", "pair", "disconnect")},
                "reasons": reasons,
            }

        with self._active_lock:
            active = self.channel_for_target(self._active)
        return {"mode": self.mode, "active_channel": active, "channels": [describe(n) for n in range(1, 5)]}

    def switch_channel(self, number: int, operator: object | None = None) -> dict:
        with self._command_lock:
            self._check_operator(operator)
            effect = self._select(self._target(self.channel_target(number)))
        return {"ok": True, "active_channel": number, "effect": effect}

    def pair_channel(self, number: int) -> dict:
        with self._command_lock:
            self._check_operator(None)
            target = self._channel(number)
            if target is None or not target.direct_ch58x:
                raise BridgeError(501, NO_PAIR)
            self._apply(target, StartPairing(action="start_pairing"))
        return {"ok": True, "channel_id": number, "effect": "uart_submitted"}

    def reject_control(self, number: int, control: str):
        self._channel(number)
        raise BridgeError(501, NO_POWER if control == "power" else NO_DISCONNECT)

    def channel_frame(self, number: int) -> bytes:
        return self.frame(self.channel_target(number))

    def active_frame(self) -> bytes:
        with self._active_lock:
            channel = self.channel_for_target(self._active)
        if channel is None:
            raise BridgeError(503, "No active channel is configured")
        return self.channel_frame(channel)

    def channel_action(self, number: int, action: HIDAction, operator: object | None = None) -> dict:
        with self._command_lock:
            self._check_operator(operator)
            result = self._apply(self._target(self.channel_target(number)), action)
        result.pop("target_id")
        return result | {"channel_id": number, "effect": "simulated" if self.mode == "mock" else "uart_submitted"}

    def frame(self, target_id: str) -> bytes:
        frame = self._target(target_id).frame_source
        if frame is None:
            raise BridgeError(503, f"Display capture for {target_id} is not configured")
        try:
            return frame.read()
        except FrameUnavailable as exc:
            raise BridgeError(503, str(exc)) from exc

    def action(self, target_id: str, action: Action) -> dict:
        with self._command_lock:
            self._check_operator(None)
            return self._apply(self._target(target_id), action)

    def _apply(self, target: Target, action: Action) -> dict:
        body = action.model_dump()
        name = body["action"]
        result = {"ok": True, "target_id": target.info.id, "action": name}
        try:
            if isinstance(target.frame_source, MockScreen):
                if name == "press_key":
                    hid.parse_key(body["key"])
                result["state"] = target.frame_source.apply(body)
            else:
                reports = _reports(body)
                # Pairing commands are UART-wide. Never insert an implicit selection before them.
                slot = None if name in {"start_pairing", "clear_pairings", "select_slot"} else target.slot
                target.serial_channel().send(reports, slot)
        except ValueError as exc:
            raise BridgeError(422, str(exc)) from exc
        return result

    def close(self):
        for channel in self._channels.values():
            channel.close()
