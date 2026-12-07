import struct
import sys
import threading
import usb.core
import time
import os
import queue
import av
from utils.dock_icon import show_preview_icon, hide_preview_icon

# Keys that close the preview window (q or ESC)
_QUIT_KEYS = {ord('q'), 27}

def unwrap_stream(ep_in_video):
    """Generator that reads from the USB endpoint, parses it, and
       yields only the HEVC payloads of '00VD' chunks on the fly.
    """
    buffer = bytearray()
    while True:
        try:
            chunk = ep_in_video.read(65536, timeout=5000)
            if not chunk:
                break
            buffer.extend(chunk)

            while True:
                pos_vd = buffer.find(b'00VD')
                pos_au = buffer.find(b'00AU')
                positions = [p for p in (pos_vd, pos_au) if p != -1]

                if not positions:
                    if len(buffer) > 7:
                        del buffer[:-7]
                    break

                first_pos = min(positions)
                if first_pos > 0:
                    del buffer[:first_pos]
                    continue

                if len(buffer) < 8:
                    break

                size = struct.unpack_from('>I', buffer, 4)[0]
                if len(buffer) < 8 + size:
                    break

                is_video = buffer.startswith(b'00VD')
                payload = buffer[8:8+size]

                if is_video:
                    yield bytes(payload[8:])

                del buffer[:8+size]
        except usb.core.USBTimeoutError:
            print("\n[VIDEO] Info: USB read timeout (end of stream or no data)")
            break
        except Exception as e:
            print(f"\n[VIDEO] Unwrap error: {e}")
            break


def _build_pp_pipeline(pp, cv2, np):
    """
    Pre-compute all OpenCV post-processing steps from config.
    Returns a list of callables (frame: ndarray) -> ndarray.
    Each op is independent so only enabled ones run.
    """
    ops = []
    if not pp.get("enabled", False):
        return ops

    # --- Saturation / Hue (HSV space) ---
    saturation = pp.get("saturation", 1.0)
    hue_shift  = pp.get("hue", 0.0)
    if saturation != 1.0 or hue_shift != 0.0:
        sat_scale = float(saturation)
        hue_deg   = float(hue_shift)
        def apply_hsv(img, _sat=sat_scale, _hue=hue_deg):
            hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.float32)
            if _hue != 0.0:
                hsv[:, :, 0] = (hsv[:, :, 0] + _hue) % 180.0
            if _sat != 1.0:
                hsv[:, :, 1] = np.clip(hsv[:, :, 1] * _sat, 0, 255)
            return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
        ops.append(apply_hsv)

    # --- Gamma (LUT, precomputed — O(1) per frame) ---
    gamma = pp.get("gamma", 1.0)
    if gamma is not None and gamma != 1.0:
        lut = np.array([
            int(((i / 255.0) ** (1.0 / float(gamma))) * 255)
            for i in range(256)
        ], dtype=np.uint8)
        def apply_gamma(img, _lut=lut):
            return cv2.LUT(img, _lut)
        ops.append(apply_gamma)

    # --- Unsharp mask (Gaussian blur + weighted blend) ---
    unsharp_amount = pp.get("unsharp_amount", 0.0)
    if unsharp_amount is not None and unsharp_amount != 0.0:
        msize = pp.get("unsharp_msize", 3)
        ksize = int(msize) | 1  # must be odd
        strength = float(unsharp_amount)
        def apply_unsharp(img, _k=ksize, _s=strength):
            blurred = cv2.GaussianBlur(img, (_k, _k), 0)
            return cv2.addWeighted(img, 1.0 + _s, blurred, -_s, 0)
        ops.append(apply_unsharp)

    # --- Denoise (bilateral: edge-preserving, much faster than atadenoise) ---
    if pp.get("denoise", False):
        # Bilateral cost scales with pixel count, so filter a downscaled copy
        # (denoise_scale 0.5 = ~4x cheaper) and upscale back. 1.0 = full res.
        scale = float(pp.get("denoise_scale", 0.5))
        scale = min(max(scale, 0.25), 1.0)
        def apply_denoise(img, _s=scale):
            if _s >= 1.0:
                return cv2.bilateralFilter(img, d=5, sigmaColor=50, sigmaSpace=50)
            h, w = img.shape[:2]
            small = cv2.resize(img, (int(w * _s), int(h * _s)),
                               interpolation=cv2.INTER_AREA)
            small = cv2.bilateralFilter(small, d=5, sigmaColor=50, sigmaSpace=50)
            return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
        ops.append(apply_denoise)

    return ops


def _save_raw_frame(path, frame):
    """Write one frame to disk (PNG if no extension). Never raises: a bad path
    must not interrupt the stream."""
    import cv2
    if not os.path.splitext(path)[1]:
        path += ".png"
    try:
        if not cv2.imwrite(path, frame):
            raise OSError("imwrite failed (does the folder exist and is it writable?)")
    except Exception as e:
        print(f"[CALIB] Could not save {path}: {e}")
        return
    print(f"[CALIB] Saved raw {frame.shape[1]}x{frame.shape[0]} frame to {path}")


def pipe_to_opencv(ep_in_video, fps=30, cam_width=1920, cam_height=960,
                   brightness=0, contrast=1.0, show_preview=True,
                   post_processing=None,
                   obs_stream=None, debug_timing=False, crop_16_9=True,
                   xr_stream=None, stitch=None, save_frame=None,
                   vcam_stream=None, control_stdin=False):
    """Threaded pipeline: decode → post-process → [preview, OBS, XR] (all independent)."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        print("[ERROR] To use preview, you must install opencv and numpy:")
        print("         pip install opencv-python numpy")
        return

    # --- Dual-fisheye stitching (dual-lens profiles): output is the full 2:1 equirect frame ---
    stitcher = None
    if stitch and stitch.get("enabled", False):
        try:
            from utils.stitch import DualFisheyeStitcher
            stitcher = DualFisheyeStitcher(cam_width, cam_height, cfg=stitch)
            crop_16_9 = False
            print(f"[STITCH] Dual-fisheye -> equirect {stitcher.out_w}x{stitcher.out_h}")
        except Exception as e:
            print(f"[STITCH] Disabled ({e})")

    # --- Output resolution and crop slice (computed once, reused per frame) ---
    target_aspect  = 16.0 / 9.0
    current_aspect = cam_width / cam_height

    if not crop_16_9:
        # Keep the full camera frame (e.g. 2:1 dual-lens) — no cropping
        out_width, out_height = cam_width, cam_height
        crop_sl = (slice(None), slice(None))
    elif current_aspect > target_aspect:
        # Wider than 16:9 — crop left/right
        out_height = cam_height
        out_width  = int(cam_height * target_aspect)
        offset     = (cam_width - out_width) // 2
        crop_sl    = (slice(None), slice(offset, offset + out_width))
    else:
        # Taller than 16:9 — crop top/bottom
        out_width  = cam_width
        out_height = int(cam_width / target_aspect)
        offset     = (cam_height - out_height) // 2
        crop_sl    = (slice(offset, offset + out_height), slice(None))

    # --- Direct OBS feed: Syphon (macOS, lowest latency) or MPEG-TS over UDP ---
    obs = None
    obs_stream = obs_stream or {}
    if obs_stream.get("enabled", False):
        mode = obs_stream.get("mode", "udp")
        if mode == "syphon":
            try:
                from utils.syphon_output import SyphonStreamer
                obs = SyphonStreamer(obs_stream.get("syphon_name", "Gear360"),
                                     out_width, out_height)
            except Exception as e:
                print(f"[SYPHON] Unavailable ({e}); falling back to UDP.")
                mode = "udp"
        if obs is None:
            try:
                from utils.obs_output import ObsStreamer
                obs = ObsStreamer(obs_stream.get("url", "udp://127.0.0.1:5000"),
                                  out_width, out_height, fps,
                                  int(obs_stream.get("bitrate", 8_000_000)),
                                  obs_stream.get("encoder", "auto"))
            except Exception as e:
                print(f"[OBS] Could not start OBS stream: {e}")

    # --- OBS Virtual Camera (no OBS window needed) via pyvirtualcam ---
    vcam = None
    vcam_stream = vcam_stream or {}
    if vcam_stream.get("enabled", False):
        try:
            from utils.vcam_output import VirtualCamStreamer
            vcam = VirtualCamStreamer(out_width, out_height, fps,
                                      vcam_stream.get("backend", "obs"))
        except ImportError:
            print("[VCAM] pyvirtualcam not installed (pip install pyvirtualcam; "
                  "needs Python <= 3.14).")
        except Exception as e:
            print(f"[VCAM] Could not start virtual camera: {e}\n"
                  "       Is OBS installed with its virtual camera approved, "
                  "and not currently running its own virtual camera?")

    # --- VR headset feed (WebRTC + WebXR page served over HTTPS) ---
    xr = None
    xr_stream = xr_stream or {}
    if xr_stream.get("enabled", False):
        try:
            from utils.xr_output import XrStreamer
            def _on_headset(m):
                if m.get("type") == "select":   # trigger/click: where the viewer pointed
                    print(f"[XR] select lon {m['lon']:.0f} lat {m['lat']:.0f}")
            xr = XrStreamer(out_width, out_height,
                            int(xr_stream.get("port", 8443)),
                            int(xr_stream.get("bitrate", 6_000_000)),
                            on_message=_on_headset,
                            effects=xr_stream.get("effects"),
                            overlays=xr_stream.get("overlays"))
        except Exception as e:
            print(f"[XR] Could not start headset stream: {e}")

    if show_preview:
        print(f"[OPENCV] Preview window open ({out_width}x{out_height} - 16:9). Press 'q' or 'ESC' to close.")
    else:
        print("[INFO] Preview GUI disabled. Background stream active. Press Ctrl+C to terminate.")

    # --- Pre-build OpenCV post-processing pipeline ---
    # Runtime-mutable values (changed live by the GUI over stdin; see control thread)
    live = {"preview": show_preview, "brightness": brightness, "contrast": contrast,
            "pp_ops": _build_pp_pipeline(post_processing or {}, cv2, np),
            "pp": dict(post_processing or {}), "preview_open": False}
    stop_request = threading.Event()   # set when the controlling GUI goes away

    # --- Queues (maxsize=1 everywhere: always latest frame, never backlog) ---
    raw_queue   = queue.Queue(maxsize=1)  # decode  → pp
    frame_queue = queue.Queue(maxsize=1)  # pp      → preview
    obs_queue   = queue.Queue(maxsize=1)  # pp      → OBS encoder
    vcam_queue  = queue.Queue(maxsize=1)  # pp      → virtual camera
    stop_event  = threading.Event()
    pp_count    = [0]

    # --- Optional timing stats (config: "debug_timing": true) ---
    stats = {"dec_ms": [], "pp_ms": [], "age_ms": [], "frames": 0}

    def _put_latest(q, item):
        """Non-blocking: drop stale, put newest."""
        try:
            q.get_nowait()
        except queue.Empty:
            pass
        try:
            q.put_nowait(item)
        except queue.Full:
            pass

    # ── Thread 1: HEVC decode ──────────────────────────────────────────────
    def decode_thread_func():
        codec_ctx = av.CodecContext.create("hevc", "r")
        try:
            codec_ctx.threads     = 1
            codec_ctx.flags      |= 524288  # AV_CODEC_FLAG_LOW_DELAY
            codec_ctx.flags2     |= 1       # AV_CODEC_FLAG2_FAST
            codec_ctx.thread_type = 0       # no frame-level threading
        except Exception:
            pass

        try:
            for payload in unwrap_stream(ep_in_video):
                if stop_event.is_set():
                    break
                t_usb = time.monotonic()
                packet = av.Packet(payload)
                packet.pts = None  # skip reorder buffer
                try:
                    for frame in codec_ctx.decode(packet):
                        # Minimal work: YUV→BGR only, push to pp
                        bgr = frame.to_ndarray(format='bgr24')
                        stats["dec_ms"].append((time.monotonic() - t_usb) * 1000)
                        _put_latest(raw_queue, (t_usb, bgr))
                except Exception as de:
                    print(f"[VIDEO] Decode error: {de}")
        except Exception as e:
            print(f"[VIDEO] Decoder loop exception: {e}")
        finally:
            _put_latest(raw_queue, None)

    # ── Thread 2: Post-process (crop, resize, filters) ────────────────────
    def pp_thread_func():
        while not stop_event.is_set():
            try:
                raw = raw_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if raw is None:
                _put_latest(frame_queue, None)
                _put_latest(obs_queue,   None)
                break

            t_usb, raw = raw
            t_pp = time.monotonic()
            try:
                pp_count[0] += 1
                if save_frame and pp_count[0] == 151:   # raw frame for lens calibration
                    _save_raw_frame(save_frame, raw)

                if stitcher:
                    frame = stitcher(raw)
                else:
                    # Crop (pre-sliced, zero-copy view), then resize to output
                    frame = cv2.resize(raw[crop_sl], (out_width, out_height))

                # Contrast / brightness
                c, b = live["contrast"], live["brightness"]
                if c != 1.0 or b != 0:
                    frame = cv2.convertScaleAbs(frame, alpha=c, beta=b)

                # OpenCV post-processing filters
                for op in live["pp_ops"]:
                    frame = op(frame)

            except Exception as pe:
                print(f"[VIDEO] PP error: {pe}")
                continue

            stats["pp_ms"].append((time.monotonic() - t_pp) * 1000)
            _put_latest(frame_queue, (t_usb, frame))
            if obs:
                _put_latest(obs_queue, frame)
            if vcam:
                _put_latest(vcam_queue, frame)
            if xr:
                try:
                    xr.send(frame)   # cheap: colour-convert + hand off to its own loop
                except Exception as xe:
                    print(f"[XR] Send error: {xe}")

    # ── Thread 3: OBS encoder/sender ──────────────────────────────────────
    def obs_thread_func():
        while not stop_event.is_set():
            try:
                frame = obs_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if frame is None:
                break
            try:
                obs.send(frame)
            except Exception as e:
                print(f"[OBS] Send error: {e}")

    # ── Thread 4: virtual camera sender ───────────────────────────────────
    def vcam_thread_func():
        while not stop_event.is_set():
            try:
                frame = vcam_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if frame is None:
                break
            try:
                vcam.send(frame)
            except Exception as e:
                print(f"[VCAM] Send error: {e}")

    # ── Live control: JSON lines on stdin from the GUI ─────────────────────
    def control_thread_func():
        import json
        for line in sys.stdin:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            try:
                if "preview" in msg:
                    live["preview"] = bool(msg["preview"])
                if "brightness" in msg:
                    live["brightness"] = float(msg["brightness"])
                if "contrast" in msg:
                    live["contrast"] = float(msg["contrast"])
                if isinstance(msg.get("post_processing"), dict):
                    live["pp"] = {**live["pp"], **msg["post_processing"]}
                    live["pp_ops"] = _build_pp_pipeline(live["pp"], cv2, np)
                print(f"[CONTROL] applied {sorted(msg)}")
            except Exception as e:
                print(f"[CONTROL] bad message {msg}: {e}")
        # EOF: the GUI exited. Stop cleanly so the camera still gets STREAM STOP.
        print("[CONTROL] stdin closed - stopping")
        stop_request.set()

    if control_stdin:
        threading.Thread(target=control_thread_func, daemon=True).start()

    # --- Start threads ---
    decode_thread = threading.Thread(target=decode_thread_func, daemon=True)
    pp_thread     = threading.Thread(target=pp_thread_func,     daemon=True)
    decode_thread.start()
    pp_thread.start()

    vcam_thread = None
    if vcam:
        vcam_thread = threading.Thread(target=vcam_thread_func, daemon=True)
        vcam_thread.start()

    obs_thread = None
    if obs:
        obs_thread = threading.Thread(target=obs_thread_func, daemon=True)
        obs_thread.start()

    # ── Main thread: preview display only ─────────────────────────────────
    last_report = time.monotonic()
    try:
        while True:
            try:
                frame = frame_queue.get(timeout=0.1)
            except queue.Empty:
                if stop_request.is_set():
                    break
                if not decode_thread.is_alive() and not pp_thread.is_alive():
                    break
                if live["preview"]:
                    if cv2.waitKey(1) & 0xFF in _QUIT_KEYS:
                        break
                elif live["preview_open"]:
                    cv2.destroyAllWindows(); cv2.waitKey(1); live["preview_open"] = False
                    hide_preview_icon()
                continue

            if frame is None:
                break
            t_usb, frame = frame

            if stop_request.is_set():
                break
            if live["preview"]:
                cv2.imshow("Gear 360 Live Preview", frame)
                if not live["preview_open"]:
                    show_preview_icon()   # distinct Dock icon for the preview process
                live["preview_open"] = True
                if cv2.waitKey(1) & 0xFF in _QUIT_KEYS:
                    break
            else:
                if live["preview_open"]:
                    cv2.destroyAllWindows(); cv2.waitKey(1); live["preview_open"] = False
                    hide_preview_icon()
                time.sleep(0.001)

            if debug_timing:
                stats["age_ms"].append((time.monotonic() - t_usb) * 1000)
                stats["frames"] += 1
                now = time.monotonic()
                if now - last_report >= 2.0:
                    def avg(k):
                        v = stats[k]; stats[k] = []
                        return sum(v) / len(v) if v else 0.0
                    print(f"[TIMING] {stats['frames']/(now-last_report):.1f} fps shown | "
                          f"decode {avg('dec_ms'):.1f} ms | pp {avg('pp_ms'):.1f} ms | "
                          f"USB-to-screen {avg('age_ms'):.1f} ms")
                    stats["frames"] = 0
                    last_report = now
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        # The decode thread is the only thing reading the camera's video pipe.
        # Once it exits, hand the pipe to a drain thread *before* the slow closes
        # below, or the camera stalls and then ignores STREAM STOP (Errno 60).
        decode_thread.join(timeout=3.0)
        from utils.cleanup import start_video_drain
        start_video_drain()
        if xr:
            xr.close()
        if vcam:
            if vcam_thread:
                vcam_thread.join(timeout=1.0)
            vcam.close()
        if obs:
            if obs_thread:
                obs_thread.join(timeout=1.0)
            obs.close()
        if live["preview_open"]:
            cv2.destroyAllWindows()
