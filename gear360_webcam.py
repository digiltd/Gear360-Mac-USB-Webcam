"""
gear360_webcam.py — Entry point for the Samsung Gear 360 virtual webcam.

Startup sequence:
  1. Switch camera to VR360 mode    (utils/mtp_switch.py)
  2. Wait for USB re-enumerate
  3. Open USB interfaces
  4. Send CCTRL init sequence       (utils/cctrl.py)
  5. Start STREAM and pipe video    (utils/video_stream.py)
  6. On exit: send STREAM STOP      (utils/cleanup.py)
"""

import os
import sys
import time

# Force UTF-8 stdout so binary framing bytes from the camera don't produce
# garbled characters in the terminal.
if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

import usb.core
import usb.util

from utils.usb_backend  import get_backend
from utils.mtp_switch   import switch_to_vr360
from utils.cctrl        import cctrl_sequence, cctrl_send
from utils.video_stream import pipe_to_opencv
from utils.config       import load_config, parse_cctrl_profile
from utils.cleanup      import register_cleanup_handlers, register_usb_state, emergency_stop

# VID/PID of the camera in VR360 streaming mode (from pcap: 04e8:a50c)
VID_VR360 = 0x04e8
PID_VR360 = 0xa50c


# ---------------------------------------------------------------------------
# USB helpers
# ---------------------------------------------------------------------------

def wait_for_vr360(timeout: int = 15):
    """Poll USB until the Gear 360 re-enumerates as a VR360 device."""
    print(f"[USB] Waiting for VR360 device {VID_VR360:04x}:{PID_VR360:04x}...")
    t0      = time.time()
    backend = get_backend()
    while time.time() - t0 < timeout:
        dev = usb.core.find(idVendor=VID_VR360, idProduct=PID_VR360, backend=backend)
        if dev:
            print("[USB] Device found!")
            return dev
        time.sleep(0.5)
    raise RuntimeError("Timeout: VR360 camera not found via USB")


def open_interfaces(dev):
    """Claim Interface 0 and return (ep_out, ep_in_cctrl, ep_in_video)."""
    try:
        dev.set_configuration()
    except Exception as e:
        print(f"[USB] Info: set_configuration failed (normal on macOS): {e}")

    intf = dev[0].interfaces()[0]
    if sys.platform.startswith("linux"):
        try:
            if dev.is_kernel_driver_active(intf.bInterfaceNumber):
                dev.detach_kernel_driver(intf.bInterfaceNumber)
        except Exception:
            pass
    usb.util.claim_interface(dev, intf.bInterfaceNumber)

    ep_out      = usb.util.find_descriptor(intf, custom_match=lambda e: e.bEndpointAddress == 0x02)
    ep_in_cctrl = usb.util.find_descriptor(intf, custom_match=lambda e: e.bEndpointAddress == 0x82)
    ep_in_video = usb.util.find_descriptor(intf, custom_match=lambda e: e.bEndpointAddress == 0x81)

    return ep_out, ep_in_cctrl, ep_in_video


def query_active_resolution(ep_out, ep_in_cctrl,
                             fallback_w: int, fallback_h: int) -> tuple[int, int]:
    """Ask the camera for its current resolution; return fallback on failure."""
    try:
        resp = cctrl_send(ep_out, ep_in_cctrl, "CCTRL GET STATUS RESOLUTION")
        print(f"[CCTRL] Camera active resolution: {resp}")
        if resp:
            res_str = resp.split()[-1]
            if "x" in res_str:
                w, h = res_str.split("x")
                width, height = int(w), int(h)
                print(f"[CCTRL] Dynamic resolution: {width}x{height}")
                return width, height
    except Exception as e:
        print(f"[CCTRL] Warning: could not query resolution, using config defaults: {e}")
    return fallback_w, fallback_h


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def parse_args(argv=None) -> dict:
    """Parse command-line flags into a config-override dict."""
    import argparse
    ap = argparse.ArgumentParser(
        description="Stream a Samsung Gear 360 (SM-R210) over USB to OBS. "
                    "Flags override config.json for this run only.")
    ap.add_argument("--profile", metavar="ID",
                    help="stream profile, e.g. 1 (dual), 51-1 (front 1080p30), 52-2 (rear 720p)")
    ap.add_argument("--preview", action=argparse.BooleanOptionalAction,
                    help="show/hide the local preview window")
    ap.add_argument("--obs", action=argparse.BooleanOptionalAction,
                    help="enable/disable the UDP feed to OBS")
    ap.add_argument("--crop", action=argparse.BooleanOptionalAction,
                    help="force/skip the 16:9 crop (default: crop single-lens, keep full frame for dual)")
    ap.add_argument("--obs-mode", choices=["syphon", "udp"],
                    help="how to feed OBS: syphon (macOS, lowest latency) or udp (Media Source)")
    ap.add_argument("--obs-url", metavar="URL", help="OBS feed target, e.g. udp://127.0.0.1:5000")
    ap.add_argument("--bitrate", type=int, metavar="BPS", help="OBS encoder bitrate in bits/s")
    ap.add_argument("--xr", action=argparse.BooleanOptionalAction,
                    help="serve the feed to a VR headset (Quest) at https://<LAN-IP>:<xr-port>")
    ap.add_argument("--vcam", action=argparse.BooleanOptionalAction,
                    help="publish to the OBS Virtual Camera directly (OBS app not needed; needs pyvirtualcam)")
    ap.add_argument("--stitch", action=argparse.BooleanOptionalAction,
                    help="stitch dual-fisheye to equirect (default on for dual-lens profiles)")
    ap.add_argument("--save-frame", metavar="PNG",
                    help="save one raw decoded frame to PNG (for lens calibration), then keep streaming")
    ap.add_argument("--xr-port", type=int, metavar="PORT", help="HTTPS port for the headset page (default 8443)")
    ap.add_argument("--debug-timing", action=argparse.BooleanOptionalAction,
                    help="print per-stage timing every 2 seconds")
    ap.add_argument("--settings-file", metavar="JSON",
                    help="JSON file of config overrides (used by the GUI); explicit flags still win")
    ap.add_argument("--control-stdin", action="store_true",
                    help="accept live JSON control lines on stdin (used by the GUI)")
    a = ap.parse_args(argv)

    o: dict = {}
    if a.settings_file:
        import json
        with open(a.settings_file) as f:
            o = json.load(f)
    if a.control_stdin:              o["control_stdin"] = True
    base = o
    o = {}
    if a.profile is not None:        o["stream_quality_profile"] = a.profile
    if a.preview is not None:        o["preview"] = a.preview
    if a.debug_timing is not None:   o["debug_timing"] = a.debug_timing
    obs = {}
    if a.obs is not None:            obs["enabled"] = a.obs
    if a.crop is not None:           o["crop_to_16_9"] = a.crop
    if a.obs_mode is not None:       obs["mode"] = a.obs_mode
    if a.obs_url is not None:        obs["url"] = a.obs_url
    if a.bitrate is not None:        obs["bitrate"] = a.bitrate
    if obs:                          o["obs_stream"] = obs
    if a.vcam is not None:           o["vcam_stream"] = {"enabled": a.vcam}
    if a.stitch is not None:         o["stitch"] = {"enabled": a.stitch}
    if a.save_frame is not None:     o["save_frame"] = a.save_frame
    xr = {}
    if a.xr is not None:             xr["enabled"] = a.xr
    if a.xr_port is not None:        xr["port"] = a.xr_port
    if xr:                           o["xr_stream"] = xr
    # flags win over the settings file (dict blocks merge key by key)
    for k, v in o.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = {**base[k], **v}
        else:
            base[k] = v
    return base


def main() -> None:
    overrides = parse_args()
    # Step 0: register emergency cleanup handlers (terminal close, SIGTERM, etc.)
    register_cleanup_handlers()

    # Step 2: load configuration
    config = load_config(overrides)

    # Step 3: switch camera from MTP to VR360 mode
    switch_to_vr360()

    # Step 4: wait for re-enumerate
    dev = wait_for_vr360(timeout=15)

    # Step 5: open USB interfaces
    print("[USB] Opening interfaces...")
    try:
        ep_out, ep_in_cctrl, ep_in_video = open_interfaces(dev)
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"[USB] ERROR opening interfaces: {e}")
        print("      Quit Image Capture / Android File Transfer, and make sure libusb is installed (brew install libusb)")
        sys.exit(1)

    # Expose handles so emergency_stop() can reach them from any context
    register_usb_state(ep_out, ep_in_cctrl, dev, ep_in_video)

    print(
        f"[USB] ep_out=0x{ep_out.bEndpointAddress:02X}  "
        f"ep_in_cctrl=0x{ep_in_cctrl.bEndpointAddress:02X}  "
        f"ep_in_video=0x{ep_in_video.bEndpointAddress:02X}"
    )

    # Step 6: CCTRL init sequence
    cctrl_profile = parse_cctrl_profile(config.get("stream_quality_profile", 51))
    print("[CCTRL] Sending initialization sequence...")
    cctrl_sequence(
        ep_out, ep_in_cctrl,
        lens_mode=config.get("lens_mode", 1),
        stream_quality_profile=cctrl_profile,
    )

    # Step 7: STREAM START
    print("[CCTRL] STREAM START...")
    resp = cctrl_send(ep_out, ep_in_cctrl, "CCTRL STREAM START")
    print(f"  -> {resp}")
    if "SUCCESS" not in resp:
        print("[CCTRL] STREAM START failed!")
        sys.exit(1)

    # Step 8: query actual resolution, then start video pipeline
    actual_width, actual_height = query_active_resolution(
        ep_out, ep_in_cctrl,
        fallback_w=config.get("cam_width",  1920),
        fallback_h=config.get("cam_height", 1080),
    )

    try:
        pipe_to_opencv(
            ep_in_video,
            fps=config.get("fps", 30),
            cam_width=actual_width,
            cam_height=actual_height,
            brightness=config.get("brightness", 0),
            contrast=config.get("contrast", 1.0),
            show_preview=config.get("preview", True),
            post_processing=config.get("post_processing", {}),
            obs_stream=config.get("obs_stream", {}),
            xr_stream=config.get("xr_stream", {}),
            vcam_stream=config.get("vcam_stream", {}),
            stitch=({**config.get("stitch", {}),
                     "enabled": config.get("stitch", {}).get("enabled", True)
                                and config.get("lens_mode", 1) == 0}),
            save_frame=config.get("save_frame"),
            debug_timing=config.get("debug_timing", False),
            control_stdin=bool(config.get("control_stdin", False)),
            # "crop_to_16_9": null/auto = crop single-lens only; true/false forces it
            crop_16_9=(config.get("lens_mode", 1) != 0
                       if config.get("crop_to_16_9") in (None, "auto")
                       else bool(config["crop_to_16_9"])),
        )
    except KeyboardInterrupt:
        print("\n[INFO] Interrupted by user")
    finally:
        # emergency_stop() is idempotent — safe even if the console handler
        # already triggered it on a forced close.
        emergency_stop("normal shutdown")


if __name__ == "__main__":
    main()