"""
utils/cleanup.py — Emergency USB cleanup and termination signal handling.

Registers handlers that send CCTRL STREAM STOP and release USB resources
in every termination scenario:
  - Normal exit / sys.exit()        → atexit
  - Ctrl+C                          → KeyboardInterrupt (handled in main)
  - Terminal closed / kill -TERM    → SIGHUP / SIGTERM handlers
"""

import sys
import atexit
import threading
import time
import usb.core
import usb.util

from utils.cctrl import cctrl_send

# ---------------------------------------------------------------------------
# Shared USB state — populated by register_usb_state() after open_interfaces()
# ---------------------------------------------------------------------------

_usb_state: dict = {"ep_out": None, "ep_in_cctrl": None, "ep_in_video": None, "dev": None}
_cleanup_lock = threading.Lock()
_cleanup_done = False

# The camera stalls (and stops answering CCTRL commands) if nobody reads its
# video endpoint, so shutdown must keep draining video until STREAM STOP is
# acknowledged. See start_video_drain().
_drain_stop = threading.Event()
_drain_thread = None
_drain_lock = threading.Lock()


def start_video_drain() -> None:
    """Discard video data in the background until stop_video_drain(). Idempotent.

    Call once the normal video reader has stopped, before any slow shutdown work.
    """
    global _drain_thread
    ep = _usb_state.get("ep_in_video")
    if ep is None:
        return
    with _drain_lock:
        if _drain_thread is not None and _drain_thread.is_alive():
            return
        _drain_stop.clear()

        def _drain():
            while not _drain_stop.is_set():
                try:
                    ep.read(65536, timeout=200)
                except usb.core.USBTimeoutError:
                    continue
                except Exception:
                    break   # device gone / endpoint closed

        _drain_thread = threading.Thread(target=_drain, daemon=True, name="usb-video-drain")
        _drain_thread.start()


def stop_video_drain() -> None:
    _drain_stop.set()
    t = _drain_thread
    if t is not None:
        t.join(timeout=1.0)


# ---------------------------------------------------------------------------
# Core cleanup function
# ---------------------------------------------------------------------------

def emergency_stop(reason: str = "signal") -> None:
    """Send STREAM STOP and release USB resources.

    Idempotent and thread-safe: subsequent calls after the first are no-ops.
    Designed to be called from atexit, signal handlers, and finally blocks.
    """
    global _cleanup_done
    with _cleanup_lock:
        if _cleanup_done:
            return
        _cleanup_done = True

    ep_out      = _usb_state.get("ep_out")
    ep_in_cctrl = _usb_state.get("ep_in_cctrl")
    dev         = _usb_state.get("dev")

    if ep_out is not None and ep_in_cctrl is not None:
        print(f"\n[CLEANUP] {reason} — sending STREAM STOP...")
        start_video_drain()          # keep the camera's video pipe flowing while we talk to it
        for attempt in (1, 2):
            try:
                resp = cctrl_send(ep_out, ep_in_cctrl, "CCTRL STREAM STOP", timeout=4000)
                print(f"[CLEANUP] STREAM STOP -> {resp}")
                break
            except Exception as exc:
                print(f"[CLEANUP] STREAM STOP error (attempt {attempt}): {exc}")
        time.sleep(0.3)              # let the camera finish winding down while still drained
        stop_video_drain()

    if dev is not None:
        try:
            usb.util.dispose_resources(dev)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def register_usb_state(ep_out, ep_in_cctrl, dev, ep_in_video=None) -> None:
    """Store USB handles so emergency_stop() can reach them from any context.

    Call this immediately after open_interfaces() succeeds in main().
    """
    _usb_state["ep_out"]      = ep_out
    _usb_state["ep_in_cctrl"] = ep_in_cctrl
    _usb_state["ep_in_video"] = ep_in_video
    _usb_state["dev"]         = dev


def register_cleanup_handlers() -> None:
    """Register emergency_stop() with atexit and the SIGTERM/SIGHUP handlers
    so it fires on terminal close and `kill -TERM`.

    Call once at program startup, before any USB activity.
    """
    # atexit: covers normal sys.exit() and end-of-script
    atexit.register(emergency_stop, "program exit")

    # Turn termination signals into a clean exit so atexit -> emergency_stop()
    # runs (terminal closed, kill, etc.)
    import signal

    def _on_signal(signum, _frame):
        emergency_stop(signal.Signals(signum).name)
        sys.exit(0)

    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _on_signal)
