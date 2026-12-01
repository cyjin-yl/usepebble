"""Failure and cancellation paths around capture, SDP/ICE and portal setup."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from pebble_companion import wayland, webrtc_sender


@pytest.fixture
def peer_fixture(monkeypatch):
    aiortc = pytest.importorskip("aiortc")
    aiohttp = pytest.importorskip("aiohttp")

    class Peer:
        instances = []
        block_local = False
        auto_connect = True

        def __init__(self, config):
            self.handlers = {}
            self.connectionState = "new"
            self.localDescription = SimpleNamespace(type="offer", sdp="fixture offer")
            self.local_started = asyncio.Event()
            self.remote_set = asyncio.Event()
            self.closed = False
            self.close_cancelled = False
            self.local_cancelled = False
            self.instances.append(self)

        def on(self, name):
            def register(callback):
                self.handlers[name] = callback
                return callback
            return register

        def addTrack(self, track): self.track = track
        async def createOffer(self): return self.localDescription

        async def setLocalDescription(self, description):
            self.local_started.set()
            if self.block_local:
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.local_cancelled = True
                    raise

        async def setRemoteDescription(self, description):
            self.remote_set.set()
            if self.auto_connect:
                self.connectionState = "connected"
                await self.handlers["connectionstatechange"]()

        async def close(self):
            try:
                await asyncio.sleep(0.02)
                self.connectionState = "closed"
                await self.handlers["connectionstatechange"]()
                self.closed = True
            except asyncio.CancelledError:
                self.close_cancelled = True
                raise

    class Response:
        status = 200
        content = None
        def __init__(self): self.content = self
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def read(self, size): return json.dumps({"type": "answer", "sdp": "fixture answer"}).encode()

    class Session:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        def post(self, *args, **kwargs): return Response()

    monkeypatch.setattr(aiortc, "RTCPeerConnection", Peer)
    monkeypatch.setattr(aiohttp, "ClientSession", Session)
    return Peer, aiortc.VideoStreamTrack


async def created_peer(peer_class):
    async with asyncio.timeout(1):
        while not peer_class.instances:
            await asyncio.sleep(0)
    return peer_class.instances[0]


@pytest.mark.asyncio
async def test_duration_cleanup_never_becomes_external_stop(peer_fixture):
    peers, Track = peer_fixture
    stopped = asyncio.Event()
    track = Track()
    await webrtc_sender.send_track("http://fixture/offer", track, duration=0.01, stopped=stopped)
    peer = peers.instances[0]
    assert peer.closed and not peer.close_cancelled
    assert not stopped.is_set() and track.readyState == "ended"


@pytest.mark.asyncio
async def test_capture_failure_propagates_without_setting_user_stop(peer_fixture):
    peers, Track = peer_fixture
    stopped, track = asyncio.Event(), Track()
    task = asyncio.create_task(webrtc_sender.send_track("http://fixture/offer", track, stopped=stopped))
    peer = await created_peer(peers)
    await peer.remote_set.wait()
    track.stop()
    with pytest.raises(RuntimeError, match="Capture stream ended"):
        await asyncio.wait_for(task, 1)
    assert peer.closed and not stopped.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["local", "ice"])
async def test_external_stop_interrupts_handshake_promptly(peer_fixture, stage):
    peers, Track = peer_fixture
    peers.block_local = stage == "local"
    peers.auto_connect = stage != "ice"
    stopped, track = asyncio.Event(), Track()
    task = asyncio.create_task(webrtc_sender.send_track("http://fixture/offer", track, stopped=stopped))
    peer = await created_peer(peers)
    await (peer.local_started if stage == "local" else peer.remote_set).wait()
    stopped.set()
    await asyncio.wait_for(task, 1)
    assert peer.closed and not peer.close_cancelled and track.readyState == "ended"
    if stage == "local":
        assert peer.local_cancelled


@pytest.mark.asyncio
async def test_transport_failure_before_connection_does_not_wait_twenty_seconds(peer_fixture):
    peers, Track = peer_fixture
    peers.auto_connect = False
    stopped = asyncio.Event()
    task = asyncio.create_task(webrtc_sender.send_track("http://fixture/offer", Track(), stopped=stopped))
    peer = await created_peer(peers)
    await peer.remote_set.wait()
    peer.connectionState = "failed"
    await peer.handlers["connectionstatechange"]()
    with pytest.raises(RuntimeError, match="WebRTC transport failed"):
        await asyncio.wait_for(task, 1)
    assert peer.closed and not stopped.is_set()


@pytest.mark.asyncio
async def test_direct_task_cancellation_still_closes_peer(peer_fixture):
    peers, Track = peer_fixture
    peers.block_local = True
    track = Track()
    task = asyncio.create_task(webrtc_sender.send_track("http://fixture/offer", track))
    peer = await created_peer(peers)
    await peer.local_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert peer.closed and track.readyState == "ended"


@pytest.mark.asyncio
@pytest.mark.parametrize("member", ["CreateSession", "Start"])
@pytest.mark.parametrize("pending_method", [False, True])
async def test_stop_during_portal_request_closes_request_and_session(monkeypatch, member, pending_method):
    dbus = pytest.importorskip("dbus_next")
    stopped, requested = asyncio.Event(), asyncio.Event()
    session = wayland.PortalSession(stopped, timeout=30)
    calls = []

    class Bus:
        unique_name = ":1.12"
        handlers = []
        disconnected = False
        def add_message_handler(self, handler): self.handlers.append(handler)
        def remove_message_handler(self, handler): self.handlers.remove(handler)
        def disconnect(self): self.disconnected = True
        async def call(self, message):
            calls.append((message.interface, message.member, message.path))
            body = []
            if message.member == member:
                requested.set()
                if pending_method:
                    await asyncio.Event().wait()
                token = message.body[-1]["handle_token"].value
                body = [f"{wayland.DESKTOP}/request/1_12/{token}"]
            return SimpleNamespace(message_type=dbus.MessageType.METHOD_RETURN, body=body)

    bus = Bus()
    session.bus, session.owner = bus, ":1.99"
    session.handle = f"{wayland.DESKTOP}/session/1_12/pebble_pending"

    async def start():
        await session.request(member, "" if member == "CreateSession" else "os",
                              [] if member == "CreateSession" else [session.handle, ""])
        pytest.fail("silent portal request unexpectedly completed")

    session.start = start
    monkeypatch.setattr(wayland, "PortalSession", lambda *args, **kwargs: session)
    task = asyncio.create_task(wayland.run_capture("http://fixture/offer", stopped=stopped))
    await requested.wait()
    stopped.set()
    await asyncio.wait_for(task, 1)
    assert bus.disconnected and not bus.handlers
    assert any(interface == wayland.REQUEST and name == "Close" for interface, name, _ in calls)
    assert any(interface == wayland.SESSION and name == "Close" for interface, name, _ in calls)


@pytest.mark.asyncio
async def test_capture_shutdown_preserves_failure_and_always_closes_portal(monkeypatch):
    closed = []
    class Portal:
        fd = 1
        def __init__(self, *args, **kwargs): pass
        async def start(self): return 42, None
        async def close(self): closed.append("portal")
    class Track:
        async def close(self): closed.append("track"); raise OSError("capture teardown failed")
    async def open_track(*args): return Track()
    async def send_track(*args, **kwargs): raise RuntimeError("media failed")
    monkeypatch.setattr(wayland, "PortalSession", Portal)
    monkeypatch.setattr(wayland, "open_track", open_track)
    monkeypatch.setattr(wayland, "send_track", send_track)
    with pytest.raises(OSError, match="teardown"):
        await wayland.run_capture("http://fixture/offer")
    assert closed == ["track", "portal"]


def test_wayland_cli_media_failure_is_nonzero(monkeypatch):
    async def broken_capture(*args, **kwargs): raise RuntimeError("Capture stream ended")
    monkeypatch.setattr(wayland, "run_capture", broken_capture)
    monkeypatch.setattr("sys.argv", ["pebble-cast-wayland", "--offer-url", "http://127.0.0.1/offer"])
    with pytest.raises(SystemExit) as exc:
        wayland.main()
    assert exc.value.code == 1


def test_wayland_cli_explicit_stop_is_success(monkeypatch):
    async def stopped_capture(*args, **kwargs): return
    monkeypatch.setattr(wayland, "run_capture", stopped_capture)
    monkeypatch.setattr("sys.argv", ["pebble-cast-wayland", "--offer-url", "http://127.0.0.1/offer"])
    assert wayland.main() is None
