"""utils/obs_output.py — Encode frames to H.264/MPEG-TS and push them over
UDP so OBS can ingest them directly with a Media Source (no virtual camera).

OBS setup: Add Source -> Media Source -> untick "Local File"
           Input: udp://127.0.0.1:5000   Input Format: mpegts
           Untick "Use hardware decoding" if the picture stutters; tick
           "Close file when inactive" off. Set Network Buffering to ~0.
"""

import time
from fractions import Fraction

import av


class ObsStreamer:
    def __init__(self, url: str, width: int, height: int, fps: int,
                 bitrate: int = 8_000_000, encoder: str = "auto"):
        self.encoder = encoder
        self.fps = max(1, int(fps))
        self.container = av.open(url, "w", format="mpegts",
                                 options={"pkt_size": "1316"})
        self.stream, self.codec_name = self._add_stream(width, height, bitrate)
        self._t0 = None
        self._last_pts = -1
        print(f"[OBS] Streaming {width}x{height}@{self.fps} via {self.codec_name} -> {url}")

    def _add_stream(self, width, height, bitrate):
        last_err = None
        candidates = (
            ("h264_videotoolbox", {"realtime": "1", "profile": "high"}),
            ("libx264", {"preset": "ultrafast", "tune": "zerolatency"}),
        )
        if self.encoder != "auto":
            candidates = tuple(c for c in candidates if c[0] == self.encoder) or candidates
        for name, opts in candidates:
            try:
                stream = self.container.add_stream(name, rate=self.fps)
                stream.width, stream.height = width, height
                stream.pix_fmt = "yuv420p"
                stream.bit_rate = bitrate
                stream.codec_context.time_base = Fraction(1, self.fps)
                stream.codec_context.gop_size = self.fps   # keyframe every second
                stream.codec_context.max_b_frames = 0
                stream.options = opts
                stream.codec_context.open()
                return stream, name
            except Exception as e:
                last_err = e
                # drop the half-created stream by rebuilding the container is
                # not possible; PyAV leaves it unused, so just try the next.
        raise RuntimeError(f"No usable H.264 encoder: {last_err}")

    def send(self, bgr_frame) -> None:
        now = time.monotonic()
        if self._t0 is None:
            self._t0 = now
        pts = max(self._last_pts + 1, int((now - self._t0) * self.fps))
        self._last_pts = pts
        vf = av.VideoFrame.from_ndarray(bgr_frame, format="bgr24")
        vf.pts = pts
        vf.time_base = Fraction(1, self.fps)
        for pkt in self.stream.encode(vf):
            self.container.mux(pkt)

    def close(self) -> None:
        try:
            for pkt in self.stream.encode(None):
                self.container.mux(pkt)
        except Exception:
            pass
        try:
            self.container.close()
        except Exception:
            pass
