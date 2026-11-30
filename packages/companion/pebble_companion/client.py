"""Outbound, authenticated Pebble control; media is a separate on-demand process."""

from __future__ import annotations

import argparse
from collections import OrderedDict
from dataclasses import dataclass
import ipaddress
import json
import logging
import math
import os
from pathlib import Path
import platform
import random
import re
import signal
import ssl
import subprocess
import tempfile
import threading
import time
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
import uuid

LOG = logging.getLogger("pebble.companion")
MAX_RESPONSE = 65536
MAX_STATE = 131072
HISTORY_LIMIT = 256
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")


def number(value: object, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{name} must be a finite number in {low}..{high}")
    return float(value)


def endpoint_url(value: object, allow_insecure_http: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError("bridge_url must be a URL")
    parts = urlsplit(value)
    try:
        valid_port = parts.port is None or 1 <= parts.port <= 65535
    except ValueError:
        valid_port = False
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None or parts.password is not None or parts.query or parts.fragment or not valid_port:
        raise ValueError("bridge_url must be HTTP(S) without credentials, query or fragment")
    try:
        local = ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        local = parts.hostname.lower() == "localhost"
    if parts.scheme != "https" and not local and not allow_insecure_http:
        raise ValueError("use HTTPS outside loopback, or explicitly allow_insecure_http on a trusted private link")
    return value.rstrip("/")


@dataclass(frozen=True)
class Config:
    bridge_url: str
    device_id: str
    token_file: Path
    state_file: Path
    cast_argv: tuple[str, ...]
    poll_seconds: float = 5
    request_timeout: float = 5
    offline_timeout: float = 30
    max_cast_seconds: float = 3600
    min_start_interval: float = 10
    stop_grace: float = 3
    ca_file: str | None = None

    @classmethod
    def load(cls, path: Path) -> "Config":
        data = json.loads(path.read_text(encoding="utf-8"))
        keys = {"bridge_url", "device_id", "token_file", "state_file", "cast_argv", "poll_seconds", "request_timeout", "offline_timeout", "max_cast_seconds", "min_start_interval", "stop_grace", "ca_file", "allow_insecure_http"}
        if not isinstance(data, dict) or set(data) - keys:
            raise ValueError("unknown companion configuration field")
        for key in ("bridge_url", "device_id", "token_file", "state_file", "cast_argv"):
            if key not in data:
                raise ValueError(f"missing {key}")
        device = data["device_id"]
        if not isinstance(device, str) or len(device) > 64 or not IDENTIFIER.fullmatch(device):
            raise ValueError("device_id must be a simple identifier")
        insecure = data.get("allow_insecure_http", False)
        if not isinstance(insecure, bool):
            raise ValueError("allow_insecure_http must be a boolean")
        argv = data["cast_argv"]
        if not isinstance(argv, list) or not 1 <= len(argv) <= 128 or any(not isinstance(v, str) or not v or "\0" in v or len(v) > 4096 for v in argv):
            raise ValueError("cast_argv must be a nonempty local list of literal arguments")
        if not Path(argv[0]).is_absolute():
            raise ValueError("cast_argv[0] must name an absolute executable path")
        base = path.resolve().parent

        def local_path(key: str) -> Path:
            item = data[key]
            if not isinstance(item, str) or not item or "\0" in item:
                raise ValueError(f"{key} must be a local file path")
            return (base / Path(item).expanduser()).resolve()

        token_file, state_file = local_path("token_file"), local_path("state_file")
        if token_file == state_file or path.resolve() in {token_file, state_file}:
            raise ValueError("configuration, token and state must be different files")
        ca = str(local_path("ca_file")) if data.get("ca_file") is not None else None
        return cls(
            endpoint_url(data["bridge_url"], insecure), device, token_file, state_file, tuple(argv),
            number(data.get("poll_seconds", 5), "poll_seconds", 1, 60),
            number(data.get("request_timeout", 5), "request_timeout", 1, 10),
            number(data.get("offline_timeout", 30), "offline_timeout", 10, 300),
            number(data.get("max_cast_seconds", 3600), "max_cast_seconds", 1, 86400),
            number(data.get("min_start_interval", 10), "min_start_interval", 1, 300),
            number(data.get("stop_grace", 3), "stop_grace", 0.1, 10), ca,
        )

    def token(self) -> str:
        if os.name == "posix" and self.token_file.stat().st_mode & 0o077:
            raise ValueError("token_file must have mode 0600 or stricter")
        token = self.token_file.read_text(encoding="ascii").strip()
        if not 32 <= len(token) <= 4096 or any(ord(ch) < 33 or ord(ch) > 126 for ch in token):
            raise ValueError("token_file must contain a 32..4096 character bearer token")
        return token


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        # Do not forward the device's credential to another URL, including a downgrade.
        return None


class Transport:
    def __init__(self, config: Config):
        self.config = config
        self.authorization = f"Bearer {config.token()}"
        context = ssl.create_default_context(cafile=config.ca_file)
        self.opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPSHandler(context=context))

    def post(self, operation: str, payload: dict) -> dict:
        if operation not in {"poll", "ack"}:
            raise ValueError("unsupported companion endpoint")
        body = json.dumps(payload, separators=(",", ":")).encode()
        request = Request(
            f"{self.config.bridge_url}/api/companions/{self.config.device_id}/{operation}",
            data=body, method="POST",
            headers={"Authorization": self.authorization, "Content-Type": "application/json", "Accept": "application/json"},
        )
        with self.opener.open(request, timeout=self.config.request_timeout) as response:
            data = response.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise ValueError("bridge response is too large")
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError("bridge response must be an object")
        return result


class Journal:
    """Atomic, private command receipts; duplicate delivery cannot relaunch a process."""

    def __init__(self, path: Path):
        self.path = path
        self.receipts: OrderedDict[str, dict] = OrderedDict()
        if path.exists():
            if path.stat().st_size > MAX_STATE:
                raise ValueError("companion state is too large")
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("receipts"), list) or len(data["receipts"]) > HISTORY_LIMIT:
                raise ValueError("invalid companion state")
            for entry in data["receipts"]:
                if not isinstance(entry, dict) or set(entry) != {"command_id", "state", "detail"} or not isinstance(entry["command_id"], str) or not IDENTIFIER.fullmatch(entry["command_id"]) or entry["state"] not in {"running", "stopped", "failed"} or not isinstance(entry["detail"], str) or len(entry["detail"]) > 160:
                    raise ValueError("invalid companion command receipt")
                # A previous process is never assumed to survive a client restart.
                if entry["state"] == "running":
                    entry = {**entry, "state": "failed", "detail": "companion restarted; fresh start required"}
                self.receipts[entry["command_id"]] = entry

    def record(self, command_id: str, state: str, detail: str) -> dict:
        result = {"command_id": command_id, "state": state, "detail": detail[:160]}
        self.receipts[command_id] = result
        self.receipts.move_to_end(command_id)
        while len(self.receipts) > HISTORY_LIMIT:
            self.receipts.popitem(last=False)
        self.save()
        return result

    def stopped(self, detail: str):
        changed = False
        for command_id, entry in self.receipts.items():
            if entry["state"] == "running":
                self.receipts[command_id] = {**entry, "state": "failed", "detail": detail[:160]}
                changed = True
        if changed:
            self.save()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        pending = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, prefix=f".{self.path.name}.", delete=False) as out:
                pending = Path(out.name)
                json.dump({"version": 1, "receipts": list(self.receipts.values())}, out, separators=(",", ":"))
                out.flush()
                os.fsync(out.fileno())
            pending.replace(self.path)
            if os.name == "posix":
                directory = os.open(self.path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)


class SessionLock:
    """One foreground supervisor per state path, including under multiple autostarts."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.file = open(path, "a+b")
        try:
            if os.name == "posix":
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                self.file.seek(0)
                if not self.file.read(1):
                    self.file.write(b"\0")
                    self.file.flush()
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.file.close()
            raise ValueError("another companion is already using this state file") from None

    def close(self):
        self.file.close()


class CastProcess:
    def __init__(self, argv: tuple[str, ...], grace: float):
        self.argv, self.grace = argv, grace
        self.process: subprocess.Popen | None = None

    def start(self):
        if self.process is not None:
            raise RuntimeError("sender already started")
        options = {"start_new_session": True} if os.name == "posix" else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
        self.process = subprocess.Popen(self.argv, shell=False, stdin=subprocess.DEVNULL, **options)

    def poll(self) -> int | None:
        return self.process.poll() if self.process is not None else 0

    def stop(self):
        child, self.process = self.process, None
        if child is None:
            return
        if os.name == "posix":
            # The foreground sender may exit before its descendants; retain its process group.
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                child.wait(timeout=self.grace)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=self.grace)
        else:
            if child.poll() is None:
                try:
                    child.send_signal(signal.CTRL_BREAK_EVENT)
                    child.wait(timeout=self.grace)
                except (OSError, subprocess.TimeoutExpired):
                    # No shell: taskkill's fixed switches terminate this owned process tree.
                    executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
                    subprocess.run([str(executable), "/PID", str(child.pid), "/T", "/F"], check=False, timeout=self.grace + 2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=self.grace)


class Companion:
    def __init__(self, config: Config, transport=None, process_factory=CastProcess, clock: Callable[[], float] = time.monotonic):
        self.config, self.clock = config, clock
        self.transport = transport if transport is not None else Transport(config)
        self.journal = Journal(config.state_file)
        self.process_factory = process_factory
        self.instance_id = uuid.uuid4().hex
        self.process = None
        self.current_command: str | None = None
        self.started_at = 0.0
        self.last_start = -math.inf
        self.last_contact = clock()
        self.session = {"state": "idle", "detail": "ready"}
        if self.journal.receipts:
            self.session = {"state": "idle", "request_id": next(reversed(self.journal.receipts)),
                            "detail": "previous session ended; fresh start required"}

    def stop(self, detail: str):
        request_id = self.current_command or self.session.get("request_id")
        if self.process is not None:
            self.process.stop()
            self.process = None
        self.session = {"state": "idle", "detail": detail}
        if request_id is not None:
            # An expired/finished cast is not an untouched first poll. Preserve
            # the receipt ID so automatic selection does not restart it forever.
            self.session["request_id"] = request_id
        self.journal.stopped(detail)
        self.current_command = None

    def maintain(self):
        if self.process is None:
            return
        if self.process.poll() is not None:
            self.stop("sender exited; fresh start required")
        elif self.clock() - self.started_at >= self.config.max_cast_seconds:
            self.stop("maximum cast duration reached")
        elif self.clock() - self.last_contact >= self.config.offline_timeout:
            self.stop("bridge heartbeat expired")

    def execute(self, command: dict) -> dict:
        if not isinstance(command, dict) or set(command) != {"id", "action"} or not isinstance(command["id"], str) or not IDENTIFIER.fullmatch(command["id"]) or command["action"] not in {"start_cast", "stop_cast"}:
            raise ValueError("invalid casting command")
        command_id = command["id"]
        if command_id in self.journal.receipts:
            return self.journal.receipts[command_id]
        if command["action"] == "stop_cast":
            self.stop("requested stop")
            # Even a stop received while already idle is a deliberate desired
            # state. It must suppress first-poll automatic starts until a new select.
            self.session["request_id"] = command_id
            return self.journal.record(command_id, "stopped", "sender stopped")
        if self.process is not None:
            return self.journal.record(command_id, "running", "sender already running")
        if self.clock() - self.last_start < self.config.min_start_interval:
            return self.journal.record(command_id, "failed", "start rate limit; fresh request required")
        self.last_start = self.clock()
        # Persist before spawning: after a crash the same command cannot launch twice.
        self.journal.record(command_id, "failed", "start interrupted; fresh request required")
        process = self.process_factory(self.config.cast_argv, self.config.stop_grace)
        try:
            process.start()
        except (OSError, ValueError, RuntimeError):
            LOG.warning("Configured sender could not be started")
            self.session = {"state": "error", "detail": "configured sender unavailable"}
            return self.journal.record(command_id, "failed", "configured sender unavailable")
        self.process, self.current_command = process, command_id
        self.started_at = self.clock()
        self.session = {"state": "running", "request_id": command_id, "detail": "sender process started; media not verified"}
        return self.journal.record(command_id, "running", "sender process started; media not verified")

    def cycle(self) -> float:
        self.maintain()
        reply = self.transport.post("poll", {
            "instance_id": self.instance_id,
            "capabilities": {"casting": True, "platform": platform.system().lower()},
            "session": self.session,
        })
        if "command" not in reply:
            raise ValueError("bridge response has no command field")
        interval = number(reply.get("poll_after", self.config.poll_seconds), "poll_after", 1, 60)
        self.last_contact = self.clock()
        if reply["command"] is not None:
            receipt = self.execute(reply["command"])
            self.transport.post("ack", receipt | {"instance_id": self.instance_id})
        return min(interval, self.config.poll_seconds)

    def run(self, stopped: threading.Event):
        failures = 0
        try:
            while not stopped.is_set():
                try:
                    delay = self.cycle()
                    failures = 0
                except (HTTPError, URLError, OSError, ValueError, TimeoutError):
                    failures += 1
                    # Never log request objects, URLs with credentials, tokens or argv.
                    LOG.warning("Bridge poll/ack unavailable (attempt %d)", failures)
                    self.maintain()
                    delay = min(30.0, 2 ** min(failures - 1, 5)) + random.random()
                if self.process is not None:
                    # Wake before the lease or duration expires, even during backoff.
                    delay = min(delay, max(0.1, self.config.offline_timeout - (self.clock() - self.last_contact)), max(0.1, self.config.max_cast_seconds - (self.clock() - self.started_at)))
                stopped.wait(delay)
        finally:
            self.stop("companion stopping")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--check", action="store_true", help="validate local configuration without contacting the bridge or starting capture")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        config = Config.load(args.config)
        config.token()
        if not Path(config.cast_argv[0]).is_file():
            raise ValueError("configured sender executable does not exist")
        if args.check:
            Journal(config.state_file)
            print("Pebble companion configuration is valid; no capture started")
            return
        lock = SessionLock(config.state_file.with_name(config.state_file.name + ".lock"))
        try:
            client = Companion(config)
        except Exception:
            lock.close()
            raise
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    stopped = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda _signum, _frame: stopped.set())
    try:
        client.run(stopped)
    finally:
        lock.close()
