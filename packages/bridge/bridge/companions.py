"""Authenticated outbound-poll control for locally enrolled casting companions.

A token grants only its device's finite start/stop mailbox. Command bodies never
contain executable names, command lines, URLs, or credentials for other devices.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from pathlib import Path
from threading import RLock
from typing import Literal

from pydantic import Field

from .actions import Input
from .devices import DeviceID, atomic_json
from .errors import BridgeError


class CompanionCapabilities(Input):
    casting: bool
    platform: str = Field(max_length=80)


class CompanionSession(Input):
    state: Literal["idle", "running", "error"]
    request_id: str | None = Field(default=None, max_length=128)
    detail: str = Field(default="", max_length=500)


class CompanionPoll(Input):
    instance_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    capabilities: CompanionCapabilities
    session: CompanionSession


class CompanionAck(Input):
    instance_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    command_id: str = Field(min_length=1, max_length=128)
    state: Literal["running", "stopped", "failed"]
    detail: str = Field(default="", max_length=500)


class CastCommand(Input):
    action: Literal["start", "stop"]


class Enrollment(Input):
    device_id: DeviceID
    token_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class EnrollmentStore(Input):
    version: Literal[1] = 1
    enrollments: list[Enrollment] = Field(max_length=4096)


class CompanionHub:
    def __init__(self, path: Path | None = None, clock=time.monotonic, wall_clock=time.time):
        self.path, self.clock, self.wall_clock, self.lock = path, clock, wall_clock, RLock()
        self.tokens: dict[str, str] = {}
        self.sessions: dict[str, dict] = {}
        self.pending: dict[str, dict] = {}
        self.completed: dict[str, str] = {}
        if path is not None and path.exists():
            if path.stat().st_size > 1024 * 1024:
                raise ValueError("companion enrollment store exceeds 1 MiB")
            loaded = EnrollmentStore.model_validate_json(path.read_text(encoding="utf-8"))
            self.tokens = {item.device_id: item.token_hash for item in loaded.enrollments}
            if len(self.tokens) != len(loaded.enrollments):
                raise ValueError("duplicate companion enrollment")

    def _save(self, tokens: dict[str, str]):
        if self.path is not None:
            atomic_json(self.path, EnrollmentStore(enrollments=[Enrollment(device_id=d, token_hash=h) for d, h in tokens.items()]).model_dump())

    def enroll(self, device_id: str) -> dict:
        with self.lock:
            if len(self.tokens) >= 4096 and device_id not in self.tokens:
                raise BridgeError(409, "Companion enrollment store is full")
            token = secrets.token_urlsafe(32)
            tokens = self.tokens | {device_id: hashlib.sha256(token.encode()).hexdigest()}
            self._save(tokens)
            self.tokens = tokens
            self.sessions.pop(device_id, None)
            self.pending.pop(device_id, None)
            self.completed.pop(device_id, None)
            return {"device_id": device_id, "token": token, "effect": "enrolled", "replaces_previous_token": True}

    def revoke(self, device_id: str):
        with self.lock:
            tokens = {d: value for d, value in self.tokens.items() if d != device_id}
            self._save(tokens)
            self.tokens = tokens
            self.sessions.pop(device_id, None)
            self.pending.pop(device_id, None)
            self.completed.pop(device_id, None)
            return {"ok": True, "device_id": device_id, "effect": "revoked"}

    def authenticate(self, device_id: str, authorization: str | None):
        prefix = "Bearer "
        if authorization is None or not authorization.startswith(prefix) or len(authorization) > 200:
            raise BridgeError(401, "Invalid companion credentials")
        actual = hashlib.sha256(authorization[len(prefix):].encode()).hexdigest()
        expected = self.tokens.get(device_id, "0" * 64)
        if not hmac.compare_digest(actual, expected) or device_id not in self.tokens:
            raise BridgeError(401, "Invalid companion credentials")

    def describe(self, device_id: str) -> dict:
        with self.lock:
            session = self.sessions.get(device_id)
            online = session is not None and self.clock() - session["seen_mono"] <= 20
            command = self.pending.get(device_id)
            if command is not None and command["action"] == "start_cast" and self.clock() - command["created"] > 20:
                self.pending.pop(device_id)
                command = None
            return {"enrolled": device_id in self.tokens, "online": online,
                    "capabilities": session["capabilities"] if session else {"casting": False, "platform": None},
                    "session": session["session"] if session else {"state": "idle", "detail": "No companion report"},
                    "last_seen": session["last_seen"] if session else None,
                    "pending": {k: command[k] for k in ("id", "action")} if command else None}

    def queue(self, device_id: str, action: str, *, automatic: bool = False) -> dict:
        with self.lock:
            if action not in {"start_cast", "stop_cast"}:
                raise BridgeError(422, "Unsupported companion action")
            status = self.describe(device_id)
            if not status["enrolled"] or (action == "start_cast" and (not status["online"] or not status["capabilities"]["casting"])):
                if automatic:
                    return {"ok": False, "effect": "companion_unavailable"}
                raise BridgeError(503, "An enrolled online companion with a local casting command is required")
            old = self.pending.get(device_id)
            if old is not None and old["action"] == action:
                return {"ok": True, "command": {key: old[key] for key in ("id", "action")}, "effect": "queued"}
            # One desired-state mailbox per device, never an unbounded backlog.
            # A stop supersedes an unacknowledged start; reconnect cannot execute
            # an old start after its short lease expires.
            command = {"id": secrets.token_hex(16), "action": action, "created": self.clock()}
            self.pending[device_id] = command
            return {"ok": True, "command": {key: command[key] for key in ("id", "action")}, "effect": "queued"}

    def poll(self, device_id: str, authorization: str | None, body: CompanionPoll) -> dict:
        with self.lock:
            self.authenticate(device_id, authorization)
            previous = self.sessions.get(device_id)
            now = self.clock()
            if previous and previous["instance_id"] != body.instance_id and now - previous["seen_mono"] <= 20:
                raise BridgeError(409, "Another live companion instance holds this device token")
            self.sessions[device_id] = body.model_dump() | {"last_seen": self.wall_clock(), "seen_mono": now}
            command = self.pending.get(device_id)
            if command is not None and command["action"] == "start_cast" and now - command["created"] > 20:
                self.pending.pop(device_id)
                command = None
            if command is not None:
                command = {key: command[key] for key in ("id", "action")}
            return {"command": command, "poll_after": 5}

    def ack(self, device_id: str, authorization: str | None, body: CompanionAck) -> dict:
        with self.lock:
            self.authenticate(device_id, authorization)
            session = self.sessions.get(device_id)
            if session is None or session["instance_id"] != body.instance_id or self.clock() - session["seen_mono"] > 20:
                raise BridgeError(409, "Acknowledgement instance does not own the current companion lease")
            command = self.pending.get(device_id)
            if command is None or command["id"] != body.command_id:
                if self.completed.get(device_id) == body.command_id:
                    return {"ok": True, "duplicate": True}
                raise BridgeError(409, "Acknowledgement does not match the pending command")
            expected = "running" if command["action"] == "start_cast" else "stopped"
            if body.state not in {expected, "failed"}:
                raise BridgeError(422, "Acknowledgement state does not match the requested action")
            self.pending.pop(device_id)
            self.completed[device_id] = body.command_id
            session = self.sessions.get(device_id)
            if session is not None:
                session["session"] = {"state": "running" if body.state == "running" else "error" if body.state == "failed" else "idle", "request_id": body.command_id, "detail": body.detail}
            return {"ok": True, "duplicate": False}
