"""utils/stitch.py — Dual-fisheye -> equirectangular stitching for the Gear 360.

In dual-lens profiles (0/1/2) the camera sends two fisheye circles side by side
(left half = lens A, right half = lens B), not a stitched panorama. This builds
cv2.remap lookup tables once, then per frame does two remaps + a feathered blend
(~a few ms at 1920x960).

Model: equidistant fisheye (r = R * theta / (fov/2)), lens A looks along +Z
(centre of the output), lens B looks along -Z. The defaults were measured from a
2560x1280 raw frame (--save-frame) of one SM-R210: circle edges fitted for
centre/radius, then FOV and lens B alignment fitted on the lens overlap. All
values are relative to the frame size and can be overridden in config.json under
"stitch".
"""

import numpy as np


def _rot(yaw, pitch, roll):
    """Rotation matrix from degrees (yaw about Y, pitch about X, roll about Z)."""
    y, p, r = np.radians([yaw, pitch, roll])
    ry = np.array([[np.cos(y), 0, np.sin(y)], [0, 1, 0], [-np.sin(y), 0, np.cos(y)]])
    rx = np.array([[1, 0, 0], [0, np.cos(p), -np.sin(p)], [0, np.sin(p), np.cos(p)]])
    rz = np.array([[np.cos(r), -np.sin(r), 0], [np.sin(r), np.cos(r), 0], [0, 0, 1]])
    return ry @ rx @ rz


class DualFisheyeStitcher:
    DEFAULTS = {
        "fov":     192.0,   # degrees covered by each lens
        "feather": 12.0,    # degrees of blend across the 90-degree boundary
        "swap":    False,   # True: right half is the front lens
        # Per-lens image circle, relative to its own square half-frame:
        # cx/cy in [-0.5, 0.5] of the half width/height, radius 1.0 = circle touches the square.
        "lens_a": {"cx": -0.001, "cy": 0.0, "radius": 1.003},
        "lens_b": {"cx": 0.0046, "cy": -0.003, "radius": 1.001,
                   "yaw": 1.8, "pitch": -2.3, "roll": -0.1},   # alignment of B relative to A
    }

    def __init__(self, in_w, in_h, out_w=None, out_h=None, cfg=None):
        import cv2
        self.cv2 = cv2
        c = {**self.DEFAULTS, **(cfg or {})}
        c["lens_a"] = {**self.DEFAULTS["lens_a"], **(c.get("lens_a") or {})}
        c["lens_b"] = {**self.DEFAULTS["lens_b"], **(c.get("lens_b") or {})}
        self.out_w = int(out_w or in_w)
        self.out_h = int(out_h or in_h)
        self.swap = bool(c["swap"])
        half_w = in_w / 2.0

        lon = (np.arange(self.out_w) + 0.5) / self.out_w * 2 * np.pi - np.pi
        lat = np.pi / 2 - (np.arange(self.out_h) + 0.5) / self.out_h * np.pi
        lon, lat = np.meshgrid(lon, lat)
        # Direction vectors: x right, y up, z forward (lens A axis)
        d = np.stack([np.cos(lat) * np.sin(lon), np.sin(lat), np.cos(lat) * np.cos(lon)], -1)

        # Lens B looks backwards: mirror X and Z, then apply the alignment rotation
        lb = c["lens_b"]
        db = d * np.array([-1.0, 1.0, -1.0])
        db = db @ _rot(lb["yaw"], lb["pitch"], lb["roll"]).T

        self.map_a, theta_a = self._fisheye_map(d, c["fov"], c["lens_a"], half_w, in_h, 0.0)
        self.map_b, _ = self._fisheye_map(db, c["fov"], lb, half_w, in_h, half_w)
        if self.swap:   # lens A is the right half
            self.map_a = (self.map_a[0] + half_w, self.map_a[1])
            self.map_b = (self.map_b[0] - half_w, self.map_b[1])

        # Blend weight for lens A from its angle off-axis: 1 inside, 0 outside, smooth across 90 deg
        lo, hi = 90.0 - c["feather"] / 2, 90.0 + c["feather"] / 2
        t = np.clip((np.degrees(theta_a) - lo) / max(hi - lo, 1e-3), 0, 1)
        wa = 1.0 - t * t * (3 - 2 * t)
        self.w_a = (wa * 255).astype(np.uint8)[..., None].repeat(3, -1)
        self.w_b = (255 - self.w_a)
        self.maps_a = tuple(self._fix(m) for m in self.map_a)
        self.maps_b = tuple(self._fix(m) for m in self.map_b)

    @staticmethod
    def _fix(m):
        return m.astype(np.float32)

    @staticmethod
    def _fisheye_map(d, fov, lens, half_w, in_h, x_off):
        theta = np.arccos(np.clip(d[..., 2], -1, 1))             # angle from lens axis
        phi = np.arctan2(d[..., 1], d[..., 0])                    # angle around the axis
        r = lens["radius"] * min(half_w, in_h) / 2.0 * theta / np.radians(fov / 2.0)
        cx = x_off + half_w / 2.0 + lens["cx"] * half_w
        cy = in_h / 2.0 + lens["cy"] * in_h
        return (cx + r * np.cos(phi), cy - r * np.sin(phi)), theta

    def __call__(self, frame):
        cv2 = self.cv2
        a = cv2.remap(frame, *self.maps_a, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        b = cv2.remap(frame, *self.maps_b, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        a = cv2.multiply(a, self.w_a, scale=1 / 255.0)
        b = cv2.multiply(b, self.w_b, scale=1 / 255.0)
        return cv2.add(a, b)
