"""utils/xr_output.py — Serve the live feed to a VR headset (Quest 2/3) over WebRTC.

A tiny HTTPS server hosts web/ (a three.js + WebXR page) and a /offer signaling
endpoint. The headset's browser connects, receives the latest frame as an H.264
WebRTC track and maps it onto a sphere. A data channel ("ctrl") carries JSON
messages both ways (see XrStreamer.broadcast / on_message).

Headset setup: open  https://<this-computer-LAN-IP>:<port>  in the Quest browser,
accept the self-signed certificate warning once, then press "Enter VR".

Requires:  pip install aiortc aiohttp
"""

import asyncio
import datetime
import ipaddress
import json
import os
import socket
import ssl
import threading
import time
from fractions import Fraction

import av
from aiohttp import web
from aiortc import RTCPeerConnection, RTCSessionDescription, RTCRtpSender
from aiortc.mediastreams import VideoStreamTrack

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_WEB_DIR = os.path.join(_ROOT, "web")
_CERT_DIR = os.path.join(_ROOT, ".xr_cert")
_VIDEO_CLOCK = 90000


def lan_ip() -> str:
    """Best-effort LAN address of this computer (no packets are sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def _ensure_cert(ip: str) -> tuple[str, str]:
    """Create (once per LAN IP) a self-signed cert valid for localhost + ip.

    WebXR requires a secure context, hence HTTPS even on the LAN.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    os.makedirs(_CERT_DIR, exist_ok=True)
    crt = os.path.join(_CERT_DIR, f"cert-{ip}.pem")
    key = os.path.join(_CERT_DIR, f"key-{ip}.pem")
    if os.path.exists(crt) and os.path.exists(key):
        return crt, key

    k = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "gear360-xr")])
    now = datetime.datetime.now(datetime.timezone.utc)
    san = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    if ip != "127.0.0.1":
        san.append(x509.IPAddress(ipaddress.ip_address(ip)))
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(k.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .sign(k, hashes.SHA256()))
    with open(key, "wb") as f:
        f.write(k.private_bytes(serialization.Encoding.PEM,
                                serialization.PrivateFormat.TraditionalOpenSSL,
                                serialization.NoEncryption()))
    os.chmod(key, 0o600)
    with open(crt, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return crt, key


class _LatestFrameTrack(VideoStreamTrack):
    """Video track that always yields the newest frame (never a backlog)."""

    def __init__(self, streamer):
        super().__init__()
        self._s = streamer
        self._last_seq = 0   # _seq == 0 means "no frame yet"

    async def recv(self):
        s = self._s
        while s._seq == self._last_seq:
            s._new_frame.clear()
            if s._seq != self._last_seq:
                break
            await s._new_frame.wait()
        self._last_seq = s._seq
        vf = s._frame
        vf.pts = int((time.monotonic() - s._t0) * _VIDEO_CLOCK)
        vf.time_base = Fraction(1, _VIDEO_CLOCK)
        return vf


class XrStreamer:
    def __init__(self, width: int, height: int, port: int = 8443,
                 bitrate: int = 6_000_000, on_message=None):
        self.width, self.height = width, height
        self.port = int(port)
        self.bitrate = int(bitrate)
        self.on_message = on_message          # callable(dict) for headset -> Python
        self._pcs: set = set()
        self._channels: set = set()
        self._frame = None
        self._seq = 0
        self._t0 = time.monotonic()
        self._loop = asyncio.new_event_loop()
        self._new_frame = None                # asyncio.Event, created on the loop
        self._runner = None
        self._ready = threading.Event()
        self._error = None

        # aiortc reads these module-level limits when creating its encoders.
        from aiortc.codecs import h264, vpx
        for mod in (h264, vpx):
            mod.MAX_BITRATE = mod.DEFAULT_BITRATE = self.bitrate
            mod.MIN_BITRATE = min(mod.MIN_BITRATE, self.bitrate)

        self.ip = lan_ip()
        self._crt, self._key = _ensure_cert(self.ip)

        self._thread = threading.Thread(target=self._run, daemon=True, name="xr-server")
        self._thread.start()
        self._ready.wait(10)
        if self._error:
            raise RuntimeError(self._error)
        print(f"[XR] Open on the headset:  https://{self.ip}:{self.port}")
        print("[XR] (accept the certificate warning once, then press Enter VR)")

    # ── public API (thread-safe) ───────────────────────────────────────────
    def send(self, bgr_frame) -> None:
        """Called from the pipeline thread with the latest BGR frame."""
        vf = av.VideoFrame.from_ndarray(bgr_frame, format="bgr24").reformat(format="yuv420p")
        self._frame = vf
        self._seq += 1
        try:
            self._loop.call_soon_threadsafe(self._new_frame.set)
        except RuntimeError:
            pass  # loop closed during shutdown

    def broadcast(self, message: dict) -> None:
        """Send a JSON message to every connected headset."""
        data = json.dumps(message)

        def _send():
            for ch in list(self._channels):
                if ch.readyState == "open":
                    ch.send(data)
        try:
            self._loop.call_soon_threadsafe(_send)
        except RuntimeError:
            pass

    def close(self) -> None:
        try:
            fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
            fut.result(timeout=3)
        except Exception:
            pass
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except RuntimeError:
            pass
        self._thread.join(timeout=2)

    # ── server internals ───────────────────────────────────────────────────
    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._start())
        except Exception as e:
            self._error = f"XR server failed to start: {e}"
            self._ready.set()
            return
        self._ready.set()
        self._loop.run_forever()

    async def _start(self):
        self._new_frame = asyncio.Event()
        app = web.Application()
        app.router.add_post("/offer", self._offer)
        app.router.add_get("/", lambda r: web.FileResponse(os.path.join(_WEB_DIR, "index.html")))
        app.router.add_static("/", _WEB_DIR)
        self._runner = web.AppRunner(app, access_log=None)
        await self._runner.setup()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(self._crt, self._key)
        await web.TCPSite(self._runner, "0.0.0.0", self.port, ssl_context=ctx).start()

    async def _offer(self, request):
        params = await request.json()
        pc = RTCPeerConnection()
        self._pcs.add(pc)

        @pc.on("connectionstatechange")
        async def _state():
            print(f"[XR] Headset connection: {pc.connectionState}")
            if pc.connectionState in ("failed", "closed", "disconnected"):
                self._pcs.discard(pc)
                await pc.close()

        @pc.on("datachannel")
        def _dc(ch):
            self._channels.add(ch)
            ch.on("close", lambda: self._channels.discard(ch))

            @ch.on("message")
            def _msg(m):
                if self.on_message:
                    try:
                        self.on_message(json.loads(m))
                    except Exception as e:
                        print(f"[XR] Bad message from headset: {e}")

        await pc.setRemoteDescription(RTCSessionDescription(params["sdp"], params["type"]))
        sender = pc.addTrack(_LatestFrameTrack(self))
        # Prefer H.264 (hardware decode on Quest)
        caps = RTCRtpSender.getCapabilities("video").codecs
        h264 = [c for c in caps if c.mimeType == "video/H264"]
        if h264:
            for t in pc.getTransceivers():
                if t.sender is sender:
                    t.setCodecPreferences(h264)
        await pc.setLocalDescription(await pc.createAnswer())
        return web.json_response({"sdp": pc.localDescription.sdp,
                                  "type": pc.localDescription.type,
                                  "width": self.width, "height": self.height})

    async def _shutdown(self):
        for pc in list(self._pcs):
            await pc.close()
        self._pcs.clear()
        if self._runner:
            await self._runner.cleanup()
