"""
utils/paths.py — Source vs. packaged (PyInstaller) path helpers.

Source runs keep everything in the repo. The frozen .app bundle is read-only,
so user data goes to ~/Library/Application Support/Gear360 and bundled
resources come from PyInstaller's unpack dir (sys._MEIPASS).
"""

import os
import sys

APP_NAME = "Gear360"
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_path(rel: str) -> str:
    """Path to a bundled read-only resource (e.g. 'web', 'config.json')."""
    base = getattr(sys, "_MEIPASS", None) if is_frozen() else None
    return os.path.join(base or _ROOT, rel)


def user_data_dir() -> str:
    """Writable per-user data dir (frozen) or the repo root (source runs)."""
    if not is_frozen():
        return _ROOT
    path = os.path.join(os.path.expanduser("~/Library/Application Support"), APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path
