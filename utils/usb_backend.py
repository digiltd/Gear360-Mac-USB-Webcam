"""utils/usb_backend.py — Locate a libusb backend on Windows, macOS and Linux."""

import os
import sys
import time
import usb.backend.libusb1


def get_backend():
    """Return a pyusb libusb1 backend, preferring the bundled libusb-package,
    then Homebrew / system locations (macOS)."""
    try:
        import libusb_package
        backend = libusb_package.get_libusb1_backend()
        if backend:
            return backend
    except ImportError:
        pass

    if sys.platform == "darwin":
        candidates = [
            "/opt/homebrew/lib/libusb-1.0.dylib",   # Apple Silicon Homebrew
            "/usr/local/lib/libusb-1.0.dylib",      # Intel Homebrew
        ]
        for path in candidates:
            if os.path.exists(path):
                backend = usb.backend.libusb1.get_backend(find_library=lambda _p=path: _p)
                if backend:
                    return backend

    backend = usb.backend.libusb1.get_backend()
    if backend is None:
        raise RuntimeError(
            "No libusb backend found. On macOS run: brew install libusb")
    return backend


class suppress_ptpcamerad:
    """macOS: ptpcamerad auto-claims PTP/MTP devices (the Gear 360 in MTP
    mode) and causes "Access denied". launchd respawns it, so keep killing it
    in a background loop while we hold the device. No-op elsewhere."""

    def __enter__(self):
        import threading
        import subprocess
        self._stop = threading.Event()
        if sys.platform != "darwin":
            return self

        def _loop():
            while not self._stop.is_set():
                subprocess.run(["killall", "-9", "ptpcamerad"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._stop.wait(0.05)

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()
        time.sleep(0.5)   # let the first kill land before the caller claims
        return self

    def __exit__(self, *exc):
        self._stop.set()
        return False
