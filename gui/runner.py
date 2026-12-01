"""
gui/runner.py — Runs gear360_webcam.py as a child process for the GUI.

Stops with SIGTERM only (never SIGKILL): the child must send CCTRL STREAM STOP
or the camera can wedge (see AGENTS.md).
"""

import json
import os
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time

from utils.paths import is_frozen, user_data_dir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

IDLE, STARTING, STREAMING, STOPPING, ERROR = "Idle", "Starting", "Streaming", "Stopping", "Error"


def other_stream_running() -> bool:
    """True if a streamer process (not ours) already holds the camera."""
    # Anchored: a bare "--stream" also matches e.g. Dropbox's "--streaming-schemes".
    pattern = "Gear360( Preview)? --stream( |$)" if is_frozen() else "gear360_webcam.py"
    try:
        out = subprocess.run(["pgrep", "-f", pattern],
                             capture_output=True, text=True).stdout.split()
    except Exception:
        return False
    return any(p and int(p) != os.getpid() for p in out)


def _frozen_stream_exe() -> str:
    """The streamer runs from the 'Gear360 Preview' helper bundle (own Dock name/icon)."""
    helper = os.path.join(os.path.dirname(os.path.dirname(sys.executable)), "Helpers",
                          "Gear360 Preview.app", "Contents", "MacOS", "Gear360 Preview")
    return helper if os.path.exists(helper) else sys.executable


class StreamRunner:
    def __init__(self):
        self.proc = None
        self.lines: "queue.Queue[str]" = queue.Queue()
        self.state = IDLE
        self.wedged = False
        self._settings_path = None
        self._stopping = False

    # -- lifecycle ----------------------------------------------------------
    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, settings: dict) -> None:
        if self.running:
            return
        fd, self._settings_path = tempfile.mkstemp(prefix="gear360_", suffix=".json")
        with os.fdopen(fd, "w") as f:
            json.dump(settings, f)
        args = ["--settings-file", self._settings_path, "--control-stdin"]
        if is_frozen():
            cmd = [_frozen_stream_exe(), "--stream"] + args
        else:
            cmd = [sys.executable, "-u", os.path.join(ROOT, "gear360_webcam.py")] + args
        env = dict(os.environ, PYTHONUNBUFFERED="1")
        self.wedged = False
        self._stopping = False
        self.state = STARTING
        self.proc = subprocess.Popen(cmd, cwd=user_data_dir(), env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, errors="replace")
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

    def _reader(self, proc) -> None:
        for line in proc.stdout:
            line = line.rstrip("\n")
            if "[CCTRL] STREAM START" in line or "Preview window open" in line \
                    or "Background stream active" in line:
                if not self._stopping and self.state == STARTING and \
                        ("Preview window open" in line or "Background stream active" in line):
                    self.state = STREAMING
            self.lines.put(line)
        code = proc.wait()
        if self._stopping:
            self.state = IDLE if not self.wedged else ERROR
        else:
            self.state = IDLE if code == 0 else ERROR
        self.lines.put(f"[GUI] Stream process exited (code {code})")
        if self._settings_path:
            try:
                os.unlink(self._settings_path)
            except OSError:
                pass

    def stop(self, timeout: float = 20.0) -> None:
        """Blocking-ish: SIGTERM, then wait. Never SIGKILL. Call from a worker thread."""
        if not self.running:
            return
        self._stopping = True
        self.state = STOPPING
        self.proc.send_signal(signal.SIGTERM)
        t0 = time.time()
        while self.running and time.time() - t0 < timeout:
            time.sleep(0.1)
        if self.running:
            self.wedged = True
            self.lines.put("[GUI] Stream did not stop in time. The camera may be wedged - "
                           "wait a little longer, and if it stays unresponsive, unplug/power-cycle it.")

    def send(self, msg: dict) -> None:
        """Send a live control message to the child (best effort)."""
        if not self.running or self.proc.stdin is None:
            return
        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
