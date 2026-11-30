"""Local-only SDP/ICE/DTLS/SRTP/PNG smoke test; no screens or devices required."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aiohttp import ClientSession, web
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from av import VideoFrame
from PIL import Image

from receivers.webrtc import create_app


class SyntheticTrack(VideoStreamTrack):
    color = (220, 30, 20)

    async def recv(self):
        pts, time_base = await self.next_timestamp()
        frame = VideoFrame.from_image(Image.new("RGB", (160, 90), self.color))
        frame.pts, frame.time_base = pts, time_base
        return frame


async def wait_for_frame(path: Path, first_channel: int):
    async with asyncio.timeout(12):
        while True:
            try:
                with path.open("rb") as file, Image.open(file) as image:
                    pixel = image.getpixel((48, 27))
                    if pixel[first_channel] > 170 and all(
                        value < 80 for index, value in enumerate(pixel) if index != first_channel
                    ):
                        return image.format, image.size, os.fstat(file.fileno()).st_ino
            except FileNotFoundError:
                pass
            await asyncio.sleep(0.03)


class ReceiverSmokeTest(unittest.IsolatedAsyncioTestCase):
    async def test_offer_to_replaced_png(self):
        loop = asyncio.get_running_loop()
        background_errors = []
        self.addCleanup(loop.set_exception_handler, loop.get_exception_handler())
        loop.set_exception_handler(lambda _, context: background_errors.append(context))
        with TemporaryDirectory() as tempdir:
            path = Path(tempdir) / "web.png"
            size = (96, 54)
            runner = web.AppRunner(create_app(path, size, fps=10, token="synthetic-test-only"))
            await runner.setup()
            peer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
            try:
                await web.TCPSite(runner, "127.0.0.1", 0).start()
                port = runner.addresses[0][1]
                track = SyntheticTrack()
                peer.addTransceiver(track, direction="sendonly")
                await peer.setLocalDescription(await peer.createOffer())
                payload = {"sdp": peer.localDescription.sdp, "type": "offer"}
                url = f"http://127.0.0.1:{port}/offer"
                async with ClientSession() as client:
                    async with client.post(url, json=payload) as response:
                        self.assertEqual(response.status, 401)
                    headers = {"Authorization": "Bearer synthetic-test-only"}
                    async with client.post(url, headers=headers, json={"sdp": "garbage", "type": "offer"}) as response:
                        self.assertEqual(response.status, 400, await response.text())
                    async with client.post(url, headers=headers, json=payload) as response:
                        self.assertEqual(response.status, 200, await response.text())
                        answer = await response.json()
                    await peer.setRemoteDescription(RTCSessionDescription(**answer))
                    async with client.post(url, headers=headers, json=payload) as response:
                        self.assertEqual(response.status, 409)
                image_format, image_size, _ = await wait_for_frame(path, 0)
                # Keep the old file open: the path must be replaced, not overwritten in place.
                with path.open("rb") as old_frame:
                    track.color = (20, 220, 30)
                    image_format2, image_size2, inode = await wait_for_frame(path, 1)
                    with Image.open(old_frame) as image:
                        self.assertGreater(image.getpixel((48, 27))[0], 170)
                    self.assertNotEqual(os.fstat(old_frame.fileno()).st_ino, inode)
                self.assertEqual((image_format, image_size), ("PNG", size))
                self.assertEqual((image_format2, image_size2), ("PNG", size))
            finally:
                await peer.close()
                await runner.cleanup()
            self.assertEqual(list(Path(tempdir).iterdir()), [path])
        await asyncio.sleep(0)
        self.assertEqual(background_errors, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
