"""Run the tiny resident client, its bridge contract and optional real WebRTC media path."""

import asyncio
from dataclasses import replace
import importlib.util
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import sys
import threading
import time
from urllib.error import HTTPError

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "companion"))
from pebble_companion.client import (CastProcess, Companion, Config, HISTORY_LIMIT,
                                     Journal, SessionLock, Transport, endpoint_url)


@pytest.fixture
def config(tmp_path):
    token = tmp_path / "token"
    token.write_text("a" * 43)
    token.chmod(0o600)
    return Config("http://127.0.0.1:8030", "linux", token, tmp_path / "receipts.json",
                  (sys.executable, "-c", "import time; time.sleep(60)"), stop_grace=0.2)


class FakeProcess:
    instances = []

    def __init__(self, argv, grace):
        self.argv, self.grace = argv, grace
        self.exit_code = None
        self.stopped = False
        self.instances.append(self)

    def start(self):
        pass

    def stop(self):
        self.stopped = True
        self.exit_code = -15

    def poll(self):
        return self.exit_code


class FakeTransport:
    def __init__(self):
        self.command = None
        self.acks = []
        self.fail_ack = False

    def post(self, operation, payload):
        if operation == "poll":
            return {"command": self.command, "poll_after": 5}
        self.acks.append(payload)
        if self.fail_ack:
            raise OSError("lost response")
        return {"ok": True}


@pytest.fixture
def client(config):
    FakeProcess.instances = []
    now = [100.0]
    transport = FakeTransport()
    client = Companion(config, transport, FakeProcess, lambda: now[0])
    yield client, now, transport
    client.stop("test finished")


def test_configuration_uses_literal_absolute_local_command_and_private_token(config, tmp_path):
    path = tmp_path / "companion.json"
    data = {"bridge_url": config.bridge_url, "device_id": "linux", "token_file": "token", "state_file": "receipts.json", "cast_argv": list(config.cast_argv)}
    path.write_text(json.dumps(data))
    assert Config.load(path).token() == "a" * 43
    for mutation in ({"cast_argv": "python sender.py"}, {"cast_argv": ["python", "sender.py"]}, {"cast_argv": [sys.executable, "\0"]}, {"poll_seconds": True}, {"request_timeout": float("nan")}, {"device_id": "../other"}, {"state_file": "token"}, {"remote_command": "x"}):
        path.write_text(json.dumps(data | mutation))
        with pytest.raises(ValueError):
            Config.load(path)
    config.token_file.chmod(0o644)
    if os.name == "posix":
        with pytest.raises(ValueError, match="0600"):
            config.token()


def test_http_requires_loopback_or_explicit_private_link():
    assert endpoint_url("https://pebble.example/api/") == "https://pebble.example/api"
    assert endpoint_url("http://[::1]:8030") == "http://[::1]:8030"
    assert endpoint_url("http://10.0.0.1:8030", True) == "http://10.0.0.1:8030"
    for value in ("http://10.0.0.1:8030", "https://u:p@example.com", "https://example.com?q=x", "file:///tmp/control", "https://example.com:999999"):
        with pytest.raises(ValueError):
            endpoint_url(value)


def test_token_is_not_forwarded_on_http_redirect(config):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append((self.path, self.headers.get("Authorization")))
            self.send_response(307)
            self.send_header("Location", "/capture-token")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        transport = Transport(replace(config, bridge_url=f"http://127.0.0.1:{server.server_port}"))
        with pytest.raises(HTTPError) as exc:
            transport.post("poll", {})
        assert exc.value.code == 307
        assert requests == [("/api/companions/linux/poll", "Bearer " + "a" * 43)]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_retry_after_lost_ack_does_not_launch_twice(client):
    companion, _, transport = client
    transport.command = {"id": "start-1", "action": "start_cast"}
    transport.fail_ack = True
    with pytest.raises(OSError):
        companion.cycle()
    transport.fail_ack = False
    companion.cycle()
    assert len(FakeProcess.instances) == 1
    assert transport.acks[0] == transport.acks[1]
    assert transport.acks[-1]["state"] == "running"
    assert "media not verified" in transport.acks[-1]["detail"]


def test_restart_requires_new_start_command(config):
    journal = Journal(config.state_file)
    journal.record("old-start", "running", "sender started")
    FakeProcess.instances = []
    client = Companion(config, FakeTransport(), FakeProcess)
    result = client.execute({"id": "old-start", "action": "start_cast"})
    assert result["state"] == "failed"
    assert not FakeProcess.instances
    assert client.session["request_id"] == "old-start"


def test_restart_preserves_explicit_stop(config):
    Journal(config.state_file).record("stop-before-restart", "stopped", "sender stopped")
    companion = Companion(config, FakeTransport(), FakeProcess)
    assert companion.session == {"state": "idle", "request_id": "stop-before-restart",
                                 "detail": "previous session ended; fresh start required"}


def test_stop_updates_all_duplicate_running_receipts(client):
    companion, _, _ = client
    assert companion.execute({"id": "start-1", "action": "start_cast"})["state"] == "running"
    assert companion.execute({"id": "start-2", "action": "start_cast"})["state"] == "running"
    assert len(FakeProcess.instances) == 1
    assert companion.execute({"id": "stop-1", "action": "stop_cast"})["state"] == "stopped"
    assert FakeProcess.instances[0].stopped
    assert companion.execute({"id": "start-2", "action": "start_cast"})["state"] == "failed"
    assert len(FakeProcess.instances) == 1


def test_stop_while_idle_retains_explicit_desired_state(client):
    companion, _, _ = client
    companion.execute({"id": "stop-idle", "action": "stop_cast"})
    assert companion.session["request_id"] == "stop-idle"
    companion.stop("another idle cleanup")
    assert companion.session["request_id"] == "stop-idle"
    assert not FakeProcess.instances


def test_rate_limit_and_new_command_after_cooldown(client):
    companion, now, _ = client
    companion.execute({"id": "start-1", "action": "start_cast"})
    companion.execute({"id": "stop-1", "action": "stop_cast"})
    assert companion.execute({"id": "start-2", "action": "start_cast"})["state"] == "failed"
    now[0] += 11
    assert companion.execute({"id": "start-3", "action": "start_cast"})["state"] == "running"
    assert len(FakeProcess.instances) == 2


@pytest.mark.parametrize("kind", ["offline", "duration", "exit"])
def test_sender_lifetime_is_bounded(client, kind):
    companion, now, _ = client
    companion.execute({"id": "start-1", "action": "start_cast"})
    if kind == "offline":
        now[0] += companion.config.offline_timeout
    elif kind == "duration":
        now[0] += companion.config.max_cast_seconds
        companion.last_contact = now[0]
    else:
        FakeProcess.instances[-1].exit_code = 1
    companion.maintain()
    assert companion.process is None
    assert FakeProcess.instances[-1].stopped
    assert companion.session["state"] == "idle"


def test_remote_command_cannot_supply_arguments(client):
    companion, _, _ = client
    for command in ({"id": "x", "action": "start_cast", "argv": ["rm", "-rf", "/"]}, {"id": "../x", "action": "start_cast"}, {"id": "x", "action": "shell"}, [], None):
        with pytest.raises(ValueError):
            companion.execute(command)
    assert not FakeProcess.instances


def test_journal_is_bounded_and_reloadable_at_maximum_field_lengths(config):
    journal = Journal(config.state_file)
    for index in range(HISTORY_LIMIT + 2):
        journal.record(str(index).ljust(128, "x"), "failed", "x" * 160)
    restored = Journal(config.state_file)
    assert len(restored.receipts) == HISTORY_LIMIT
    assert not any(key.startswith("0x") for key in restored.receipts)
    assert config.state_file.stat().st_size < 131072
    if os.name == "posix":
        assert config.state_file.stat().st_mode & 0o077 == 0
    config.state_file.write_text("corrupt")
    with pytest.raises(ValueError):
        Journal(config.state_file)


def test_one_companion_per_state_path(tmp_path):
    first = SessionLock(tmp_path / "client.lock")
    try:
        with pytest.raises(ValueError, match="already"):
            SessionLock(tmp_path / "client.lock")
    finally:
        first.close()
    second = SessionLock(tmp_path / "client.lock")
    second.close()


def test_actual_child_uses_literal_argv_and_is_reaped(tmp_path):
    output = tmp_path / "args.json"
    literal = "$(touch SHOULD_NOT_EXIST); & echo nope"
    code = "import json,pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:])); time.sleep(60)"
    sender = CastProcess((sys.executable, "-c", code, str(output), literal), 0.2)
    sender.start()
    process = sender.process
    try:
        deadline = time.monotonic() + 3
        while not output.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert json.loads(output.read_text()) == [literal]
    finally:
        sender.stop()
    assert process.poll() is not None
    assert sender.process is None


def test_client_to_bridge_starts_and_stops_real_local_sender(config):
    from fastapi.testclient import TestClient
    from bridge.app import create_app
    from bridge.targets import TargetService

    with TestClient(create_app(TargetService()), base_url="http://127.0.0.1") as api:
        enrollment = api.post("/api/devices/linux/companion/enroll")
        assert enrollment.status_code == 201, enrollment.text
        config.token_file.write_text(enrollment.json()["token"])

        class Adapter:
            def post(self, operation, payload):
                result = api.post(f"/api/companions/linux/{operation}", json=payload, headers={"Authorization": "Bearer " + config.token()})
                assert result.status_code == 200, result.text
                return result.json()

        companion = Companion(config, Adapter())
        try:
            companion.cycle()
            queued = api.post("/api/devices/linux/cast", json={"action": "start"})
            assert queued.status_code == 200, queued.text
            companion.cycle()
            process = companion.process.process
            assert process.poll() is None
            companion.cycle()
            device = next(row for row in api.get("/api/devices").json()["devices"] if row["id"] == "linux")
            assert device["companion"]["session"]["state"] == "running"
            assert device["companion"]["pending"] is None
            assert api.post("/api/devices/linux/cast", json={"action": "stop"}).status_code == 200
            companion.cycle()
            assert companion.process is None
            assert process.poll() is not None
        finally:
            companion.stop("test finished")


def test_explicit_idle_stop_survives_poll_and_restart_until_next_channel_select(config):
    from fastapi.testclient import TestClient
    from bridge.app import create_app
    from bridge.targets import TargetService

    service = TargetService()
    app = create_app(service)
    now = [100.0]
    service.companions.clock = lambda: now[0]
    config = replace(config, device_id="ios")
    FakeProcess.instances = []
    with TestClient(app, base_url="http://127.0.0.1") as api:
        config.token_file.write_text(api.post("/api/devices/ios/companion/enroll").json()["token"])
        assert api.patch("/api/devices/ios", json={"auto_cast": True}).status_code == 200

        class Adapter:
            def post(self, operation, payload):
                response = api.post(f"/api/companions/ios/{operation}", json=payload,
                                    headers={"Authorization": "Bearer " + config.token()})
                assert response.status_code == 200, response.text
                return response.json()

        companion = Companion(config, Adapter(), FakeProcess)
        assert api.post("/api/devices/ios/cast", json={"action": "stop"}).status_code == 200
        companion.cycle()
        companion.cycle()
        assert not FakeProcess.instances
        companion.stop("client restarting")
        now[0] += 21
        companion = Companion(config, Adapter(), FakeProcess)
        try:
            companion.cycle()
            assert not FakeProcess.instances
            assert api.post("/api/channels/1/switch").status_code == 200
            companion.cycle()
            assert len(FakeProcess.instances) == 1
        finally:
            companion.stop("test finished")


@pytest.mark.skipif(importlib.util.find_spec("aiortc") is None, reason="optional companion[webrtc] dependency")
def test_optional_sender_negotiates_video_and_existing_receiver_publishes_png(tmp_path, monkeypatch):
    from aiohttp import web
    import av
    from PIL import Image
    from pebble_companion.webrtc_sender import send_video
    from receivers.webrtc import create_app as receiver_app
    import aioice.ice

    # Keep this test local and deterministic; CI containers may forbid interface
    # enumeration. Only address discovery is fixed; ICE, DTLS, RTP and PNG are real.
    monkeypatch.setattr(aioice.ice, "get_host_addresses", lambda **_: ["127.0.0.1"])

    source = tmp_path / "source.mkv"
    with av.open(str(source), "w") as container:
        stream = container.add_stream("mpeg4", rate=5)
        stream.width, stream.height, stream.pix_fmt = 160, 96, "yuv420p"
        for index in range(30):
            frame = av.VideoFrame.from_image(Image.new("RGB", (160, 96), "red" if index % 10 < 5 else "blue"))
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    destination = tmp_path / "screen.png"

    async def run():
        runner = web.AppRunner(receiver_app(destination, (160, 96), fps=5, token="receiver-token"))
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        stopped = asyncio.Event()
        task = asyncio.create_task(send_video(f"http://127.0.0.1:{port}/offer", str(source), token="receiver-token", duration=6, stopped=stopped, loop_file=True))
        colors = set()
        try:
            async with asyncio.timeout(15):
                while len(colors) < 2:
                    if task.done():
                        await task
                        pytest.fail("sender ended before changing PNG frames arrived")
                    if destination.exists():
                        with Image.open(destination) as image:
                            assert image.size == (160, 96)
                            rgb = image.convert("RGB").getpixel((80, 48))
                            colors.add("red" if rgb[0] > rgb[2] else "blue")
                    await asyncio.sleep(0.05)
            assert colors == {"red", "blue"}
        finally:
            stopped.set()
            try:
                await asyncio.wait_for(task, 5)
            finally:
                await runner.cleanup()
    asyncio.run(run())
