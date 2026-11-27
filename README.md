# Gear 360 (SM-R210) as USB Webcam

A modular Python tool to stream live video from the Samsung Gear 360 (SM-R210) over USB, apply real-time cropping to a 16:9 aspect ratio matching the active profile's target resolution, and stream it into OBS or a VR headset.

**Platform:** macOS only (developed and tested there). Syphon is macOS-only, and Windows is not supported: the Zadig/WinUSB and virtual-camera setup were removed. Linux may work but is untested.

## macOS

No USB driver swap or virtual camera driver is needed. Frames go straight into OBS, either through **Syphon** (default, lowest latency) or **MPEG-TS over UDP**.

1. `./run_webcam.sh` (creates a venv, installs deps, starts streaming). If libusb is missing: `brew install libusb`.
2. Quit Image Capture / Android File Transfer first, as they grab the camera in MTP mode. (The script also keeps killing macOS's `ptpcamerad`, which otherwise causes "Access denied".)
3. Optional flags override `config.json` for one run, e.g. `./run_webcam.sh --profile 52-1 --no-preview`
   (`--profile`, `--[no-]preview`, `--[no-]obs`, `--obs-mode syphon|udp`, `--obs-url`, `--bitrate`, `--[no-]crop`, `--[no-]debug-timing`; see `--help`).
4. Stop with `q`/Esc in the preview or Ctrl+C so the camera receives STREAM STOP. If the camera ever stops responding, power-cycle it.

### OBS: Syphon (default, `"obs_stream": {"mode": "syphon"}`)
Add Source -> **Syphon Client** -> choose `Gear360 (Python)`. Frames are shared via the GPU with no encoding or buffering. Needs OBS 30+ (built-in Syphon plugin) and `syphon-python` (installed by `run_webcam.sh`).

### OBS: UDP (`--obs-mode udp`)
Add Source -> **Media Source**, untick *Local File*, Input `udp://127.0.0.1:5000`, Input Format `mpegts`. For the lowest delay set Network Buffering to its minimum and untick *Use hardware decoding*. URL, `bitrate` and `encoder` (`libx264` or `h264_videotoolbox`) are under `obs_stream` in `config.json`. Expect noticeably more delay than Syphon.

### Notes
- **Dual lens** (`stream_quality_profile` `0`, `1`, `2`) outputs a 2:1 frame (two fisheye circles). It is not cropped by default; single-lens profiles are cropped to 16:9. Override with `crop_to_16_9` (`"auto"`/`true`/`false`) or `--[no-]crop`.
- Dual-lens frame rate is limited to 30 fps (profile 1); 60 fps is single-lens only (profile `50-x`).

---

## How to Use

1. Configure Settings:
   Edit `config.json` to change the stream parameters:
   - `"preview"`: Set `true` to show a local preview window, or `false` to run headlessly in the background.
   - `"stream_quality_profile"`: Choose the profile ID. For single lens modes, use hyphenated naming to specify which lens to stream (e.g., `"51-1"` for front lens, `"51-2"` for rear lens). See `gear360_profiles.md` for a full list.
   - `"ffmpeg_post_processing"`: Configuration for real-time video adjustment using FFmpeg filters.
     - `"enabled"`: Enable/disable all FFmpeg filters (`true` or `false`).
     - `"saturation"`: Color saturation multiplier. Range: `0.0` (grayscale) to `3.0`.
     - `"unsharp_msize"`: Size of the sharpening matrix (must be an odd integer). Range: `3` to `23`.
     - `"unsharp_amount"`: Strength of the sharpening/blurring effect. Range: `-2.0` (blur) to `5.0` (sharpen).
     - `"gamma"`: Mid-tone brightness correction. Range: `0.1` to `10.0`. Default: `1.0`.
     - `"hue"`: Hue rotation in degrees. Range: `-180.0` to `180.0`.
     - `"denoise"`: Enable or disable the `atadenoise` noise reduction filter (`true` or `false`).

2. Run the Streamer:
   ```bash
   ./run_webcam.sh
   ```
   Then add the feed in OBS (Syphon Client or Media Source, see above).

---

## File Structure

- `gear360_webcam.py`: Main entry point coordinating initialization, connection, and loop lifecycle.
- `run_webcam.sh`: Creates a venv, installs dependencies and starts the program.
- `config.json`: Unified configuration containing active parameters and the list of profiles.
- `utils/`:
  - `mtp_switch.py`: Triggers the MTP to VR360 USB bulk streaming state.
  - `cctrl.py`: Encapsulates packet definitions and camera configuration commands.
  - `video_stream.py`: Decodes HEVC frames via PyAV, crops/scales, applies filters, and feeds the preview, OBS output and VR headset output.
  - `syphon_output.py` / `obs_output.py`: macOS Syphon and MPEG-TS-over-UDP outputs for OBS.
  - `usb_backend.py`: Locates libusb and suppresses macOS `ptpcamerad`.
- `tools/probe_cctrl.py`: Queries every CCTRL GET command and prints raw responses.
- `AGENTS.md`: Architecture notes and gotchas for AI agents / new contributors.
- `cctrl_commands.md`: Command reference guide.
- `gear360_profiles.md`: Detailed list of supported camera quality profiles.

---

## Credits

- libusb and PyUSB projects for USB communication capabilities
