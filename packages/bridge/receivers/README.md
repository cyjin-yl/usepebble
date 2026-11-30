# Optional AirKVM video receivers

The bridge reads the latest complete PNG for each target; it does not negotiate or decode video. Run one writer per target and publish `/captures/{target}.png` by renaming a complete temporary file from the same directory. Set `frame_png`, `width`, and `height` for the same target in the [bridge's real-mode configuration](../README.md#device-configuration). The bridge rejects wrong-sized PNGs. Missing frames are unavailable; the last frame remains visible after a sender stops. UART and BLE carry input only.

| Protocol | What is provided | Verified here |
| --- | --- | --- |
| WebRTC | Standalone aiortc video receiver with HTTP SDP signaling and a PNG writer | Two local aiortc peers; real negotiation, synthetic video and atomic PNG replacement |
| AirPlay | Optional external UxPlay and FFmpeg pipeline | UxPlay CLI and synthetic H.264/RTP-to-PNG; no AirPlay device or discovery session |
| Miracast | Integration hook for an external Wi-Fi Display sink | No sink or Wi-Fi Direct device test |

## WebRTC receiver

From `packages/bridge/` with Python 3.11+:

```sh
python3 -m venv receivers/.venv
receivers/.venv/bin/python -m pip install -r receivers/requirements.txt
mkdir -p "$PWD/captures"
receivers/.venv/bin/python -m receivers.webrtc \
  --capture-dir "$PWD/captures" --target web --width 1100 --height 700
```

Check with `curl -fsS http://127.0.0.1:8040/healthz`. This checks the HTTP service, not frame freshness. The default is loopback only; for a trusted LAN, set `AIRKVM_WEBRTC_TOKEN` to a long random token and pass `--host 0.0.0.0`. Each process has a fixed target and accepts one sender; use distinct ports and target names for additional instances. Frames are sampled at up to `--fps` PNGs/sec (default 5) and resized to the exact configured dimensions. Match the sender aspect ratio and orientation to the target to avoid distortion and offset input coordinates.

### Sender signaling

Use a WebRTC sender that can send one video track (no audio tracks or data channels). Set its local SDP offer and wait for ICE gathering to complete, then POST its final local description with `Content-Type: application/json` and, when configured, `Authorization: Bearer <token>`:

```sh
curl --fail-with-body http://127.0.0.1:8040/offer \
  -H 'Content-Type: application/json' \
  --data-binary @offer.json > answer.json
```

`offer.json` contains `{"type":"offer","sdp":"..."}`. Apply the returned `{"type":"answer","sdp":"..."}` as the sender's remote description. Error responses include `400` for invalid/incompatible offers, `401` when a configured token does not match, and `409` while a sender occupies the target. A sender without incoming video for about 15 seconds is released. No trickle ICE, CORS, browser screen-capture UI, or native casting discovery is provided. A browser sender needs a secure context for screen capture and same-origin signaling (e.g. a trusted local HTTPS proxy).

ICE uses host candidates, with no public STUN/TURN service. The sender must reach the receiver's real network interface over UDP as well as the signaling port over HTTP; publishing only the HTTP port does not carry the media. Use an isolated trusted LAN, not public exposure; a bearer token sent over plain HTTP is not confidential.

### Docker (manual, optional)

On Linux, use host networking so the advertised ICE addresses and ephemeral UDP ports are reachable. Run from `packages/bridge/`; `captures` must be writable by the chosen container UID/GID:

```sh
mkdir -p "$PWD/captures"
docker build -t airkvm-webrtc:local receivers
docker run --rm --init --network host --user "$(id -u):$(id -g)" \
  -v "$PWD/captures:/captures" airkvm-webrtc:local \
  --target web --width 1100 --height 700
```

For a LAN deployment, supply `-e AIRKVM_WEBRTC_TOKEN` to `docker run` and append `--host 0.0.0.0` to the receiver arguments. The bridge should mount the same host directory at `/captures` read-only.

The receiver is optional and runs separately from the bridge. If building the image for another Linux host, choose its architecture (for example `docker buildx build --platform linux/arm64 --load -t airkvm-webrtc:local receivers`). If both processes do not share a host, they must use a shared capture directory that preserves atomic replacement. A TCP-only forward is not a WebRTC media route. Docker deployment is not covered by the receiver smoke test.

### Local smoke test

After installing the requirements above:

```sh
receivers/.venv/bin/python -m receivers.smoke
```

This starts an ephemeral loopback HTTP server, exchanges real aiortc SDP, sends synthetic frames from a second peer, and checks PNG dimensions, color changes, and atomic replacement. It does not use a physical OS/device screen, wireless radio, or bridge hardware. On NixOS, if PyAV's PyPI wheel cannot find `libstdc++.so.6`, run:

```sh
LD_LIBRARY_PATH="$(nix build --no-link --print-out-paths nixpkgs#stdenv.cc.cc.lib)/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
  receivers/.venv/bin/python -m receivers.smoke
```

## AirPlay: UxPlay → H.264 RTP → PNG

On a supported Linux host with [UxPlay](https://github.com/FDH2/UxPlay) 1.73+ (`uxplay -h` must list `-vrtp`), working DNS-SD/mDNS (e.g. Avahi for a DNS-SD UxPlay build), its GStreamer H.264/RTP plugins, and FFmpeg with the `image2` `atomic_writing` option, run the following two commands in separate terminals. Use H.264 (do not pass `-h265`). Adjust `390:844` and the directory to match the bridge target. The RTP hop stays on loopback and uses UDP ports 18554–18555; run FFmpeg first.

```sh
mkdir -p "$PWD/captures"
ffmpeg -nostdin -y -protocol_whitelist file,udp,rtp -i receivers/airplay-h264.sdp \
  -an -vf 'fps=5,scale=390:844,setsar=1' -c:v png -compression_level 1 \
  -f image2 -update 1 -atomic_writing 1 "$PWD/captures/ios.png"
```

```sh
uxplay -n 'AirKVM iOS' -pin -p 19550 -vsync no -as 0 \
  -vrtp 'pt=96 config-interval=1 ! udpsink host=127.0.0.1 port=18554'
```

The AirPlay sender must be able to discover and reach this host (UDP 5353 for mDNS and TCP/UDP 19550–19552 for this UxPlay instance; restrict to the trusted network). Select the named receiver in screen mirroring and use the PIN shown by UxPlay. Restart the pipeline if FFmpeg exits after a stalled/disconnected stream. If changing RTP ports, change both the SDP file and the `udpsink` option. UxPlay discovery and negotiation with a real Apple device are not verified, and protected video is not supported by this guide.

To test the RTP-to-PNG side without an AirPlay sender, start FFmpeg as above and run this instead of UxPlay (additional GStreamer plugins `videotestsrc`, `videoconvert` and `x264enc` required). Stop both commands after the PNG appears:

```sh
gst-launch-1.0 -q videotestsrc is-live=true ! videoconvert \
  ! 'video/x-raw,format=I420,width=160,height=96,framerate=30/1' \
  ! x264enc tune=zerolatency speed-preset=ultrafast key-int-max=30 ! h264parse \
  ! rtph264pay pt=96 config-interval=1 ! udpsink host=127.0.0.1 port=18554
```

## Miracast: external sink hook only

Miracast needs a compatible source and a Wi-Fi Display **sink**, not just an AP or a generic RTSP server. A Linux receiver needs a Wi-Fi adapter and driver with usable Wi-Fi Direct (P2P) support, userspace capable of managing the P2P interface, a sink stack for discovery and WFD RTSP negotiation, and a decoder for the negotiated RTP stream. Check `iw phy` for P2P modes and interface combinations; AP/P2P concurrency is not guaranteed and may require a dedicated adapter. A platform sink such as [MiracleCast](https://github.com/albfan/miraclecast) may be appropriate on a supported Linux system; [GNOME Network Displays](https://gitlab.gnome.org/GNOME/gnome-network-displays) is a sender, not a substitute for a sink. QEMU's default networking and the Buildroot AP config do not provide this.

Once a separately configured sink provides a decoded frame or a local stream, resize it and atomically publish it to `/captures/{target}.png`. For an FFmpeg-readable local sink stream, the AirPlay command's output options (`fps`, `scale`, `-f image2 -update 1 -atomic_writing 1`) can be reused with the sink's local input. Do not forward raw WFD traffic to the WebRTC or AirPlay receiver. No Miracast daemon, pairing procedure, or platform validation is included here.
