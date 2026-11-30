"""Probe every documented CCTRL GET command and print raw + parsed responses.

Run from the repo root:  .venv/bin/python tools/probe_cctrl.py
Queries each command twice: before STREAM START and while streaming.
"""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gear360_webcam import wait_for_vr360, open_interfaces
from utils.mtp_switch import switch_to_vr360
from utils.cctrl import cctrl_pack, cctrl_send, cctrl_sequence, flush_endpoint
from utils.cleanup import register_cleanup_handlers, register_usb_state, emergency_stop

GETS = [
    "CCTRL GET STATUS LENS MODE AVAILABLE",
    "CCTRL GET STATUS STREAM QUALITY PROFILE AVAILABLE",
    "CCTRL GET STATUS STREAM QUALITY PROFILE CURRENT",
    "CCTRL GET STATUS BATTERY LEVEL",
    "CCTRL GET STATUS TEMPERATURE WARNING LEVEL",
    "CCTRL GET STATUS FRAME RATE",
    "CCTRL GET STATUS BITRATE",
    "CCTRL GET STATUS RESOLUTION",
    "CCTRL GET STATUS OPTICAL METADATA OPAI",
    "CCTRL GET STATUS OPTICAL METADATA OPAX",
]

def raw_probe(ep_out, ep_in, cmd):
    flush_endpoint(ep_in)
    ep_out.write(cctrl_pack(cmd), timeout=3000)
    raw = bytes(ep_in.read(4096, timeout=3000))
    return raw

def run(ep_out, ep_in, label):
    print(f"\n===== {label} =====")
    for cmd in GETS:
        try:
            flush_endpoint(ep_in)
            parsed = cctrl_send(ep_out, ep_in, cmd)
            print(f"{cmd}\n  parsed: {parsed!r}")
            if not parsed:
                raw = raw_probe(ep_out, ep_in, cmd)
                print(f"  raw   : {raw[:200]!r}")
        except Exception as e:
            print(f"{cmd}\n  ERROR: {e}")
        time.sleep(0.1)

def main():
    register_cleanup_handlers()
    switch_to_vr360()
    dev = wait_for_vr360(15)
    ep_out, ep_in_cctrl, ep_in_video = open_interfaces(dev)
    register_usb_state(ep_out, ep_in_cctrl, dev)
    cctrl_sequence(ep_out, ep_in_cctrl, lens_mode=1, stream_quality_profile=52)
    run(ep_out, ep_in_cctrl, "BEFORE STREAM START")
    print("\nSTREAM START ->", cctrl_send(ep_out, ep_in_cctrl, "CCTRL STREAM START"))
    time.sleep(1.5)
    run(ep_out, ep_in_cctrl, "WHILE STREAMING")
    # Drain video so the camera can answer STREAM STOP cleanly
    import threading
    stop = threading.Event()
    def _drain():
        while not stop.is_set():
            try: ep_in_video.read(65536, timeout=500)
            except Exception: pass
    t = threading.Thread(target=_drain, daemon=True); t.start()
    emergency_stop("probe done")
    stop.set()

if __name__ == "__main__":
    main()
