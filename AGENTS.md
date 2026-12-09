# AGENTS.md — Gear 360 webcam

Streams a Samsung Gear 360 (SM-R210, 2017) over USB into OBS (Syphon or UDP) or a Quest headset. macOS only. Python, pyusb/libusb, PyAV (HEVC decode), OpenCV (preview/filters). No tests; verify against the real camera.

## Flow (`gear360_webcam.py`)
1. `switch_to_vr360()` — MTP commands to `04e8:6860` make the camera re-enumerate as `04e8:a50c` (`utils/mtp_switch.py`).
2. `wait_for_vr360()` → `open_interfaces()` claims interface 0: EP `0x02` OUT, `0x82` IN (CCTRL text), `0x81` IN (video).
3. `cctrl_sequence()` — set **profile, then lens mode**; `CCTRL STREAM START`.
4. `pipe_to_opencv()` (`utils/video_stream.py`) — threads: USB unwrap+HEVC decode → crop/filters → [preview (main thread), Syphon/UDP "obs" thread, XR send]. All queues are `maxsize=1` and drop stale frames (no backlog).
5. Exit → `emergency_stop()` (`utils/cleanup.py`) sends `CCTRL STREAM STOP`. atexit + SIGTERM/SIGHUP.

Video framing: chunks `00VD` (video, payload after an 8-byte sub-header is HEVC) and `00AU` (audio, ignored), 4-byte big-endian size at offset 4.

## Config
`config.json` (merged: defaults ← profile ← top-level keys ← CLI flags via `load_config(overrides)`). CLI flags are in `parse_args()`; they never write config. Profiles: dual `0/1/2`, single `50/51/52` with `-1` front / `-2` rear. See `gear360_profiles.md`, `cctrl_commands.md`.
`obs_stream.mode`: `syphon` (macOS default, lowest latency) or `udp`. `crop_to_16_9`: `auto` = crop single-lens only.

## Hard-won gotchas (do not relearn these)
- **Set the stream profile BEFORE lens mode.** Setting lens mode 0 (dual) first makes the camera stop answering; it then needs a power cycle.
- **Always end with STREAM STOP.** Killing the process without it, or stopping while video isn't being read, can wedge the camera (all commands time out → unplug/power-cycle). When backgrounding, stop with `kill -TERM` (background `nohup` jobs ignore SIGINT); never `kill -9`.
- **Keep draining video (EP 0x81) until STREAM STOP is acked.** If the decode thread exits (q/Esc/Ctrl+C) and nothing reads video while outputs close, the camera stalls and STREAM STOP times out (Errno 60) → power-cycle needed. `start_video_drain()` in `utils/cleanup.py` takes over the pipe at shutdown; `emergency_stop()` retries STOP once.
- Only one process can hold the camera. Check `pgrep -f gear360_webcam.py` before starting another (a leftover stream causes `Access denied`).
- macOS: `ptpcamerad` auto-claims the MTP device → `[Errno 13] Access denied`. `suppress_ptpcamerad()` kills it in a loop during the MTP switch. No Zadig/sudo needed.
- `CCTRL GET STATUS RESOLUTION` and `FRAME RATE` return a bare NAK (`15 02 03`) on this firmware; the resolution comes from the profile (config fallback). Other GETs work (`tools/probe_cctrl.py`).
- Dual-lens frames are 2:1; only profile 1/2 (1920x960) and 0 (2560x1280@15). 60 fps exists only in single-lens `50-x`.
- Delay budget: our pipeline is ~40–60 ms (`--debug-timing`); most remaining delay is the camera's HEVC encoder. OBS Media Source/UDP adds noticeably more, which is why Syphon is the default.
- macOS prints `objc: Class AVFFrameReceiver is implemented in both ...` (PyAV + OpenCV bundle FFmpeg). Benign so far.
- Windows support was removed (Zadig/WinUSB check, pyvirtualcam, .bat). Syphon is macOS-only; UDP and XR output are probably portable but untested off macOS.

## Virtual camera (`--vcam`)
`utils/vcam_output.py` (pyvirtualcam, `obs` backend) writes frames to the OBS Virtual Camera device so no OBS app is needed. `vcam_stream` config block; own queue/thread in `pipe_to_opencv`. Needs OBS installed + its camera extension approved once, and OBS's own virtual camera stopped. pyvirtualcam has no Python 3.15 wheel (requirements marker skips it). Send path verified with synthetic frames; not yet verified end-to-end with the camera.

## VR headset output (`--xr`)
`utils/xr_output.py` (aiortc + aiohttp, own asyncio thread) serves `web/` over HTTPS (self-signed cert in `.xr_cert/`, gitignored) and streams the post-processed frame as WebRTC H.264. Quest browser → `https://<LAN-IP>:8443` → three.js sphere + WebXR. `xr_stream` config block; data channel `ctrl` carries JSON (`XrStreamer.broadcast`). Verified in desktop Chromium and working on a real Quest.
Overlays/effects (Phase 2): JSON messages over the `ctrl` data channel — `text`/`marker` (head-locked `hud` or world-locked `lon`/`lat`/`dist`; lon 0 = front lens), `remove`, `clear`, `effect` (exposure/contrast/saturation/vignette/tint, GLSL in `web/app.js`), `reset_effects`. Drive from Python (`XrStreamer.show_text/show_marker/set_effect/...`), `xr_stream.effects`/`overlays` in config, `POST /api` (JSON object or list; LAN-open, no auth), or the slider page `https://<ip>:8443/control.html`. State is replayed to a headset on connect. Headset→Python: `select` (trigger/click lon/lat) and 5 Hz `pose`.

## Dual-lens stitching (`utils/stitch.py`)
Dual profiles 0/1/2 send **two raw fisheye circles side by side** (not equirect). `DualFisheyeStitcher` remaps them to a 2:1 equirect with a feathered blend (~6 ms @1920x960), on by default for `lens_mode` 0 (`--no-stitch` to disable, `stitch` config block to tune). Left half = front lens; equidistant model. Defaults (FOV 192°, circle centres/radius, lens B yaw 1.8 / pitch -2.3 / roll -0.1) were fitted from one 2560x1280 raw frame of one SM-R210; parallax on near objects still ghosts at the seam. `--save-frame out.png` dumps a raw frame (frame 150) for calibration. Lens B's exposure lags at startup (dark for ~1 s).

## GUI (`gear360_gui.py`, `gui/`)
Tkinter front-end: `./run_webcam.sh --gui`. Needs Tk in the venv Python (`brew install python-tk@3.14`, then recreate `.venv`). It never talks to the camera: `gui/runner.py` launches `gear360_webcam.py --settings-file <tmp.json> --control-stdin` as a child and stops it with **SIGTERM only** (never SIGKILL). Settings dict = the CLI override shape. Presets (full snapshots) live in `config.json` under `presets` (`utils/presets.py`, atomic writes); built-in camera `profiles` are read-only in the GUI (Save as copy only). Live over stdin (JSON lines handled in `pipe_to_opencv`): `preview`, `brightness`, `contrast`, `post_processing`; everything else (profile, outputs, stitch/crop) needs a restart. stdin EOF in the child = stop request, so a dead GUI still triggers STREAM STOP. Verified end-to-end with the real camera.
Layout (single column): preset combobox + `•••` menu (Save / Save as copy / Delete) on top; collapsible `Section` cards Camera (labelled lens buttons front/rear/both, then resolution/crop/stitch) / Outputs / Post-processing (on/off switch in its header) / Log inside a `ScrollArea`; each section starts with a collapsed "About this section" note and controls have hover `Tooltip`s (texts in `NOTES`/`TIPS` at the top of `gui/app.py`); fixed footer with Start/Stop, Preview toggle, Restart-to-apply, status. Outputs are chips; Syphon and UDP share `obs_stream`, so they are mutually exclusive (`v_obs` = off/syphon/udp). Custom widgets are Canvas-drawn in `gui/widgets.py` because aqua ttk can't be recoloured; cards use the exact `systemWindowBackgroundColor` (aqua ttk paints it behind combobox/scale/checkbutton), and light/dark is picked once at startup from `defaults read -g AppleInterfaceStyle` (no live switch). On a Canvas subclass, `.lift()` is the canvas-item raise; use `tk.Misc.lift(w)`. Tk 9 sends trackpad scrolling as `<TouchpadScroll>` (decode with `tk::PreciseScrollDeltas`), not `<MouseWheel>`; ttk combobox/scale wheel bindings are overridden to scroll the page so scrolling never changes a setting.

## Packaging (`packaging/`, `app_main.py`)
`packaging/build_app.sh` → `dist/Gear360.app` + `dist/Gear360-arm64.zip` (PyInstaller, arm64, ad-hoc signed; needs Homebrew Python with Tk; builds in `.venv-build`). One executable: no args = GUI, `--stream <flags>` = streamer (`app_main.py`); `gui/runner.py` re-launches itself with `--stream` when `sys.frozen`, and the single-instance `pgrep` matches the anchored regex `Gear360 --stream( |$)` (a bare `--stream` also hits Dropbox's `--streaming-schemes`). `utils/paths.py`: frozen → config/presets/`.xr_cert` live in `~/Library/Application Support/Gear360/` (default config auto-written on first run), `web/` from `sys._MEIPASS`. Don't sandbox the app (`killall ptpcamerad`). The build script deletes `Syphon.framework/Modules` (else codesign rejects the framework). Verified: build, GUI launch, `--stream --help`, imports/libusb/config seeding in a scrubbed env. Verified with the camera from the frozen binary (`--stream`): Syphon publish, XR server (HTTPS + bundled `web/`, cert in Application Support), clean STREAM STOP on SIGTERM. **Not yet verified:** GUI-driven start/stop in the .app, vcam, UDP, Quest viewing, window-close mid-stream, second-instance guard.

## Icons (`images/`, `assets/`, `utils/dock_icon.py`)
`images/` holds the source art (opaque white background). `tools/make_icons.py` cuts out the background and writes `assets/gear360-{on,off,preview}.png` plus `packaging/Gear360.icns` (the .app icon). Dock icons are swapped at runtime with AppKit (`set_dock_icon`): the GUI process shows `off` when idle and `on` while `StreamRunner.state == STREAMING`; the streamer child (the process that owns the OpenCV preview window, so it has its own Dock icon) switches to `preview` when the preview opens. Best effort, no-op off macOS. The preview process hides its Dock icon again (activation policy Accessory) when the preview closes/toggles off; it is shown (Regular) when it opens.
**Frozen app streamer = helper bundle**: `build_app.sh` creates `Contents/Helpers/Gear360 Preview.app` (own Info.plist `packaging/PreviewHelper-Info.plist` + `Gear360-Preview.icns`, a *copy* of the main binary because codesign rejects a symlinked executable, and a `Frameworks` symlink back to the main app) and `gui/runner.py` launches the child from it so the Dock label reads "Gear360 Preview". A process cannot rename itself at runtime (LSDisplayName comes from the bundle on disk). The single-instance pattern is `Gear360( Preview)? --stream( |$)`. The frozen child must line-buffer stdout (`app_main.py`): `PYTHONUNBUFFERED` isn't honoured, and without it the GUI never sees "Preview window open" (stuck on "Starting", log empty, icon never green).

## Tools
- `./run_webcam.sh [flags]` — venv + deps + run (macOS).
- `.venv/bin/python tools/probe_cctrl.py` — probe all GET commands (needs the camera, not streaming).

## Repo / git
`origin` = digiltd/Gear360-Mac-USB-Webcam (renamed from Gear360-Webcam; the macOS work was merged to `main` via PR #1, `--vcam` via PR #2); `upstream` = FedericoCoccarelli/Gear360-Webcam (no write access). Branch off `main` for new work. Commit trailer: `Co-Authored-By: Claude ...` as configured by the harness. `.venv/` and `__pycache__/` are gitignored.
