"""Optional receive-only WebRTC service: one video sender per target."""

import argparse
import asyncio
import hmac
import ipaddress
import logging
import os
from pathlib import Path
import re
import tempfile

from aiohttp import web
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from aiortc.mediastreams import MediaStreamError
from PIL import Image

LOG = logging.getLogger(__name__)


def publish_png(frame, destination: Path, size: tuple[int, int]) -> None:
    image = frame.to_image()
    if image.size != size:
        image = image.resize(size, Image.Resampling.BILINEAR)
    # Close the complete file before replacing it, with both paths on the same filesystem.
    pending = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent, prefix=f".{destination.stem}.", delete=False
        ) as tmp:
            pending = Path(tmp.name)
            image.save(tmp, format="PNG", compress_level=1)
            os.fchmod(tmp.fileno(), 0o644)
        pending.replace(destination)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


async def finish(awaitable):
    """Do not cancel an in-progress publication or aiortc's shutdown future."""
    task = asyncio.create_task(awaitable)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await task
        raise


class Receiver:
    def __init__(self, path: Path, size: tuple[int, int], fps: int, token: str):
        self.path = path
        self.size = size
        self.interval = 1 / fps
        self.authorization = f"Bearer {token}".encode() if token else None
        self.peer = None
        self.task = None

    async def offer(self, request: web.Request) -> web.Response:
        if self.authorization is not None and not hmac.compare_digest(
            request.headers.get("Authorization", "").encode(), self.authorization
        ):
            raise web.HTTPUnauthorized(headers={"WWW-Authenticate": "Bearer"})
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType(text="expected application/json")
        try:
            payload = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="invalid JSON") from None
        if (
            not isinstance(payload, dict)
            or payload.get("type") != "offer"
            or not isinstance(payload.get("sdp"), str)
            or not payload["sdp"].strip()
        ):
            raise web.HTTPBadRequest(text='expected {"type":"offer","sdp":"..."}')
        if self.peer is not None:
            raise web.HTTPConflict(text="this receiver already has a sender")

        peer = self.peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        tracks = []
        peer.on("track", tracks.append)
        try:
            async with asyncio.timeout(12):
                await peer.setRemoteDescription(RTCSessionDescription(payload["sdp"], "offer"))
                if (
                    len(tracks) != 1
                    or tracks[0].kind != "video"
                    or len(peer.getTransceivers()) != 1
                    or peer.sctp is not None
                ):
                    raise web.HTTPBadRequest(text="offer exactly one sending video track; no audio or data")
                await peer.setLocalDescription(await peer.createAnswer())
            answer = peer.localDescription
            self.task = asyncio.create_task(self.capture(peer, tracks[0]))
            return web.json_response({"sdp": answer.sdp, "type": answer.type})
        except (AssertionError, IndexError, KeyError, TypeError, ValueError) as exc:
            raise web.HTTPBadRequest(text="invalid or incompatible SDP offer") from exc
        except TimeoutError as exc:
            raise web.HTTPGatewayTimeout(text="WebRTC negotiation timed out") from exc
        finally:
            if self.task is None:
                await self.close_peer(peer)

    async def capture(self, peer, track):
        clock = asyncio.get_running_loop().time
        next_publish = 0.0
        try:
            while True:
                # Drain decoded frames continuously even when limiting PNG writes.
                frame = await asyncio.wait_for(track.recv(), timeout=15)
                now = clock()
                if now >= next_publish:
                    next_publish = now + self.interval
                    await finish(asyncio.to_thread(publish_png, frame, self.path, self.size))
        except (MediaStreamError, TimeoutError):
            LOG.info("sender stopped or sent no video for 15 seconds")
        except Exception:
            LOG.exception("video capture failed")
        finally:
            try:
                await self.close_peer(peer)
            finally:
                self.task = None

    async def close_peer(self, peer):
        try:
            await finish(peer.close())
        finally:
            self.peer = None

    async def cleanup(self, _app):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        if self.peer is not None:
            await self.close_peer(self.peer)


async def health(_request):
    return web.json_response({"ok": True})


def create_app(path: Path, size: tuple[int, int], fps: int = 5, token: str = "") -> web.Application:
    receiver = Receiver(path, size, fps, token)
    app = web.Application(client_max_size=64 * 1024)
    app.add_routes([web.get("/healthz", health), web.post("/offer", receiver.offer)])
    app.on_cleanup.append(receiver.cleanup)
    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8040)
    parser.add_argument("--target", required=True, help="output basename before .png, e.g. ios")
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--height", type=int, required=True)
    parser.add_argument("--fps", type=int, default=5, help="maximum PNG updates per second")
    parser.add_argument("--capture-dir", type=Path, default=Path("/captures"))
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", args.target):
        parser.error("target must be a simple basename (letters, digits, hyphens or underscores)")
    if not (1 <= args.width <= 4096 and 1 <= args.height <= 4096 and args.width * args.height <= 8_294_400):
        parser.error("each dimension must be 1–4096 and output must be at most 8,294,400 pixels")
    if not 1 <= args.fps <= 30:
        parser.error("fps must be 1–30")
    if not 1 <= args.port <= 65535:
        parser.error("port must be 1–65535")
    token = os.environ.get("PEBBLE_WEBRTC_TOKEN", "")
    try:
        loopback = ipaddress.ip_address(args.host).is_loopback
    except ValueError:
        loopback = args.host == "localhost"
    if not loopback and not token:
        parser.error("set PEBBLE_WEBRTC_TOKEN when binding outside loopback")
    try:
        args.capture_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        parser.error(f"cannot create capture directory: {exc}")
    logging.basicConfig(level=logging.INFO)
    destination = args.capture_dir / f"{args.target}.png"
    LOG.info("publishing to %s", destination)
    web.run_app(create_app(destination, (args.width, args.height), args.fps, token), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
