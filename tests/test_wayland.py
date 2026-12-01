"""Portal wire protocol on a private D-Bus; no user's desktop is captured."""
import asyncio
import os
import shutil
import sys

import pytest
import pytest_asyncio

from pebble_companion import wayland


@pytest.fixture
def dbus_module():
    return pytest.importorskip("dbus_next")


@pytest_asyncio.fixture
async def desktop(monkeypatch, dbus_module, tmp_path):
    if not shutil.which("dbus-daemon"):
        if os.environ.get("PEBBLE_REQUIRE_PORTAL_TESTS") == "1":
            pytest.fail("the Linux CI job requires dbus-daemon")
        pytest.skip("private D-Bus daemon is unavailable")
    from dbus_next import Message, MessageType, Variant
    from dbus_next.aio import MessageBus

    daemon = await asyncio.create_subprocess_exec("dbus-daemon", "--session", "--nofork", "--print-address=1",
                                                  f"--address=unix:path={tmp_path / 'bus'}",
                                                  stdout=asyncio.subprocess.PIPE)
    address = (await asyncio.wait_for(daemon.stdout.readline(), 3)).decode().strip()
    if not address:
        await daemon.wait()
        if os.environ.get("PEBBLE_REQUIRE_PORTAL_TESTS") == "1":
            pytest.fail("the Linux CI job requires private Unix D-Bus sockets")
        pytest.skip("this executor cannot host a private Unix D-Bus socket")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", address)
    bus = await MessageBus(bus_address=address, negotiate_unix_fd=True).connect()
    await bus.request_name(wayland.PORTAL)
    read_fd, write_fd = os.pipe()
    state = {"calls": [], "deny": False, "silence": False, "silence_at": None, "bus": bus, "session": None}

    def handle(message):
        if message.message_type != MessageType.METHOD_CALL:
            return
        state["calls"].append((message.interface, message.member, message.body))
        if message.interface == "org.freedesktop.DBus.Properties":
            return Message.new_method_return(message, "a{sv}", [{"version": Variant("u", 6),
                "AvailableSourceTypes": Variant("u", 3), "AvailableCursorModes": Variant("u", 3)}])
        if message.member == "Close":
            if message.interface == wayland.SESSION:
                bus.send(Message.new_signal(message.path, wayland.SESSION, "Closed", "a{sv}", [{}]))
            return Message.new_method_return(message)
        if message.member == "OpenPipeWireRemote":
            return Message.new_method_return(message, "h", [0], unix_fds=[read_fd])
        if message.interface != wayland.SCREENCAST:
            return
        options = message.body[-1]
        sender = message.sender[1:].replace(".", "_")
        path = f"{wayland.DESKTOP}/request/{sender}/{options['handle_token'].value}"
        result = {}
        code = 0
        if message.member == "CreateSession":
            state["session"] = f"{wayland.DESKTOP}/session/{sender}/{options['session_handle_token'].value}"
            result["session_handle"] = Variant("s", state["session"])
        elif message.member == "Start":
            code = 1 if state["deny"] else 0
            result = {"streams": Variant("a(ua{sv})", [[42, {"pipewire-serial": Variant("t", 900001)}]]),
                      "restore_token": Variant("s", "replacement-token")}
        if message.member != state["silence_at"] and (message.member != "Start" or not state["silence"]):
            # Deliberately send before the method reply: subscription must
            # already exist, or the user-approved stream would be lost.
            bus.send(Message.new_signal(path, wayland.REQUEST, "Response", "ua{sv}", [code, result]))
        return Message.new_method_return(message, "o", [path])

    bus.add_message_handler(handle)
    state["write_fd"] = write_fd
    try:
        yield state
    finally:
        bus.disconnect()
        os.close(read_fd)
        os.close(write_fd)
        daemon.terminate()
        await asyncio.wait_for(daemon.wait(), 3)


@pytest.mark.asyncio
async def test_portal_response_race_unix_descriptor_rotation_and_close(desktop, tmp_path):
    from dbus_next import Message
    restored = tmp_path / "portal-token"
    wayland.save_restore_token(restored, "old-token")
    stopped = asyncio.Event()
    session = wayland.PortalSession(stopped, restore_file=restored, timeout=1)
    try:
        assert await session.start() == (42, 900001)
        descriptor = session.fd
        os.write(desktop["write_fd"], b"descriptor-transfer")
        assert os.read(descriptor, 19) == b"descriptor-transfer"
        opts = next(body[-1] for _, member, body in desktop["calls"] if member == "SelectSources")
        assert opts["restore_token"].value == "old-token"
        assert opts["multiple"].value is False
        assert restored.read_text() == "replacement-token"
        assert restored.stat().st_mode & 0o077 == 0
        desktop["bus"].send(Message.new_signal(desktop["session"], wayland.SESSION, "Closed", "a{sv}", [{}]))
        await asyncio.wait_for(stopped.wait(), 1)
    finally:
        await session.close()
    with pytest.raises(OSError):
        os.fstat(descriptor)
    assert any(interface == wayland.SESSION and member == "Close" for interface, member, _ in desktop["calls"])


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["deny", "silence"])
async def test_portal_denial_or_timeout_never_opens_capture(desktop, failure):
    desktop[failure] = True
    session = wayland.PortalSession(asyncio.Event(), timeout=.1)
    try:
        with pytest.raises(PermissionError if failure == "deny" else TimeoutError):
            await session.start()
    finally:
        await session.close()
    assert not any(member == "OpenPipeWireRemote" for _, member, _ in desktop["calls"])
    if failure == "silence":
        assert any(interface == wayland.REQUEST and member == "Close" for interface, member, _ in desktop["calls"])


@pytest.mark.asyncio
@pytest.mark.parametrize("member", ["CreateSession", "Start"])
async def test_portal_stop_cancels_pending_consent_over_real_dbus(desktop, monkeypatch, member):
    desktop["silence_at"] = member
    stopped = asyncio.Event()
    task = asyncio.create_task(wayland.run_capture("http://127.0.0.1/unused", stopped=stopped))
    async with asyncio.timeout(2):
        while not any(name == member for _, name, _ in desktop["calls"]):
            await asyncio.sleep(0.001)
    stopped.set()
    await asyncio.wait_for(task, 2)
    assert any(interface == wayland.REQUEST and name == "Close" for interface, name, _ in desktop["calls"])
    assert any(interface == wayland.SESSION and name == "Close" for interface, name, _ in desktop["calls"])
    assert not any(name == "OpenPipeWireRemote" for _, name, _ in desktop["calls"])


@pytest.mark.asyncio
async def test_local_session_close_does_not_request_external_stop(desktop):
    stopped = asyncio.Event()
    session = wayland.PortalSession(stopped)
    await session.start()
    await session.close()
    assert not stopped.is_set()


def test_pipeline_prefers_non_reusable_serial_and_validates_bounds():
    command = wayland.pipeline(4, 42, 900001, 1280, 720, 10)
    assert "target-object=900001" in command and "path=42" not in command
    assert "path=42" in wayland.pipeline(4, 42, None, 1280, 720, 10)
    for width, height, fps in ((True, 720, 10), (5000, 720, 10), (1280, -1, 10), (1280, 720, 31)):
        with pytest.raises(ValueError):
            wayland.pipeline(4, 42, None, width, height, fps)


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [64, 65])
async def test_capture_reads_whole_frames_and_reaps_child(monkeypatch, width):
    pytest.importorskip("aiortc")
    original = asyncio.create_subprocess_exec
    children = []

    async def producer(*command, **options):
        assert "target-object=900001" in command
        # A real pipe/process fixture, not PipeWire or a compositor claim.
        size = width * 64 * 4
        code = f"import sys,time;sys.stdout.buffer.write(bytes([17])*{size}+bytes([33])*{size});sys.stdout.flush();time.sleep(60)"
        child = await original(sys.executable, "-c", code, stdout=options["stdout"])
        children.append(child)
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", producer)
    monkeypatch.setattr(shutil, "which", lambda _: "/fixture/gst-launch-1.0")
    track = await wayland.open_track(0, 42, 900001, width, 64, 10)
    try:
        frames = [await track.recv(), await track.recv()]
        assert [frame.pts for frame in frames] == [0, 1]
        for frame, expected in zip(frames, (17, 33)):
            plane = frame.planes[0]
            data = bytes(plane)
            for row in range(64):
                assert data[row * plane.line_size:row * plane.line_size + width * 4] == bytes([expected]) * (width * 4)
    finally:
        await track.close()
    assert children[0].returncode is not None
    assert track.readyState == "ended"


@pytest.mark.asyncio
async def test_capture_close_drains_a_full_stdout_pipe(monkeypatch):
    pytest.importorskip("aiortc")
    original = asyncio.create_subprocess_exec
    children = []

    async def producer(*command, **options):
        code = "import sys,time;sys.stdout.buffer.write(b'x'*1048576);sys.stdout.flush();time.sleep(60)"
        child = await original(sys.executable, "-c", code, stdout=options["stdout"])
        children.append(child)
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", producer)
    monkeypatch.setattr(shutil, "which", lambda _: "/fixture/gst-launch-1.0")
    track = await wayland.open_track(0, 42, None, 64, 64, 10)
    child = children[0]
    try:
        # Reproduce the full-pipe shutdown case which a two-frame fixture
        # misses. This only inspects asyncio's buffered-byte count.
        async with asyncio.timeout(2):
            while len(child.stdout._buffer) < 131072:
                await asyncio.sleep(0.001)
    finally:
        await asyncio.wait_for(track.close(), 3)
    assert child.returncode is not None
    assert child.stdout.at_eof()
