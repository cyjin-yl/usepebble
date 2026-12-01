"""Remembered devices and transient radio leases are deliberately separate.

The registry stores identifiers and user policy, never BLE keys. A host record
does not prove that a CH58x has persisted a bond. The A0 transport cannot report
or select an arbitrary bond, so only mock mode currently allocates leases.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from threading import RLock
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from .actions import Input
from .errors import BridgeError

DeviceID = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$", max_length=64)]
RegistryLimit = Annotated[int, Field(strict=True, ge=1, le=4096)]
ChannelCount = Annotated[int, Field(strict=True, ge=1, le=4)]
NO_LINK_GATEWAY = "Pebble A0 has no acknowledged host BLE bond-selection/disconnect gateway; no radio connection was changed."


class DeviceRecord(Input):
    id: DeviceID
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["mobile", "desktop", "browser"] = "desktop"
    width: int = Field(default=1024, ge=1, le=8192)
    height: int = Field(default=640, ge=1, le=8192)
    pinned: bool = False
    auto_connect: bool = True
    auto_cast: bool = False


class DeviceUpdate(Input):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    pinned: bool | None = None
    auto_connect: bool | None = None
    auto_cast: bool | None = None


class ProductUpdate(Input):
    active_limit: ChannelCount | None = None
    paired_limit: RegistryLimit | None = None


class RoamingPolicy(Input):
    enabled: bool = True
    idle_seconds: float = Field(default=30.0, ge=1, le=86400, allow_inf_nan=False)
    min_dwell_seconds: float = Field(default=15.0, ge=1, le=86400, allow_inf_nan=False)


class RoamingUpdate(Input):
    enabled: bool | None = None
    idle_seconds: float | None = Field(default=None, ge=1, le=86400, allow_inf_nan=False)
    min_dwell_seconds: float | None = Field(default=None, ge=1, le=86400, allow_inf_nan=False)


class RegistryFile(Input):
    version: Literal[1] = 1
    hardware_channels: ChannelCount
    active_limit: ChannelCount
    paired_limit: RegistryLimit
    roaming: RoamingPolicy
    devices: list[DeviceRecord] = Field(max_length=4096)


def atomic_json(path: Path, value: dict):
    """Replace complete state; a failed write leaves the previous registry intact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
        # Persist the rename as well as the file contents on POSIX filesystems.
        if hasattr(os, "O_DIRECTORY"):
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        if temporary is not None:
            os.unlink(temporary)


class DeviceRegistry:
    """All calls use the same lock as HID commands; no mid-command reassignment."""

    def __init__(self, initial: list[DeviceRecord], *, mode: str, hardware_channels: int = 4,
                 active_limit: int | None = None, paired_limit: int = 256,
                 path: Path | None = None, lock: RLock | None = None,
                 transition: Callable[[int, str | None, str | None], None] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        # Reuse input validation even for environment and programmatic callers.
        checked = RegistryFile(hardware_channels=hardware_channels,
                               active_limit=hardware_channels if active_limit is None else active_limit,
                               paired_limit=paired_limit, roaming=RoamingPolicy(), devices=initial)
        self.mode, self.path, self.lock = mode, path, lock or RLock()
        self.clock, self.transition = clock, transition or (lambda *_: None)
        if path is not None and path.exists():
            try:
                if path.stat().st_size > 4 * 1024 * 1024:
                    raise ValueError("registry exceeds 4 MiB")
                loaded = RegistryFile.model_validate_json(path.read_text(encoding="utf-8"))
                if loaded.hardware_channels != hardware_channels:
                    raise ValueError("persisted hardware_channels differs from installed SKU")
                checked = loaded
            except (OSError, ValueError, ValidationError) as exc:
                raise ValueError(f"Invalid Pebble device registry: {exc}") from exc
        if checked.active_limit > hardware_channels:
            raise ValueError("active_limit cannot exceed fitted hardware_channels")
        if len(checked.devices) > checked.paired_limit:
            raise ValueError("registry contains more devices than paired_limit")
        if len({d.id for d in checked.devices}) != len(checked.devices):
            raise ValueError("duplicate device ID in registry")
        self.hardware_channels = hardware_channels
        self.active_limit, self.paired_limit = checked.active_limit, checked.paired_limit
        self.roaming = checked.roaming
        self.records = {d.id: d for d in checked.devices}
        self.assignments: dict[int, str] = {}
        self.active_device: str | None = None
        self.last_used: dict[str, float] = {}
        self.connected_at: dict[str, float] = {}
        self.last_visit: dict[str, float] = {}
        self.suppressed: set[str] = set()
        self.events: deque[dict] = deque(maxlen=64)
        if path is not None and not path.exists():
            self._save()

    def _save(self, *, records=None, active_limit=None, paired_limit=None, roaming=None):
        if self.path is not None:
            atomic_json(self.path, RegistryFile(
                hardware_channels=self.hardware_channels,
                active_limit=self.active_limit if active_limit is None else active_limit,
                paired_limit=self.paired_limit if paired_limit is None else paired_limit,
                roaming=self.roaming if roaming is None else roaming,
                devices=list((self.records if records is None else records).values()),
            ).model_dump())

    def record(self, device_id: str) -> DeviceRecord:
        try:
            return self.records[device_id]
        except KeyError as exc:
            raise BridgeError(404, f"Unknown device: {device_id}") from exc

    def capacity(self) -> dict:
        return {"paired_limit": self.paired_limit, "paired_count": len(self.records),
                "hardware_channels": self.hardware_channels, "active_limit": self.active_limit,
                "connected_count": len(self.assignments) if self.mode == "mock" else None,
                "record_kind": "host_registry", "verified_ble_bonds": None}

    def snapshot(self) -> dict:
        with self.lock:
            channels = {device: channel for channel, device in self.assignments.items()}
            return {
                "mode": self.mode, "active_device": self.active_device, "capacity": self.capacity(),
                "roaming": self.roaming.model_dump() | {"available": self.mode == "mock",
                    "reason": None if self.mode == "mock" else NO_LINK_GATEWAY},
                "capabilities": {"register": True, "connect": self.mode == "mock",
                    "disconnect": self.mode == "mock", "roam": self.mode == "mock"},
                "devices": [d.model_dump() | {"bond_state": "simulated" if self.mode == "mock" else "unverified",
                    "source": "host_registry", "connected": d.id in channels if self.mode == "mock" else None,
                    "channel": channels.get(d.id)} for d in self.records.values()],
                "events": list(self.events),
            }

    def register(self, record: DeviceRecord) -> dict:
        with self.lock:
            if record.id in self.records:
                raise BridgeError(409, "Device ID already exists")
            if len(self.records) >= self.paired_limit:
                raise BridgeError(409, "Registry is full; explicitly forget a device or increase paired_limit")
            proposed = self.records | {record.id: record}
            self._save(records=proposed)
            self.records = proposed
            return record.model_dump()

    def update(self, device_id: str, update: DeviceUpdate) -> dict:
        with self.lock:
            previous = self.record(device_id)
            values = update.model_dump(exclude_none=True)
            record = previous.model_copy(update=values)
            proposed = self.records | {device_id: record}
            self._save(records=proposed)
            self.records = proposed
            return record.model_dump()

    def forget(self, device_id: str):
        with self.lock:
            self.record(device_id)
            if device_id in self.assignments.values():
                raise BridgeError(409, "Disconnect the device before forgetting it")
            proposed = {key: value for key, value in self.records.items() if key != device_id}
            self._save(records=proposed)
            self.records = proposed
            self.last_used.pop(device_id, None)
            self.last_visit.pop(device_id, None)
            self.suppressed.discard(device_id)

    def _require_link_control(self):
        if self.mode != "mock":
            raise BridgeError(501, NO_LINK_GATEWAY)

    def touch(self, device_id: str):
        self.last_used[device_id] = self.clock()

    def _change(self, channel: int, device_id: str | None):
        old = self.assignments.get(channel)
        if old == device_id:
            return
        # Adapter must release every HID report and drain before disconnecting;
        # it must confirm detach before connecting another peer. Failure does
        # not commit the new assignment. A0 has no such adapter.
        self.transition(channel, old, device_id)
        now = self.clock()
        if old is not None:
            del self.assignments[channel]
            self.connected_at.pop(old, None)
            if self.active_device == old:
                self.active_device = None
        if device_id is not None:
            self.assignments[channel] = device_id
            self.connected_at[device_id] = self.last_used[device_id] = self.last_visit[device_id] = now
        self.events.append({"channel": channel, "from": old, "to": device_id, "effect": "simulated"})

    def connect(self, device_id: str, *, select: bool = False, automatic: bool = False) -> dict:
        with self.lock:
            self.record(device_id)
            self._require_link_control()
            if not automatic:
                self.suppressed.discard(device_id)
            channel = next((n for n, d in self.assignments.items() if d == device_id), None)
            if channel is None:
                channel = next((n for n in range(1, self.active_limit + 1) if n not in self.assignments), None)
                if channel is None:
                    now = self.clock()
                    candidates = [(n, d) for n, d in self.assignments.items()
                                  if not self.records[d].pinned and (not automatic or (
                                      d != self.active_device and now - self.last_used[d] >= self.roaming.idle_seconds
                                      and now - self.connected_at[d] >= self.roaming.min_dwell_seconds))]
                    if not candidates:
                        raise BridgeError(409, "All available channels are pinned, active, or inside the roaming dwell/idle window")
                    channel, _ = min(candidates, key=lambda item: (self.last_used.get(item[1], 0), item[0]))
                self._change(channel, device_id)
            if select:
                self.active_device = device_id
                self.touch(device_id)
            return {"ok": True, "device_id": device_id, "channel": channel,
                    "active_channel": self.channel_for(self.active_device), "effect": "simulated"}

    def channel_for(self, device_id: str | None) -> int | None:
        return next((n for n, d in self.assignments.items() if d == device_id), None)

    def disconnect(self, device_id: str) -> dict:
        with self.lock:
            self.record(device_id)
            self._require_link_control()
            channel = self.channel_for(device_id)
            if channel is not None:
                self._change(channel, None)
            self.suppressed.add(device_id)
            return {"ok": True, "device_id": device_id, "effect": "simulated"}

    def configure(self, update: ProductUpdate) -> dict:
        with self.lock:
            active = self.active_limit if update.active_limit is None else update.active_limit
            limit = self.paired_limit if update.paired_limit is None else update.paired_limit
            if active > self.hardware_channels:
                raise BridgeError(422, "active_limit cannot exceed fitted hardware_channels")
            if limit < len(self.records):
                raise BridgeError(409, "Explicitly forget devices before lowering paired_limit below the registry count")
            removed = [(n, d) for n, d in self.assignments.items() if n > active]
            if any(self.records[d].pinned for _, d in removed):
                raise BridgeError(409, "Unpin and disconnect devices on channels being disabled first")
            if removed:
                self._require_link_control()
            # Persist first so disk errors cannot disconnect working sessions.
            self._save(active_limit=active, paired_limit=limit)
            try:
                for channel, _ in removed:
                    self._change(channel, None)
            except Exception:
                self._save()  # Restore policy after a failed transition.
                raise
            self.active_limit, self.paired_limit = active, limit
            return self.capacity()

    def configure_roaming(self, policy: RoamingPolicy) -> dict:
        with self.lock:
            self._save(roaming=policy)
            self.roaming = policy
            return self.snapshot()["roaming"]

    def tick(self) -> dict:
        with self.lock:
            self._require_link_control()
            if not self.roaming.enabled:
                return {"ok": True, "changed": False, "reason": "disabled"}
            # Least recently visited first provides bounded round-robin fairness.
            candidates = [d.id for d in self.records.values() if d.auto_connect and d.id not in self.suppressed
                          and d.id not in self.assignments.values()]
            if not candidates:
                return {"ok": True, "changed": False, "reason": "no_waiting_devices"}
            device_id = min(candidates, key=lambda d: (self.last_visit.get(d, float("-inf")), d))
            try:
                result = self.connect(device_id, automatic=True)
            except BridgeError as exc:
                if exc.status != 409:
                    raise
                return {"ok": True, "changed": False, "reason": "no_idle_channel"}
            return result | {"changed": True}
