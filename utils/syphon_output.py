"""utils/syphon_output.py — Publish frames to OBS via Syphon (macOS only).

Syphon shares GPU textures between apps on the same Mac: no encoding, no
network, no OBS Media Source buffering — the lowest-latency way into OBS.

OBS setup: Add Source -> Syphon Client -> Source: "<name> (<app>)".
Requires:  pip install syphon-python
"""

import cv2
import Metal
import syphon
from syphon.utils.raw import copy_bytes_to_mtl_texture


class SyphonStreamer:
    def __init__(self, name: str, width: int, height: int):
        self.width, self.height = width, height
        self.server = syphon.SyphonMetalServer(name)
        desc = Metal.MTLTextureDescriptor.texture2DDescriptorWithPixelFormat_width_height_mipmapped_(
            Metal.MTLPixelFormatBGRA8Unorm, width, height, False)
        desc.setUsage_(Metal.MTLTextureUsageShaderRead | Metal.MTLTextureUsageRenderTarget)
        self.texture = self.server.device.newTextureWithDescriptor_(desc)
        if self.texture is None:
            raise RuntimeError("Could not create Metal texture")
        print(f"[SYPHON] Publishing {width}x{height} as Syphon server '{name}'")

    def send(self, bgr_frame) -> None:
        bgra = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2BGRA)
        copy_bytes_to_mtl_texture(bgra.tobytes(), self.texture)
        self.server.publish_frame_texture(self.texture)

    def close(self) -> None:
        try:
            self.server.stop()
        except Exception:
            pass
