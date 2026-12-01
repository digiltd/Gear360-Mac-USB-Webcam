"""utils/vcam_output.py — Publish frames straight to the OBS Virtual Camera.

No OBS window needed: pyvirtualcam writes into the OBS virtual camera device,
so Zoom/Meet/FaceTime/etc. see it as a normal webcam ("OBS Virtual Camera").

Requirements:
  * OBS installed once, and its virtual camera installed/approved
    (open OBS, click "Start Virtual Camera" once, then quit OBS).
  * OBS must NOT be running its own virtual camera at the same time.
  * pip install pyvirtualcam
"""

import cv2
import pyvirtualcam


class VirtualCamStreamer:
    def __init__(self, width: int, height: int, fps: float, backend: str = "obs"):
        self.width, self.height = width, height
        self.cam = pyvirtualcam.Camera(width=width, height=height, fps=fps,
                                       fmt=pyvirtualcam.PixelFormat.BGR,
                                       backend=backend)
        print(f"[VCAM] Publishing {width}x{height}@{fps:g} to '{self.cam.device}'")

    def send(self, bgr_frame) -> None:
        h, w = bgr_frame.shape[:2]
        if (w, h) != (self.width, self.height):
            bgr_frame = cv2.resize(bgr_frame, (self.width, self.height))
        self.cam.send(bgr_frame)

    def close(self) -> None:
        try:
            self.cam.close()
        except Exception:
            pass
