"""Optional one-video-track sender for Pebble's existing WebRTC PNG receiver."""

import argparse
import asyncio
import json
import logging
from pathlib import Path
import signal

from .client import endpoint_url

LOG = logging.getLogger("pebble.cast")


async def send_track(offer_url: str, track, *, token: str = "", duration: float = 3600,
                     stopped: asyncio.Event | None = None) -> None:
    """Send one owned video track; always stop it when the session ends."""
    import aiohttp
    from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

    stopped = stopped or asyncio.Event()
    peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
    closing = False
    failure = None
    connected = asyncio.Event()
    failed = asyncio.Event()
    tasks = []

    @track.on("ended")
    def capture_ended():
        nonlocal failure
        if not closing:
            failure = "Capture stream ended"
            failed.set()

    @peer.on("connectionstatechange")
    async def connection_state():
        nonlocal failure
        if peer.connectionState == "connected":
            connected.set()
        elif peer.connectionState in {"failed", "closed"} and not closing:
            failure = f"WebRTC transport {peer.connectionState}"
            failed.set()

    async def transmit():
        peer.addTrack(track)
        async with asyncio.timeout(20):
            await peer.setLocalDescription(await peer.createOffer())
            offer = {"type": peer.localDescription.type, "sdp": peer.localDescription.sdp}
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10), trust_env=False) as session:
                async with session.post(offer_url, json=offer, headers=headers, allow_redirects=False) as response:
                    if response.status != 200:
                        raise RuntimeError(f"receiver rejected offer (HTTP {response.status})")
                    raw = await response.content.read(65537)
                    if len(raw) > 65536:
                        raise ValueError("receiver answer is too large")
                    answer = json.loads(raw)
            if not isinstance(answer, dict) or answer.get("type") != "answer" or not isinstance(answer.get("sdp"), str):
                raise ValueError("receiver returned an invalid SDP answer")
            await peer.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        async with asyncio.timeout(20):
            await connected.wait()
        LOG.info("WebRTC connected; sender active")
        await asyncio.sleep(duration)

    try:
        if stopped.is_set():
            return
        if track.readyState != "live":
            raise RuntimeError("Capture stream already ended")
        operation = asyncio.create_task(transmit())
        stop_waiter = asyncio.create_task(stopped.wait())
        failure_waiter = asyncio.create_task(failed.wait())
        tasks = [operation, stop_waiter, failure_waiter]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        # External stop is a normal exit, including while HTTP/SDP/ICE is
        # pending. Internal media failures never mutate that external event.
        if stopped.is_set():
            return
        if failed.is_set():
            raise RuntimeError(failure)
        await operation
    finally:
        closing = True
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        track.stop()
        await peer.close()


async def send_video(offer_url: str, source: str, *, source_format: str | None = None,
                     options: dict[str, str] | None = None, token: str = "",
                     duration: float = 3600, stopped: asyncio.Event | None = None,
                     loop_file: bool = False) -> None:
    # The resident supervisor never imports these optional/heavy modules.
    from aiortc.contrib.media import MediaPlayer

    # Only this configured local source is opened; the control server supplies no media URL.
    player = MediaPlayer(source, format=source_format, options=options or {}, timeout=10, loop=loop_file)
    try:
        if player.video is None:
            raise ValueError("configured source has no video track")
        if player.audio is not None:
            player.audio.stop()
        await send_track(offer_url, player.video, token=token, duration=duration, stopped=stopped)
    finally:
        for track in (player.video, player.audio):
            if track is not None:
                track.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offer-url", required=True)
    parser.add_argument("--source", required=True, help="local capture device or file understood by the installed PyAV/FFmpeg build")
    parser.add_argument("--format", dest="source_format")
    parser.add_argument("--option", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--token-file", type=Path, help="WebRTC receiver bearer token; separate from companion control token")
    parser.add_argument("--duration", type=float, default=3600)
    parser.add_argument("--loop-file", action="store_true")
    parser.add_argument("--allow-insecure-http", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        url = endpoint_url(args.offer_url, args.allow_insecure_http)
        if not 1 <= args.duration <= 86400:
            raise ValueError("duration must be 1..86400 seconds")
        options = {}
        for item in args.option:
            key, separator, value = item.partition("=")
            if not separator or not key or not value:
                raise ValueError("each option must be KEY=VALUE")
            options[key] = value
        token = args.token_file.read_text(encoding="ascii").strip() if args.token_file else ""
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    async def run():
        stopped = asyncio.Event()
        event_loop = asyncio.get_running_loop()
        for signum in (signal.SIGINT, signal.SIGTERM):
            try:
                event_loop.add_signal_handler(signum, stopped.set)
            except NotImplementedError:  # Windows event loop: parent owns process-tree cleanup.
                pass
        await send_video(url, args.source, source_format=args.source_format, options=options,
                         token=token, duration=args.duration, stopped=stopped, loop_file=args.loop_file)

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except ImportError:
        parser.error("install pebble-companion[webrtc] for the optional sender")
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        parser.exit(1, f"Pebble casting failed: {type(exc).__name__}\n")


if __name__ == "__main__":
    main()
