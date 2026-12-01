"""
utils/dock_icon.py — Change this process's macOS Dock icon at runtime.

Used by the GUI (off/on icon for stream state) and by the streamer child
(preview icon while the OpenCV preview window is open). Best effort: a no-op
off macOS or if AppKit is unavailable.
"""

import sys

from utils.paths import resource_path

_cache: dict = {}


def set_dock_icon(name: str) -> bool:
    """Set the Dock icon to assets/gear360-<name>.png (name: on | off | preview)."""
    if sys.platform != "darwin":
        return False
    try:
        from AppKit import NSApplication, NSImage
        img = _cache.get(name)
        if img is None:
            img = NSImage.alloc().initWithContentsOfFile_(
                resource_path(f"assets/gear360-{name}.png"))
            if img is None:
                return False
            _cache[name] = img
        NSApplication.sharedApplication().setApplicationIconImage_(img)
        return True
    except Exception:
        return False


def show_preview_icon() -> None:
    """Preview window opened: make this process visible in the Dock with the preview icon."""
    try:
        from AppKit import NSApplication
        NSApplication.sharedApplication().setActivationPolicy_(0)   # Regular
    except Exception:
        pass
    set_dock_icon("preview")


def hide_preview_icon() -> None:
    """Preview window closed: drop this process's Dock icon (the stream keeps running)."""
    try:
        from AppKit import NSApplication
        NSApplication.sharedApplication().setActivationPolicy_(1)   # Accessory: no Dock icon
    except Exception:
        pass
