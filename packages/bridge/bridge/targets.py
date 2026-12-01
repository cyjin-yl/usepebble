"""Target state shared by REST, WebSockets, and MCP."""

import json
import logging
import os
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from threading import Lock, RLock
from typing import Annotated, Literal

import serial
from pydantic import Field, model_validator

from . import hid
from .actions import Action, HIDAction, Input, Slot, StartPairing
from .frames import FileFrame, FrameUnavailable, MockScreen
from .errors import BridgeError
from .devices import DeviceRecord, DeviceRegistry, DeviceUpdate, ProductUpdate, RoamingPolicy
from .gateway import GatewayChannel, USBController

log = logging.getLogger(__name__)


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
NO_POWER = "No Pebble USB gateway is configured for this physical channel."
NO_DISCONNECT = "Pebble A0 has no host gateway acknowledging BLE disconnection."
NO_PAIR = "Pairing is UART-wide and requires an explicitly configured dedicated direct CH58x UART."


class SerialConfig(Input):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    kind: Literal["mobile", "desktop", "browser"] | None = None
    serial_port: str | None = Field(default=None, min_length=1)
    baudrate: int = Field(default=115200, gt=0)
    slot: Slot | None = None
    frame_png: str | None = Field(default=None, min_length=1)
    width: int | None = Field(default=None, gt=0, le=8192)
    height: int | None = Field(default=None, gt=0, le=8192)
    channel: ChannelID | None = None
    direct_ch58x: bool = False
    transport: Literal["ch58x", "pebble_usb"] = "ch58x"
    bond_capacity: int | None = Field(default=None, strict=True, ge=1, le=256)

    @property
    def effective_bond_capacity(self) -> int:
        # The shipped CH582 target persists one bond. Raw legacy adapters keep
        # their prior range unless the installer explicitly supplies a limit.
        return self.bond_capacity if self.bond_capacity is not None else 1 if self.transport == "pebble_usb" else 256

    @model_validator(mode="after")
    def validate_slot_capacity(self):
        if self.slot is not None and self.slot >= self.effective_bond_capacity:
            raise ValueError(f"slot {self.slot} exceeds configured radio bond capacity {self.effective_bond_capacity}")
        return self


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
    channel: SerialChannel | GatewayChannel | None = None
    slot: int | None = None
    direct_ch58x: bool = False
    bond_capacity: int = 256

    def serial_channel(self) -> SerialChannel | GatewayChannel:
        if self.channel is None:
            raise BridgeError(503, f"UART input for {self.info.id} is not configured")
        return self.channel


class TargetService:
    def __init__(self, mode: str = "mock", config: Mapping[str, SerialConfig] | None = None, config_dir: Path = Path("."), *, hardware_channels: int = 4, active_limit: int | None = None, paired_limit: int = 256, registry_path: Path | None = None):
        if mode not in {"mock", "serial"}:
            raise ValueError("PEBBLE_MODE must be auto, mock, or serial")
        self.mode = mode
        self._targets: dict[str, Target] = {}
        self._channels: dict[str, SerialChannel | USBController] = {}
        self._active_lock = Lock()
        self._command_lock = RLock()
        self._operator: object | None = None
        self.companions = None
        config = config or {}
        initial = [DeviceRecord(**asdict(info)) for info in TARGETS]
        self.devices = DeviceRegistry(initial, mode=mode, hardware_channels=hardware_channels,
            active_limit=active_limit, paired_limit=paired_limit, path=registry_path,
            lock=self._command_lock, transition=self._device_transition)
        # An explicit local target configuration is also a registry enrollment;
        # arbitrary stable IDs no longer have to pretend to be ios/android/etc.
        for device_id, settings in config.items():
            if device_id not in self.devices.records:
                self.devices.register(DeviceRecord(id=device_id, name=settings.name or device_id,
                    kind=settings.kind or "desktop", width=settings.width or 1024, height=settings.height or 640))
            old = self.devices.record(device_id)
            values = {key: getattr(settings, key) for key in ("name", "kind", "width", "height") if getattr(settings, key) is not None}
            self.devices.records[device_id] = DeviceRecord.model_validate(old.model_dump() | values)
        if config:
            self.devices._save()
        self._channel_targets = self.devices.assignments
        channel_slots: dict[str, list[int | None]] = {}
        for info_record in self.devices.records.values():
            info = TargetInfo(info_record.id, info_record.name, info_record.kind, info_record.width, info_record.height)
            settings = config.get(info.id, SerialConfig())
            if mode == "mock":
                template = info.id if info.id in {"ios", "android", "linux", "web"} else "android" if info.kind == "mobile" else "web" if info.kind == "browser" else "linux"
                self._targets[info.id] = Target(info, MockScreen(template, (info.width, info.height)))
                continue
            if settings.channel is not None:
                if settings.channel > self.devices.active_limit:
                    raise ValueError(f"CH{settings.channel} exceeds the installed/enabled SKU")
                if settings.channel in self._channel_targets:
                    raise ValueError(f"CH{settings.channel} can map to only one target")
                self._channel_targets[settings.channel] = info.id
            if settings.direct_ch58x and (settings.channel is None or not settings.serial_port):
                raise ValueError(f"{info.id}: direct_ch58x requires an explicit channel and serial_port")
            if settings.transport == "pebble_usb" and (settings.channel is None or not settings.serial_port or settings.direct_ch58x):
                raise ValueError(f"{info.id}: pebble_usb requires channel and serial_port, without direct_ch58x")
            frame = FileFrame(config_dir / settings.frame_png, (info.width, info.height)) if settings.frame_png else None
            channel = None
            if settings.slot is not None and not settings.serial_port:
                raise ValueError(f"{info.id}: slot requires a serial_port")
            if settings.serial_port:
                port = settings.serial_port
                channel = self._channels.get(port)
                if channel is None:
                    channel = self._channels[port] = (USBController if settings.transport == "pebble_usb" else SerialChannel)(port, settings.baudrate)
                elif channel.baudrate != settings.baudrate:
                    raise ValueError(f"Shared UART {port} requires one baudrate")
                if isinstance(channel, USBController) != (settings.transport == "pebble_usb"):
                    raise ValueError(f"Shared port {port} cannot mix CH UART and Pebble USB protocols")
                if isinstance(channel, USBController):
                    channel = GatewayChannel(channel, settings.channel, bond_capacity=settings.effective_bond_capacity)
                else:
                    channel_slots.setdefault(port, []).append(settings.slot)
            self._targets[info.id] = Target(info, frame, channel, settings.slot, settings.direct_ch58x, settings.effective_bond_capacity)
        for port, slots in channel_slots.items():
            if len(slots) > 1 and (None in slots or len(set(slots)) != len(slots)):
                raise ValueError(f"Shared UART {port} requires a different explicit slot for every target")
        for target in self._targets.values():
            if target.direct_ch58x and len(channel_slots[target.serial_channel().port]) != 1:
                raise ValueError(f"{target.info.id}: direct_ch58x requires an unshared UART")
        self._active = TARGETS[0].id if TARGETS[0].id in self._targets else next(iter(self._targets), None)
        if mode == "mock":
            for record in self.devices.records.values():
                if record.auto_connect and len(self._channel_targets) < self.devices.active_limit:
                    self.devices._change(len(self._channel_targets) + 1, record.id)
            self.devices.active_device = self._active if self._active in self._channel_targets.values() else None
            self._active = self.devices.active_device

    def _ensure_record_target(self, record: DeviceRecord):
        info = TargetInfo(record.id, record.name, record.kind, record.width, record.height)
        if record.id in self._targets:
            target = self._targets[record.id]
            if (target.info.width, target.info.height) != (info.width, info.height):
                if isinstance(target.frame_source, MockScreen):
                    target.frame_source = MockScreen(target.frame_source.target, (info.width, info.height))
                elif isinstance(target.frame_source, FileFrame):
                    target.frame_source = FileFrame(target.frame_source.path, (info.width, info.height))
            target.info = info
        else:
            template = "android" if record.kind == "mobile" else "web" if record.kind == "browser" else "linux"
            screen = MockScreen(template, (record.width, record.height)) if self.mode == "mock" else None
            self._targets[record.id] = Target(info, screen)

    def _device_transition(self, channel: int, previous: str | None, following: str | None):
        if self.mode != "mock":
            raise BridgeError(501, "No acknowledged BLE connection adapter is installed")
        # Mock reports are complete press/release sequences. The shared command
        # lock prevents a transition in the middle of a report batch.
        if previous is not None and getattr(self, "companions", None) is not None:
            self.companions.queue(previous, "stop_cast", automatic=True)
        if following is not None and getattr(self, "companions", None) is not None:
            if self.devices.record(following).auto_cast:
                self.companions.queue(following, "start_cast", automatic=True)

    def list_devices(self) -> dict:
        result = self.devices.snapshot()
        if self.companions is not None:
            for device in result["devices"]:
                device["companion"] = self.companions.describe(device["id"])
        result["capabilities"]["companion"] = True
        return result

    def register_device(self, record: DeviceRecord) -> dict:
        with self._command_lock:
            result = self.devices.register(record)
            self._ensure_record_target(record)
            return {"ok": True, "device": result, "effect": "registry_saved"}

    def update_device(self, device_id: str, update: DeviceUpdate) -> dict:
        with self._command_lock:
            result = self.devices.update(device_id, update)
            self._ensure_record_target(self.devices.record(device_id))
            return {"ok": True, "device": result, "effect": "registry_saved"}

    def forget_device(self, device_id: str) -> dict:
        with self._command_lock:
            self._check_operator(None)
            self.devices.record(device_id)
            if device_id in self.devices.assignments.values():
                raise BridgeError(409, "Disconnect the device before forgetting it")
            if self.companions is not None:
                self.companions.revoke(device_id)
            self.devices.forget(device_id)
            self._targets.pop(device_id, None)
            return {"ok": True, "device_id": device_id, "effect": "registry_saved"}

    def connect_device(self, device_id: str, select: bool = False) -> dict:
        with self._command_lock:
            self._check_operator(None)
            result = self.devices.connect(device_id, select=select)
            with self._active_lock:
                self._active = self.devices.active_device
            if select:
                self._select(self._target(device_id))
            return result

    def disconnect_device(self, device_id: str) -> dict:
        with self._command_lock:
            self._check_operator(None)
            result = self.devices.disconnect(device_id)
            with self._active_lock:
                self._active = self.devices.active_device
            return result

    def configure_product(self, update: ProductUpdate) -> dict:
        with self._command_lock:
            self._check_operator(None)
            result = self.devices.configure(update)
            if self.mode == "mock":
                with self._active_lock:
                    self._active = self.devices.active_device
            return result

    def roam_tick(self) -> dict:
        # Do not let a scheduled roam delay or interrupt an input batch.
        if not self._command_lock.acquire(blocking=False):
            return {"ok": True, "changed": False, "reason": "input_busy"}
        try:
            if self._operator is not None:
                return {"ok": True, "changed": False, "reason": "operator_active"}
            return self.devices.tick()
        finally:
            self._command_lock.release()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "TargetService":
        env = os.environ if env is None else env
        mode = env.get("PEBBLE_MODE", "auto").strip().lower()
        if mode == "auto":
            hardware_env = ("PEBBLE_TARGETS_FILE", "PEBBLE_SERIAL_PORT", "PEBBLE_FRAME_PNG")
            mode = "serial" if any(env.get(key) for key in hardware_env) else "mock"
        filename_registry = env.get("PEBBLE_REGISTRY_FILE")
        if filename_registry == ":memory:":
            registry_path = None
        elif filename_registry:
            registry_path = Path(filename_registry).expanduser()
        else:
            if sys.platform == "win32":
                state_dir = Path(env.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
            elif sys.platform == "darwin":
                state_dir = Path.home() / "Library" / "Application Support"
            else:
                state_dir = Path(env.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
            registry_path = state_dir / "pebble" / f"devices-{mode}.json"
        options = {
            "hardware_channels": int(env.get("PEBBLE_HARDWARE_CHANNELS", "4")),
            "active_limit": int(env["PEBBLE_ACTIVE_LIMIT"]) if env.get("PEBBLE_ACTIVE_LIMIT") else None,
            "paired_limit": int(env.get("PEBBLE_PAIRED_LIMIT", "256")),
            "registry_path": registry_path,
        }
        if mode != "serial":
            return cls(mode, **options)
        filename = env.get("PEBBLE_TARGETS_FILE")
        config_dir = Path(".")
        raw_config = {}
        if filename:
            path = Path(filename)
            config_dir = path.absolute().parent
            raw_config = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw_config, dict) or any(not isinstance(value, dict) for value in raw_config.values()):
                raise ValueError("PEBBLE_TARGETS_FILE must map target IDs to configuration objects")
        defaults = {}
        if port := env.get("PEBBLE_SERIAL_PORT"):
            defaults["serial_port"] = port
        if baudrate := env.get("PEBBLE_SERIAL_BAUD"):
            defaults["baudrate"] = int(baudrate)
        if frame_png := env.get("PEBBLE_FRAME_PNG"):
            defaults["frame_png"] = str(Path(frame_png).absolute())
        if defaults:
            raw_config["ios"] = defaults | raw_config.get("ios", {})
        return cls(mode, {key: SerialConfig.model_validate(value) for key, value in raw_config.items()}, config_dir, **options)

    def _target(self, target_id: str) -> Target:
        if target_id not in self._targets:
            raise BridgeError(404, f"Unknown target: {target_id}")
        return self._targets[target_id]

    def list_targets(self) -> dict:
        with self._command_lock:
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
                effect = "uart_drained" if isinstance(target.channel, GatewayChannel) else "uart_submitted"
        with self._active_lock:
            self._active = target.info.id
        self.devices.active_device = target.info.id
        self.devices.touch(target.info.id)
        if self.companions is not None and self.devices.record(target.info.id).auto_cast:
            self.companions.queue(target.info.id, "start_cast", automatic=True)
        return effect

    def switch(self, target_id: str) -> dict:
        with self._command_lock:
            self._check_operator(None)
            if self.mode == "mock":
                self.devices.connect(target_id, select=True)
            self._select(self._target(target_id), legacy=True)
        return {"ok": True, "active_target": target_id}

    def channel_for_target(self, target_id: str) -> int | None:
        with self._command_lock:
            return next((number for number, name in self._channel_targets.items() if name == target_id), None)

    def _channel(self, number: int) -> Target | None:
        if number not in range(1, self.devices.hardware_channels + 1):
            raise BridgeError(404, "Unknown channel for this installed SKU")
        if number > self.devices.active_limit:
            return None
        name = self._channel_targets.get(number)
        return self._target(name) if name is not None else None

    def check_channel_target(self, number: int, expected_target_id: str | None):
        """Caller holds the command lock through this check and the operation."""
        if expected_target_id is not None:
            target = self._channel(number)
            actual = target.info.id if target is not None else None
            if actual != expected_target_id:
                raise BridgeError(409, "Channel assignment changed; refresh the target before sending input")

    def demo_template(self, target_id: str) -> str:
        frame = self._target(target_id).frame_source
        if not isinstance(frame, MockScreen):
            raise BridgeError(409, "The demo planner requires a simulated screen")
        return frame.target

    def channel_target(self, number: int) -> str:
        target = self._channel(number)
        if target is None:
            raise BridgeError(503, f"CH{number} is not mapped to a target")
        return target.info.id

    def list_channels(self) -> dict:
        with self._command_lock:
            gateways = {}
            for port, transport in self._channels.items():
                if isinstance(transport, USBController):
                    try:
                        gateways[port] = transport.status()
                    except BridgeError as exc:
                        gateways[port] = {"version": 1, "available": False, "local_only": True,
                            "source": "esp_gpio_latch", "ble_ack": False, "error": str(exc)}
            def describe(number: int) -> dict:
                target = self._channel(number)
                info = target.info if target is not None else None
                reasons = {"power": NO_POWER, "disconnect": NO_DISCONNECT}
                gateway, power = None, None
                if target is None:
                    for control in ("switch", "frame", "hid", "pair"):
                        reasons[control] = "No target is configured for this physical channel."
                else:
                    if target.frame_source is None:
                        reasons["frame"] = "No display capture path is configured."
                    if self.mode == "serial" and target.channel is None:
                        reasons["hid"] = "No HID v1 UART is configured."
                    if not target.direct_ch58x and not isinstance(target.channel, GatewayChannel):
                        reasons["pair"] = NO_PAIR
                    if isinstance(target.channel, GatewayChannel):
                        gateway = gateways[target.channel.port]
                        if not gateway["available"]:
                            reasons.update({key: gateway["error"] for key in ("hid", "pair", "power")})
                        elif gateway["faulted"]:
                            reasons.update({key: "ESP UART/GPIO fault is latched." for key in ("hid", "pair", "power")})
                        elif number > gateway["qualified_channels"] or number > gateway["active_limit"]:
                            reasons.update({key: "Channel is disabled by the local board/power profile." for key in ("hid", "pair", "power")})
                            power = bool(gateway["powered_mask"] & (1 << (number - 1)))
                        else:
                            reasons.pop("power", None)
                            power = bool(gateway["powered_mask"] & (1 << (number - 1)))
                            if not gateway["ready_mask"] & (1 << (number - 1)):
                                reasons.update({key: "Radio is off or its startup guard has not elapsed." for key in ("hid", "pair")})
                result = {
                    "id": number, "label": f"CH{number}", "target_id": info.id if info else None,
                    "target_name": info.name if info else None, "enabled": number <= self.devices.active_limit,
                    "width": info.width if info else None, "height": info.height if info else None,
                    "power_enabled": power, "connected": None,
                    "capabilities": {key: key not in reasons for key in ("switch", "frame", "hid", "power", "pair", "disconnect")},
                    "reasons": reasons,
                }
                if gateway is not None:
                    result["gateway"] = gateway
                return result

            with self._active_lock:
                active = self.channel_for_target(self._active)
            return {"mode": self.mode, "active_channel": active, "channels": [describe(n) for n in range(1, self.devices.hardware_channels + 1)]}

    def switch_channel(self, number: int, operator: object | None = None, *, expected_target_id: str | None = None) -> dict:
        with self._command_lock:
            self._check_operator(operator)
            self.check_channel_target(number, expected_target_id)
            effect = self._select(self._target(self.channel_target(number)))
        return {"ok": True, "active_channel": number, "effect": effect}

    def pair_channel(self, number: int, *, expected_target_id: str | None = None) -> dict:
        with self._command_lock:
            self._check_operator(None)
            self.check_channel_target(number, expected_target_id)
            target = self._channel(number)
            if target is None or not (target.direct_ch58x or isinstance(target.channel, GatewayChannel)):
                raise BridgeError(501, NO_PAIR)
            self._apply(target, StartPairing(action="start_pairing"))
        return {"ok": True, "channel_id": number, "effect": "uart_drained" if isinstance(target.channel, GatewayChannel) else "uart_submitted"}

    def power_channel(self, number: int, enabled: bool, *, expected_target_id: str | None = None) -> dict:
        with self._command_lock:
            self._check_operator(None)
            self.check_channel_target(number, expected_target_id)
            target = self._channel(number)
            if target is None or not isinstance(target.channel, GatewayChannel):
                raise BridgeError(501, NO_POWER)
            state = target.channel.controller.power(target.channel.number, enabled)
            return {"ok": True, "channel_id": number, "power_enabled": bool(state["powered_mask"] & (1 << (number - 1))),
                "connected": None, "gateway": state, "effect": "local_power_changed"}

    def reject_control(self, number: int, control: str):
        self._channel(number)
        raise BridgeError(501, NO_POWER if control == "power" else NO_DISCONNECT)

    def channel_frame(self, number: int) -> bytes:
        return self.frame(self.channel_target(number))

    def active_frame(self) -> bytes:
        with self._command_lock:
            with self._active_lock:
                channel = self.channel_for_target(self._active)
            if channel is None:
                raise BridgeError(503, "No active channel is configured")
            return self.channel_frame(channel)

    def channel_action(self, number: int, action: HIDAction, operator: object | None = None, *, expected_target_id: str | None = None) -> dict:
        with self._command_lock:
            self._check_operator(operator)
            self.check_channel_target(number, expected_target_id)
            device_id = self.channel_target(number)
            target = self._target(device_id)
            result = self._apply(target, action)
            self.devices.touch(device_id)
            effect = "simulated" if self.mode == "mock" else "uart_drained" if isinstance(target.channel, GatewayChannel) else "uart_submitted"
        result.pop("target_id")
        return result | {"channel_id": number, "effect": effect}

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
            if self.mode == "mock" and self.devices.channel_for(target_id) is None:
                self.devices.connect(target_id)
                with self._active_lock:
                    self._active = self.devices.active_device
            result = self._apply(self._target(target_id), action)
            self.devices.touch(target_id)
            return result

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
                if name == "select_slot" and body["slot"] >= target.bond_capacity:
                    raise ValueError(f"slot {body['slot']} exceeds configured radio bond capacity {target.bond_capacity}")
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
