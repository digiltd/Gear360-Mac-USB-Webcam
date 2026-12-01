# Gear 360 (SM-R210) as a USB webcam: OBS and VR

Stream the live feed of a Samsung Gear 360 (2017, SM-R210) over USB, then do one of two things with it:

- **Use it in OBS** as a low-latency source (flat 16:9 from one lens, or the full 360° picture).
- **Watch it live in a VR headset** (Meta Quest 2/3) in the headset's browser, with graphics and effects you can add on top.

```
Camera --USB--> this program (decode, stitch, filters) --+--> OBS (Syphon or UDP)
                                                          +--> Quest browser (WebRTC + WebXR)
                                                          +--> preview window
```

> **Credit, and a note for Windows users.** This is a fork of
> **[FedericoCoccarelli/Gear360-Webcam](https://github.com/FedericoCoccarelli/Gear360-Webcam)**.
> All the hard work of working out how to talk to the camera over USB (the MTP → VR360 switch, the CCTRL
> protocol, the video framing) comes from that project, and this one wouldn't exist without it.
> This fork is **macOS only**: it drops the Windows driver setup and virtual camera, and adds Syphon output,
> dual-lens stitching and the VR mode. **If you're on Windows, you're probably better off using the original.**

---

## Quick start

> **Note:** if **Image Capture** or **Android File Transfer** happen to be running, quit them first, as they grab the camera before this tool can.

1. Plug the camera in over USB and switch it on.
2. Run:
   ```bash
   ./run_webcam.sh
   ```
   The first run creates a Python virtual environment and installs dependencies. If libusb is missing, `brew install libusb`.
3. A preview window opens. **Stop with `q` or Esc** in the preview, or Ctrl+C in the terminal. This lets the camera shut its stream down cleanly (see [Troubleshooting](#troubleshooting)).



That's the default: profile `1` (dual-lens 360° at 1920x960, 30 fps), stitched, previewed, and published to OBS over Syphon.

**What do you want to do?**

| Goal | Command |
| :--- | :--- |
| Flat 1080p webcam from the front lens, into OBS | `./run_webcam.sh --profile 51-1` |
| 360° video into OBS (equirectangular) | `./run_webcam.sh --profile 1` |
| Watch live in a Quest headset | `./run_webcam.sh --profile 1 --xr` |
| Headless (no window), headset only | `./run_webcam.sh --profile 1 --no-preview --no-obs --xr` |

---

## Profiles

### The idea

A **profile** is a preset stored in the camera that bundles three things: **resolution**, **frame rate** and **which lens (or both) to use**. You pick one profile ID and the program does the rest: it tells the camera, then sizes the pipeline to match.

The ID has two parts:

- The **number** picks the quality/size: `0`, `1`, `2` are the dual-lens (360°) presets; `50`, `51`, `52` are the single-lens presets.
- For single-lens profiles, a **suffix** picks the lens: `-1` = front, `-2` = rear (e.g. `51-1`, `52-2`). If you write just `51`, you get `51-1`.

| Profile | Lens | Resolution | FPS | Output shape | Typical use |
| :---: | :--- | :---: | :---: | :--- | :--- |
| `0` | both | 2560x1280 | 15 | 2:1 (360°) | Sharpest 360°. Static scenes only: 15 fps looks choppy with movement. |
| `1` | both | 1920x960 | 30 | 2:1 (360°) | **Default.** Best balance for 360° and VR. |
| `2` | both | 1920x960 | 15 | 2:1 (360°) | 360° at lower bandwidth/CPU. |
| `50-1` / `50-2` | front / rear | 1920x1080 | 60 | 16:9 | Smoothest flat video (fast motion, screen capture). |
| `51-1` / `51-2` | front / rear | 1920x1080 | 30 | 16:9 | Standard Full HD webcam. |
| `52-1` / `52-2` | front / rear | 1280x720 | 30 | 16:9 | Lighter HD; use if 1080p stutters. |

The full list, as reported by the camera, is in [`gear360_profiles.md`](gear360_profiles.md).

### Choosing one

- **"I want a normal webcam in OBS."** A single-lens profile: `51-1` for the front lens (`51-2` for the rear). Output is cropped to 16:9. Use `50-1` if you need 60 fps.
- **"I want a 360° feed."** A dual-lens profile: `1` normally, `0` if the scene is still and you want more detail, `2` to save bandwidth.
- **"I want to watch it in VR."** Dual-lens only (`0`, `1` or `2`). Single-lens video is flat, so it makes no sense wrapped around you. Start with `1`.

### Examples

```bash
./run_webcam.sh --profile 51-1     # front lens, 1080p30, cropped to 16:9, into OBS
./run_webcam.sh --profile 50-2     # rear lens, 1080p60
./run_webcam.sh --profile 52-1     # front lens, 720p30 (lighter on the USB link and CPU)
./run_webcam.sh --profile 1        # 360° stitched, 1920x960 @ 30 fps
./run_webcam.sh --profile 0        # 360° stitched, 2560x1280 @ 15 fps
```

To make a profile your default instead of passing it every time, set it in `config.json`:

```json
{ "stream_quality_profile": "51-1" }
```

> **Why do 360° profiles top out at 30 fps?** That's the camera: 60 fps only exists for single-lens profiles (`50-x`), and the 2560x1280 profile is limited to 15 fps.

---

## Command-line flags

Flags override `config.json` **for that run only**. They never write to it. Run `./run_webcam.sh --help` for the built-in list.

| Flag | What it does |
| :--- | :--- |
| `--profile ID` | Which [profile](#profiles) to use. |
| `--preview` / `--no-preview` | Show or hide the local preview window. Hide it for headless runs. |
| `--obs` / `--no-obs` | Turn the OBS output on or off. |
| `--obs-mode syphon\|udp` | How frames reach OBS (see [OBS](#obs)). |
| `--obs-url URL` | Target for UDP mode, e.g. `udp://127.0.0.1:5000`. |
| `--bitrate BPS` | Encoder bitrate for UDP mode, in bits per second. |
| `--crop` / `--no-crop` | Force or skip the 16:9 crop. Default: crop single-lens, keep the full frame for dual-lens. |
| `--stitch` / `--no-stitch` | Stitch the two fisheye circles into a 360° picture. On by default for dual-lens profiles. |
| `--vcam` / `--no-vcam` | Publish straight to the **OBS Virtual Camera** with no OBS app running (see [Virtual camera](#virtual-camera-no-obs-app)). |
| `--xr` / `--no-xr` | Serve the feed to a VR headset (see [VR mode](#vr-mode-quest)). |
| `--xr-port PORT` | Port for the headset page. Default `8443`. |
| `--save-frame FILE.png` | Save one raw camera frame to a PNG (for calibrating the stitch), then keep streaming. |
| `--debug-timing` / `--no-debug-timing` | Print per-stage delay stats every 2 seconds. |

### Breaking down some examples

```bash
./run_webcam.sh --profile 51-1 --no-preview
```
`--profile 51-1`: front lens, 1080p at 30 fps. `--no-preview`: don't open a window; it just runs and feeds OBS. Stop it with Ctrl+C.

```bash
./run_webcam.sh --profile 1 --obs-mode udp --obs-url udp://127.0.0.1:5000 --bitrate 6000000
```
`--obs-mode udp`: send to OBS as an H.264 stream instead of Syphon. `--obs-url`: where to send it (here, this machine, port 5000). `--bitrate 6000000`: 6 Mbit/s. Lower it if OBS stutters.

```bash
./run_webcam.sh --profile 1 --xr
```
`--profile 1`: dual-lens 360°. `--xr`: also start the headset server. The terminal prints a `https://<your-ip>:8443` address to open on the Quest. The preview and OBS output keep working alongside it.

```bash
./run_webcam.sh --profile 1 --no-preview --no-obs --xr --xr-port 9000
```
Headset only, nothing else: no window (`--no-preview`), no OBS output (`--no-obs`), headset page on port 9000 instead of 8443.

```bash
./run_webcam.sh --profile 1 --no-stitch
```
Output the raw side-by-side fisheye frame, unstitched. Useful if you want to stitch it yourself elsewhere.

```bash
./run_webcam.sh --profile 51-1 --crop       # (already the default for single lens)
./run_webcam.sh --profile 1 --crop          # force a 16:9 crop of the 360° frame (rarely wanted)
```

```bash
./run_webcam.sh --profile 1 --debug-timing
```
Prints, every 2 s, the frame rate, decode time, processing time and total "USB-to-screen" delay. Use it to see where latency comes from.

---

## OBS

The program feeds OBS directly. No virtual camera or driver install is needed.

### Virtual camera (no OBS app)
`./run_webcam.sh --vcam --no-obs` makes the camera appear as **OBS Virtual Camera** in Zoom, Meet, FaceTime, etc. without opening OBS. One-time setup: install OBS, open it, click **Start Virtual Camera** once to approve the system extension, then quit OBS. Don't run OBS's own virtual camera at the same time. Needs `pyvirtualcam`, which has no wheel for Python 3.15 yet; use a venv on Python 3.14 or older. `--no-obs` skips the Syphon feed, which you don't need here.

### Syphon (default, lowest latency)
In OBS: **Add Source → Syphon Client → `Gear360 (Python)`**. Frames are shared on the GPU with no encoding or buffering. Needs OBS 30+ (built-in Syphon plugin).

### UDP (`--obs-mode udp`)
In OBS: **Add Source → Media Source**, untick *Local File*, set **Input** to `udp://127.0.0.1:5000` and **Input Format** to `mpegts`. For the least delay, set Network Buffering to its minimum and untick *Use hardware decoding*. Expect noticeably more delay than Syphon.

The URL, `bitrate` and `encoder` (`libx264` or `h264_videotoolbox`) live under `obs_stream` in `config.json`.

---

## VR mode (Quest)

Watch the live 360° feed in a Meta Quest 2/3, with the computer in the middle.

**The computer does the stitching.** The camera sends two raw fisheye circles; the program stitches them into a single flat, rectangular **equirectangular** image (2:1, e.g. 1920x960), the same format as any standard 360° video. That finished image is streamed over your network (WebRTC) to a page in the headset's browser, which wraps it around you on a sphere (three.js/WebXR). The headset only has to display it, so there's no stitching work on the Quest. Because the page is real 3D, you can also place graphics in the scene and apply effects.

**Requirements:** the computer and the headset on the same network, and a dual-lens profile (`0`, `1` or `2`).

### Set up
1. Start the stream:
   ```bash
   ./run_webcam.sh --profile 1 --xr
   ```
   The terminal prints something like `[XR] Open on the headset: https://192.168.1.50:8443`.
2. In the **Quest browser**, open that address.
3. The page uses a self-signed certificate (WebXR requires HTTPS). Accept the browser warning once (*Advanced → proceed*).
4. Tap **Tap / click to connect**, then **Enter VR**.

You can open the same address in desktop Chrome first to check it works: drag to look around.

> The first time, macOS may ask whether Python can accept incoming network connections. Allow it, or the headset can't reach the computer. The page also loads three.js from a CDN, so the headset needs internet access.

### Overlays and effects
Once connected you can push graphics and effects into the headset live. The simplest way is the control page:

**`https://<your-ip>:8443/control.html`** (open it on a laptop or phone): sliders for exposure, contrast, saturation and vignette, and a box to show text either **head-locked** (stays in front of you, like a HUD) or **world-locked** (fixed at a longitude/latitude in the scene).

You can also send commands directly. Examples (`-k` accepts the self-signed certificate):

```bash
# Head-locked text
curl -k -X POST https://192.168.1.50:8443/api -d '{"type":"text","id":"hud","text":"Recording"}'

# World-locked text: lon 0 = straight ahead (front lens), +90 = right, lat +90 = up
curl -k -X POST https://192.168.1.50:8443/api \
  -d '{"type":"text","id":"door","text":"Exit","mode":"world","lon":90,"lat":0,"dist":5}'

# A marker ring with a label that disappears after 10 seconds
curl -k -X POST https://192.168.1.50:8443/api \
  -d '{"type":"marker","id":"m1","lon":-40,"lat":5,"label":"Look here","ttl":10}'

# Effects: darker edges and richer colour
curl -k -X POST https://192.168.1.50:8443/api \
  -d '[{"type":"effect","name":"vignette","value":0.5},{"type":"effect","name":"saturation","value":1.4}]'

# Remove one overlay / everything / reset effects
curl -k -X POST https://192.168.1.50:8443/api -d '{"type":"remove","id":"door"}'
curl -k -X POST https://192.168.1.50:8443/api -d '{"type":"clear"}'
curl -k -X POST https://192.168.1.50:8443/api -d '{"type":"reset_effects"}'
```

| Message `type` | Fields |
| :--- | :--- |
| `text` | `id`, `text`, `mode` (`hud` default, or `world`), `lon`, `lat`, `dist` (world), `pos` `[x,y,z]` (hud), `size`, `color`, `ttl` |
| `marker` | `id`, `lon`, `lat`, `dist`, `size`, `label`, `color`, `ttl` |
| `effect` | `name` = `exposure`, `contrast`, `saturation`, `vignette` or `tint` (`[r,g,b]`), `value` |
| `remove` / `clear` / `reset_effects` | `id` / none / none |

To start with effects or overlays already applied, put them in `config.json`:

```json
"xr_stream": {
  "enabled": true,
  "effects":  { "vignette": 0.4, "saturation": 1.2 },
  "overlays": [ { "type": "text", "id": "title", "text": "Workshop cam" } ]
}
```

Overlays and effects are remembered and re-sent when a headset reconnects. From Python you can call `XrStreamer.show_text(...)`, `show_marker(...)`, `set_effect(...)` and friends (`utils/xr_output.py`). The headset also reports back where you pointed (trigger or click) and which way you're looking; the program prints `[XR] select ...` for trigger/click events.

> **Security:** `/api` has no password. Anyone on your network who can reach the port can put overlays in your headset. Only run it on a network you trust.

### What to expect
- **Latency:** our own processing is about 40-60 ms. On top of that come the camera's video encoder (the biggest part) and WebRTC. Head tracking happens inside the headset, so looking around stays smooth even though the picture updates at 15-30 fps.
- **Sharpness:** a 1920x960 360° frame spread over the whole sphere looks soft in a headset. Profile `0` (2560x1280) is sharper but runs at 15 fps.
- **Status:** tested end to end with the real camera and a Quest headset.

---

## 360° stitching

In dual-lens profiles the camera does **not** send a finished panorama. It sends two raw fisheye circles side by side (left = front lens, right = rear lens). This program remaps them into a standard 2:1 **equirectangular** frame, blending across the seam, in about 6 ms per frame. It runs before the filters, so the preview, OBS and VR all get the stitched picture.

It works well with default settings on the SM-R210. Two honest limitations: objects very close to the camera will show a little **parallax** at the seam (the lenses are a few centimetres apart), and the two lenses' exposure may differ slightly.

To tune it, add a `stitch` block to `config.json`:

```json
"stitch": {
  "swap": false,
  "fov": 195,
  "feather": 12,
  "lens_a": { "cx": 0, "cy": 0, "radius": 1.0 },
  "lens_b": { "cx": 0, "cy": 0, "radius": 1.0, "yaw": 0, "pitch": 0, "roll": 0 }
}
```

- `swap`: set `true` if front and back are the wrong way round.
- `fov`: each lens's field of view in degrees. If black rings or stretching show near the seam, adjust this and the `radius` values.
- `feather`: width of the blend across the seam, in degrees.
- `lens_b.yaw/pitch/roll`: fine alignment of the rear lens relative to the front, in degrees.
- `--save-frame frame.png` saves a raw frame so you can measure the circles.

---

## Configuration (`config.json`)

CLI flags take priority over `config.json`, which takes priority over built-in defaults.

| Key | Meaning |
| :--- | :--- |
| `preview` | `true` shows the preview window; `false` runs headless. |
| `stream_quality_profile` | The [profile](#profiles) ID, e.g. `"1"` or `"51-1"`. |
| `crop_to_16_9` | `"auto"` crops single-lens only; `true`/`false` forces it. |
| `brightness`, `contrast` | Simple adjustments (`0` and `1.0` = unchanged). |
| `obs_stream` | `enabled`, `mode` (`syphon`/`udp`), `syphon_name`, `url`, `bitrate`, `encoder`. |
| `xr_stream` | `enabled`, `port`, `bitrate`, plus optional `effects` and `overlays`. |
| `stitch` | Stitching options (see above). |
| `debug_timing` | Print timing stats. |
| `post_processing` | Real-time picture adjustments, below. |

### `post_processing`
Applied on the computer before the picture goes to the preview, OBS and the headset.

| Key | Meaning | Range |
| :--- | :--- | :--- |
| `enabled` | Turn all of these filters on or off. | `true`/`false` |
| `saturation` | Colour saturation multiplier. | `0.0` (grayscale) to `3.0` |
| `unsharp_msize` | Size of the sharpening kernel (odd number). | `3` to `23` |
| `unsharp_amount` | Sharpen (positive) or blur (negative). | `-2.0` to `5.0` |
| `gamma` | Mid-tone brightness. | `0.1` to `10.0` (default `1.0`) |
| `hue` | Hue rotation in degrees. | `-180.0` to `180.0` |
| `denoise` | Noise reduction. | `true`/`false` |

---

## Troubleshooting

**Always stop cleanly.** Quit with `q`/Esc in the preview or Ctrl+C. If the program is killed without telling the camera to stop streaming, the camera can lock up. If you run it in the background, stop it with `kill -TERM <pid>`, never `kill -9`.

| Symptom | What to do |
| :--- | :--- |
| `[Errno 13] Access denied` | Another program has the camera. Quit Image Capture / Android File Transfer, and check for a leftover run with `pgrep -f gear360_webcam.py`. |
| Every command times out, or the camera stops responding | It's wedged. **Power-cycle the camera** (hold power until it turns off, then on). Then always stop with `q`/Ctrl+C. |
| Preview is black for about a second at start | Normal: the second lens takes a moment to adjust its exposure. |
| Headset page won't load | Same network? Allow Python through the macOS firewall prompt? Use the exact `https://` address from the terminal and accept the certificate warning. |
| OBS (UDP) is delayed or stuttering | Use Syphon instead, or lower `--bitrate`, set Network Buffering to minimum and untick hardware decoding. |
| `objc: Class AVFFrameReceiver is implemented in both ...` | Harmless warning from two bundled FFmpeg copies. |

---

## File structure

- `gear360_webcam.py`: entry point; connects to the camera and runs the lifecycle.
- `run_webcam.sh`: creates a venv, installs dependencies and starts the program.
- `config.json`: settings and the list of profiles.
- `utils/`
  - `mtp_switch.py`: switches the camera from MTP to USB streaming (VR360) mode.
  - `cctrl.py`: camera control commands.
  - `video_stream.py`: decodes the HEVC video, stitches/crops, filters, and feeds the preview, OBS and the headset.
  - `stitch.py`: dual-fisheye to equirectangular stitching.
  - `syphon_output.py` / `obs_output.py`: Syphon and MPEG-TS-over-UDP outputs for OBS.
  - `xr_output.py`: the headset server (HTTPS, WebRTC, overlay/effect messages).
  - `cleanup.py`: makes sure the camera is told to stop on exit.
  - `usb_backend.py`: locates libusb and suppresses macOS `ptpcamerad`.
- `web/`: the page that runs in the headset (`index.html`, `app.js`) and the control page (`control.html`).
- `tools/probe_cctrl.py`: queries every camera GET command and prints the raw responses.
- `cctrl_commands.md`, `gear360_profiles.md`: command and profile reference.
- `AGENTS.md`: architecture notes and hard-won gotchas for contributors and AI agents.

---

## Credits

- **[Federico Coccarelli's Gear360-Webcam](https://github.com/FedericoCoccarelli/Gear360-Webcam)**, the original project this is forked from, including the reverse-engineered USB/CCTRL protocol. Windows users: use that one.
- The libusb and PyUSB projects for USB communication.
- PyAV (HEVC decoding), OpenCV, aiortc and three.js.


## Packaged app (macOS, Apple Silicon)

Build: `./packaging/build_app.sh` (needs `brew install python-tk@3.14`), producing `dist/Gear360.app` and `dist/Gear360-arm64.zip`.

Run: unzip, move `Gear360.app` to Applications, then **right-click → Open** the first time (the app is not notarized; or run `xattr -cr Gear360.app`). Settings and presets are stored in `~/Library/Application Support/Gear360/`. Allow the local-network prompt if you use the VR headset output; install OBS for the virtual camera.
