"""Generate transparent dock icons (assets/) and packaging/Gear360.icns from images/.

The source PNGs have an opaque near-white background; flood-fill it from the
border into transparency. Run: .venv/bin/python tools/make_icons.py
"""
import os
import subprocess
import tempfile

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = {"app": "GearCam-App-Icon.png", "on": "GearCam-On.png",
       "off": "GearCam-Off.png", "preview": "GearCam-Preview.png"}


def cutout(path: str, size: int = 1024) -> np.ndarray:
    bgr = cv2.imread(path, cv2.IMREAD_COLOR)
    bgr = cv2.resize(bgr, (size, size), interpolation=cv2.INTER_CUBIC)
    # 200 also swallows the soft baked-in drop shadow; only border-connected
    # pixels are removed, so the white camera body (enclosed by purple) is safe.
    near_white = (bgr.min(axis=2) >= 200).astype(np.uint8)
    n, labels = cv2.connectedComponents(near_white, connectivity=4)
    border = set(np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])))
    border.discard(0)
    bg = np.isin(labels, list(border)).astype(np.uint8)
    bg = cv2.dilate(bg, np.ones((5, 5), np.uint8))
    alpha = cv2.GaussianBlur((1 - bg).astype(np.float32), (0, 0), 1.0)
    return np.dstack([bgr, (alpha * 255).astype(np.uint8)])


def main() -> None:
    img = {k: cutout(os.path.join(ROOT, "images", v)) for k, v in SRC.items()}
    for k in ("on", "off", "preview"):
        cv2.imwrite(os.path.join(ROOT, "assets", f"gear360-{k}.png"),
                    cv2.resize(img[k], (512, 512), interpolation=cv2.INTER_AREA))
    with tempfile.TemporaryDirectory() as tmp:
        iset = os.path.join(tmp, "Gear360.iconset")
        os.makedirs(iset)
        for s in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ""), (2, "@2x")):
                px = s * scale
                cv2.imwrite(os.path.join(iset, f"icon_{s}x{s}{suffix}.png"),
                            cv2.resize(img["app"], (px, px), interpolation=cv2.INTER_AREA))
        subprocess.run(["iconutil", "-c", "icns", iset, "-o",
                        os.path.join(ROOT, "packaging", "Gear360.icns")], check=True)
    print("wrote assets/gear360-{on,off,preview}.png and packaging/Gear360.icns")


if __name__ == "__main__":
    main()
