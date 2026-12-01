"""On-demand Wayland capture using the desktop ScreenCast portal and PipeWire.

The resident companion does not import this module. The desktop owns source
selection and consent; the server cannot supply a source or a pipeline.
"""

import argparse
import asyncio
from contextlib import suppress
from fractions import Fraction
import logging
import os
from pathlib import Path
import secrets
import shutil
import signal
import tempfile

from .client import endpoint_url
from .webrtc_sender import send_track

PORTAL = "org.freedesktop.portal.Desktop"
DESKTOP = "/org/freedesktop/portal/desktop"
SCREENCAST = "org.freedesktop.portal.ScreenCast"
REQUEST = "org.freedesktop.portal.Request"
SESSION = "org.freedesktop.portal.Session"


def unwrap(value):
    return value.value if hasattr(value, "value") else value


def save_restore_token(path: Path, token: str):
    if not isinstance(token, str) or not token or len(token.encode()) > 4096:
        raise ValueError("invalid portal restore token")
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".portal-", delete=False) as stream:
            pending = Path(stream.name)
            os.chmod(pending, 0o600)
            stream.write(token)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


class PortalSession:
    def __init__(self, stopped: asyncio.Event, *, restore_file: Path | None = None,
                 timeout: float = 60):
        self.stopped, self.restore_file, self.timeout = stopped, restore_file, timeout
        self.bus = None
        self.handle = None
        self.fd = None
        self.owner = None
        self.closed_match = None
        self.closing = False

    async def call(self, interface, member, signature="", body=None, *, path=DESKTOP,
                   destination=PORTAL):
        from dbus_next import Message, MessageType

        async with asyncio.timeout(self.timeout):
            reply = await self.bus.call(Message(destination=destination, path=path,
                interface=interface, member=member, signature=signature, body=body or []))
        if reply.message_type == MessageType.ERROR:
            raise RuntimeError(f"Desktop portal {member} failed: {reply.error_name}")
        return reply

    async def match(self, rule, add=True):
        return await self.call("org.freedesktop.DBus", "AddMatch" if add else "RemoveMatch",
                              "s", [rule], path="/org/freedesktop/DBus",
                              destination="org.freedesktop.DBus")

    async def request(self, member, signature, body, options=None):
        from dbus_next import MessageType, Variant

        token = "pebble_" + secrets.token_hex(16)
        sender = self.bus.unique_name[1:].replace(".", "_")
        path = f"{DESKTOP}/request/{sender}/{token}"
        rule = f"type='signal',sender='{self.owner}',path='{path}',interface='{REQUEST}',member='Response'"
        answer = asyncio.get_running_loop().create_future()

        def response(message):
            if (not self.closing and message.message_type == MessageType.SIGNAL and message.sender == self.owner
                    and message.path == path and message.interface == REQUEST
                    and message.member == "Response" and not answer.done()):
                if len(message.body) == 2 and isinstance(message.body[1], dict):
                    answer.set_result(message.body)
                else:
                    answer.set_exception(ValueError("invalid portal response"))

        self.bus.add_message_handler(response)
        added = False
        completed = False
        try:
            await self.match(rule)
            added = True
            opts = dict(options or {}, handle_token=Variant("s", token))
            reply = await self.call(SCREENCAST, member, signature + "a{sv}", [*body, opts])
            if reply.body != [path]:
                raise RuntimeError("desktop portal does not support predictable request handles")
            async with asyncio.timeout(self.timeout):
                code, result = await answer
            completed = True
            if code != 0:
                raise PermissionError("Screen sharing was cancelled or denied by the desktop")
            return result
        finally:
            if not completed:
                with suppress(Exception):
                    async with asyncio.timeout(2):
                        await self.call(REQUEST, "Close", path=path)
            self.bus.remove_message_handler(response)
            if added:
                with suppress(Exception):
                    async with asyncio.timeout(2):
                        await self.match(rule, False)

    async def start(self):
        from dbus_next import MessageType, Variant
        from dbus_next.aio import MessageBus

        self.bus = await MessageBus(negotiate_unix_fd=True).connect()
        properties = (await self.call("org.freedesktop.DBus.Properties", "GetAll", "s", [SCREENCAST])).body[0]
        self.owner = (await self.call("org.freedesktop.DBus", "GetNameOwner", "s", [PORTAL],
            path="/org/freedesktop/DBus", destination="org.freedesktop.DBus")).body[0]
        session_token = "pebble_" + secrets.token_hex(16)
        sender = self.bus.unique_name[1:].replace(".", "_")
        # Keep the predicted handle for cleanup even if CreateSession is cancelled.
        self.handle = f"{DESKTOP}/session/{sender}/{session_token}"
        result = await self.request("CreateSession", "", [], {"session_handle_token": Variant("s", session_token)})
        actual = unwrap(result.get("session_handle"))
        if actual != self.handle:
            raise RuntimeError("desktop returned an unexpected capture session")

        def closed(message):
            if (not self.closing and message.message_type == MessageType.SIGNAL and message.sender == self.owner
                    and message.path == self.handle and message.interface == SESSION
                    and message.member == "Closed"):
                self.stopped.set()

        self.closed_handler = closed
        self.bus.add_message_handler(closed)
        self.closed_match = f"type='signal',sender='{self.owner}',path='{self.handle}',interface='{SESSION}',member='Closed'"
        await self.match(self.closed_match)
        types = int(unwrap(properties.get("AvailableSourceTypes", 1))) & 3
        if not types:
            raise RuntimeError("desktop offers no monitor or window capture source")
        options = {"types": Variant("u", types), "multiple": Variant("b", False)}
        if int(unwrap(properties.get("AvailableCursorModes", 0))) & 2:
            options["cursor_mode"] = Variant("u", 2)
        if self.restore_file is not None:
            if int(unwrap(properties.get("version", 1))) < 4:
                raise RuntimeError("persistent capture requires ScreenCast portal version 4 or newer")
            options["persist_mode"] = Variant("u", 2)
            if self.restore_file.exists():
                token = self.restore_file.read_bytes()
                if not 0 < len(token) <= 4096 or self.restore_file.stat().st_mode & 0o077:
                    raise ValueError("portal restore token must be private and at most 4096 bytes")
                options["restore_token"] = Variant("s", token.decode("utf-8"))
        await self.request("SelectSources", "o", [self.handle], options)
        result = await self.request("Start", "os", [self.handle, ""])
        streams = unwrap(result.get("streams"))
        if not isinstance(streams, list) or len(streams) != 1 or len(streams[0]) != 2:
            raise ValueError("desktop must grant exactly one capture stream")
        node, metadata = streams[0]
        serial = unwrap(metadata.get("pipewire-serial"))
        if type(node) is not int or not 0 < node < 2**32:
            raise ValueError("invalid PipeWire node ID")
        if serial is not None and (type(serial) is not int or not 0 < serial < 2**64):
            raise ValueError("invalid PipeWire object serial")
        if self.restore_file is not None:
            replacement = unwrap(result.get("restore_token"))
            if replacement:
                save_restore_token(self.restore_file, replacement)
            else:
                # Tokens are single use. Do not reuse a stale one if persistence
                # was refused for the replacement session.
                self.restore_file.unlink(missing_ok=True)
        reply = await self.call(SCREENCAST, "OpenPipeWireRemote", "oa{sv}", [self.handle, {}])
        try:
            index = reply.body[0]
            if type(index) is not int or not 0 <= index < len(reply.unix_fds):
                raise ValueError("desktop did not supply a PipeWire descriptor")
            self.fd = os.dup(reply.unix_fds[index])
        finally:
            for fd in reply.unix_fds:
                os.close(fd)
        return node, serial

    async def close(self):
        self.closing = True
        if self.bus is not None:
            if self.handle is not None:
                with suppress(Exception):
                    async with asyncio.timeout(2):
                        await self.call(SESSION, "Close", path=self.handle)
            if self.closed_match is not None:
                self.bus.remove_message_handler(self.closed_handler)
            self.bus.disconnect()
            self.bus = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def pipeline(fd, node, serial, width, height, fps):
    if any(type(value) is not int for value in (fd, node, width, height, fps)):
        raise ValueError("capture parameters must be integers")
    if fd < 0 or not 0 < node < 2**32 or not 64 <= width <= 4096 or not 64 <= height <= 2160 or not 1 <= fps <= 30:
        raise ValueError("capture dimensions, frame rate or descriptor out of range")
    if serial is not None and (type(serial) is not int or not 0 < serial < 2**64):
        raise ValueError("invalid PipeWire object serial")
    # v6 portals provide a serial which cannot be reused for another source.
    target = f"target-object={serial}" if serial is not None else f"path={node}"
    return ["gst-launch-1.0", "-q", "pipewiresrc", f"fd={fd}", target, "do-timestamp=true", "!",
            "queue", "max-size-buffers=2", "max-size-bytes=0", "max-size-time=0", "leaky=downstream", "!",
            "videoconvert", "!", "videoscale", "add-borders=true", "!", "videorate", "!",
            f"video/x-raw,format=RGBA,width={width},height={height},framerate={fps}/1,pixel-aspect-ratio=1/1", "!",
            "fdsink", "fd=1", "sync=false"]


async def open_track(fd, node, serial, width, height, fps):
    import av
    from aiortc import VideoStreamTrack
    from aiortc.mediastreams import MediaStreamError

    command = pipeline(fd, node, serial, width, height, fps)
    if not shutil.which(command[0]):
        raise RuntimeError("install GStreamer tools and the PipeWire, videoconvert, videoscale and videorate plugins")
    process = await asyncio.create_subprocess_exec(*command, pass_fds=(fd,), stdout=asyncio.subprocess.PIPE)

    class PipeWireTrack(VideoStreamTrack):
        def __init__(self):
            super().__init__()
            self.pts = 0

        async def recv(self):
            if self.readyState != "live":
                raise MediaStreamError
            try:
                async with asyncio.timeout(10):
                    data = await process.stdout.readexactly(width * height * 4)
            except (asyncio.IncompleteReadError, TimeoutError) as exc:
                self.stop()
                raise MediaStreamError from exc
            frame = av.VideoFrame(width, height, format="rgba")
            plane = frame.planes[0]
            row_size = width * 4
            if plane.line_size == row_size and plane.buffer_size == len(data):
                plane.update(data)
            else:
                # FFmpeg may align rows more widely than GStreamer's RGBA
                # wire buffer. Preserve each row rather than shifting pixels.
                padded = bytearray(plane.buffer_size)
                source = memoryview(data)
                for row in range(height):
                    padded[row * plane.line_size:row * plane.line_size + row_size] = source[row * row_size:(row + 1) * row_size]
                plane.update(padded)
            frame.pts, frame.time_base = self.pts, Fraction(1, fps)
            self.pts += 1
            return frame

        def stop(self):
            super().stop()
            if process.returncode is None:
                with suppress(ProcessLookupError):
                    process.terminate()

        async def close(self):
            self.stop()
            try:
                # Drain buffered pixels as well as reaping the child. Waiting
                # without reading a full stdout pipe can leave pipe transports
                # paused even after the child has received SIGTERM.
                await asyncio.wait_for(process.communicate(), 2)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.communicate()

    return PipeWireTrack()


async def run_capture(url, *, token="", width=1280, height=720, fps=10, duration=3600,
                      restore_file=None, stopped=None):
    stopped = stopped or asyncio.Event()
    portal = PortalSession(stopped, restore_file=restore_file)
    forwarding = False
    finishing = False

    async def capture():
        nonlocal forwarding, finishing
        track = None
        try:
            node, serial = await portal.start()
            if stopped.is_set():
                return
            track = await open_track(portal.fd, node, serial, width, height, fps)
            forwarding = True
            await send_track(url, track, token=token, duration=duration, stopped=stopped)
        finally:
            finishing = True
            try:
                if track is not None:
                    await track.close()
            finally:
                await portal.close()

    if stopped.is_set():
        return
    task = asyncio.create_task(capture())
    stopper = asyncio.create_task(stopped.wait())
    try:
        await asyncio.wait((task, stopper), return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            await task  # Preserve media/portal errors as a nonzero CLI exit.
        else:
            # Portal setup has no external-stop waiter; the media sender does.
            # Let a sender already draining or closing finish its cleanup.
            if not forwarding and not finishing:
                task.cancel()  # Includes consent UI in CreateSession/Start.
            with suppress(asyncio.CancelledError):
                await task
    finally:
        task.cancel()
        stopper.cancel()
        await asyncio.gather(task, stopper, return_exceptions=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offer-url", required=True)
    parser.add_argument("--token-file", type=Path)
    parser.add_argument("--restore-token-file", type=Path)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.add_argument("--fps", type=int, default=10)
    parser.add_argument("--duration", type=float, default=3600)
    parser.add_argument("--allow-insecure-http", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        url = endpoint_url(args.offer_url, args.allow_insecure_http)
        pipeline(0, 1, None, args.width, args.height, args.fps)
        if not 1 <= args.duration <= 86400:
            raise ValueError("duration must be 1..86400 seconds")
        token = args.token_file.read_text(encoding="ascii").strip() if args.token_file else ""
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    async def run():
        stopped = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stopped.set)
        await run_capture(url, token=token, width=args.width,
            height=args.height, fps=args.fps, duration=args.duration,
            restore_file=args.restore_token_file, stopped=stopped)

    try:
        asyncio.run(run())
    except ImportError:
        parser.error("install pebble-companion[wayland] for portal capture")
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        parser.exit(1, f"Wayland capture failed: {exc}\n")


if __name__ == "__main__":
    main()
