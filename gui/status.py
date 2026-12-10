"""
gui/status.py — Turns the streamer's log lines into a plain-English status
and, when something goes wrong, a short fix-it hint for the GUI footer.

Pure text matching on the child's stdout; it never talks to the camera.
"""

import re

LOOKING, FOUND, CONNECTING, CONNECTED, STARTING, LIVE = (
    "Looking for camera", "Camera found", "Connecting to camera", "Connected",
    "Starting stream", "live")

POWER_CYCLE = ("Turn the camera off and on again. If its screen is stuck on Standby or "
               "Broadcasting, hold the power button until it switches off (a long press), "
               "then turn it back on.")
NO_USB_FIRST = "Check the USB cable at both ends and that the camera is switched on."
NO_USB_AGAIN = ("Plug the camera straight into the Mac: no hub, dock, adapter or monitor "
                "port. Does the camera's screen show a USB icon?")

OUTPUTS = (("[SYPHON] Publishing", "Syphon"), ("[OBS] Streaming", "UDP"),
           ("[VCAM] Publishing", "Virtual Camera"), ("[XR] Open on the headset", "Headset"))

_CCTRL_ERR = re.compile(r"^\s*\[CCTRL [^\]]*\] ERROR")
_EXIT = re.compile(r"^\[GUI\] Stream process exited \(code (-?\d+)\)")


class StatusTracker:
    def __init__(self):
        self.no_usb_count = 0       # spans runs: a repeat failure gets the stronger hint
        self.reset()

    def reset(self) -> None:
        """Call when a new stream starts."""
        self.stage = LOOKING
        self.outputs: list[str] = []
        self.problem = None         # short label, e.g. "Camera not found"
        self.hint = None

    def _fail(self, problem: str, hint: str) -> None:
        if self.problem is None:    # the first failure is the cause; later ones are fallout
            self.problem, self.hint = problem, hint

    @property
    def live(self) -> bool:
        return self.stage == LIVE

    def text(self) -> str:
        if self.problem:
            return self.problem
        if self.live:
            return "Streaming to " + " + ".join(self.outputs) if self.outputs else "Streaming"
        return self.stage

    def feed(self, line: str) -> None:
        s = line.strip()
        if "[MTP] Camera found" in s or s.startswith("[USB] Device found"):
            self.stage = FOUND
            self.no_usb_count = 0
        elif s.startswith("[USB] Opening interfaces") or s.startswith("[CCTRL] Sending init"):
            self.stage = CONNECTING
        elif "RET SUCCESS SET STATUS LENS MODE" in s:
            self.stage = CONNECTED
        elif s.startswith("[CCTRL] STREAM START"):
            self.stage = STARTING
        elif "Preview window open" in s or "Background stream active" in s:
            self.stage = LIVE

        for prefix, name in OUTPUTS:
            if s.startswith(prefix) and name not in self.outputs:
                self.outputs.append(name)

        if "VR360 camera not found via USB" in s:
            self.no_usb_count += 1
            self._fail("Camera not found",
                       NO_USB_FIRST if self.no_usb_count < 2 else NO_USB_AGAIN)
        elif "Access denied" in s or "Errno 13" in s:
            self._fail("Camera busy", "Another app or a leftover stream is using the camera. "
                                      "Close it and start again.")
        elif not self.live and (_CCTRL_ERR.match(line) or "No such device" in s):
            self._fail("Camera not responding", POWER_CYCLE)
        elif self.live and ("[VIDEO] Unwrap error" in s or "USB read timeout" in s):
            self._fail("Camera connection lost", "Check the cable. " + POWER_CYCLE)
        elif "STREAM STOP error (attempt 2)" in s or "did not stop in time" in s:
            self._fail("Camera may be stuck", POWER_CYCLE)

        m = _EXIT.match(s)
        if m and int(m.group(1)) != 0:
            self._fail("Stopped with an error", "See the log for details.")
