"""
gui/app.py — Tkinter front-end for the Gear 360 webcam.

The GUI never touches the camera itself: it builds a settings dict (same shape
as the CLI override dict), hands it to gear360_webcam.py via --settings-file and
sends live changes over stdin (see gui/runner.py).
"""

import copy
import importlib.util
import socket
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from tkinter import messagebox, scrolledtext, simpledialog, ttk

from gui import runner as R
from gui import widgets as W
from gui.status import StatusTracker
from gui.widgets import PAL
from utils import presets as P
from utils.dock_icon import set_dock_icon

MODES = {"front": 1, "rear": 2, "both": 0}          # lens picker key -> lens_mode
LENS_NAMES = {"front": "Front lens", "rear": "Rear lens", "both": "Both lenses"}
LABEL_W = 112                                        # px reserved for field labels

# "About this section" notes (collapsed by default) and hover tooltips.
NOTES = {
    "camera": "Choose the lens and the stream profile the camera sends. Front or Rear at "
              "1920×1080 @ 30 is the best everyday webcam setting; 60 fps is smoother but uses "
              "more CPU. Both lenses gives a full 360° image with less detail in each direction. "
              "Camera changes apply the next time the stream starts.",
    "outputs": "Choose where the video goes; several outputs can run at once. Syphon is the "
               "fastest way into OBS on a Mac. Each extra output adds work for every frame, so "
               "turn off the ones you aren't using.",
    "post": "Adjusts the picture live while streaming, with no restart. Every filter adds a "
            "little processing time; denoise is the heaviest, so keep its scale at 0.5 or "
            "lower. Switch post-processing off for the lowest latency.",
    "log": "Messages from the camera process. If the camera stops answering or commands time "
           "out, stop the stream, then unplug or power-cycle the camera before starting again.",
}
TIPS = {
    "preset": "Built-in camera profiles and your saved presets.",
    "preset_menu": "Save changes to this preset, save them as a new preset, or delete it.",
    "front": "Front lens only: up to 1920×1080 @ 60 fps, cropped to 16:9 like a normal webcam.",
    "rear": "Rear lens only: up to 1920×1080 @ 60 fps, cropped to 16:9 like a normal webcam.",
    "both": "Both lenses stitched into one 360° image (2:1). Up to 1920×960 @ 30 "
            "or 2560×1280 @ 15.",
    "resolution": "The profile sent to the camera. Higher resolution or 60 fps uses more CPU. "
                  "Needs a restart while streaming.",
    "crop": "Auto crops single-lens video to 16:9 and keeps 360° frames whole. "
            "On or Off forces it either way.",
    "stitch": "Joins the two fisheye circles into one 360° image. Off sends the raw "
              "side-by-side circles.",
    "syphon": "Shares frames with OBS on this Mac (add a Syphon Client source). "
              "Lowest latency; the recommended OBS route.",
    "udp": "Streams encoded video to OBS as a Media Source. Adds noticeable delay; use it "
           "when Syphon isn't available.",
    "xr": "Serves a WebXR page on your network. Open the link in the Quest browser to look "
          "around in 360°.",
    "vcam": "Feeds the OBS Virtual Camera so Zoom, Meet and others can use it without the "
            "OBS app open. Needs OBS installed.",
    "syphon_name": "The name this source shows under in OBS's Syphon Client list.",
    "udp_url": "Where to send the stream. Use the same address in OBS's Media Source.",
    "bitrate": "Bits per second for the UDP stream. Higher looks better but needs more bandwidth.",
    "xr_port": "HTTPS port for the headset page. Allow the self-signed certificate once in "
               "the headset browser.",
    "pp_switch": "Turn all post-processing on or off. Off uses the least CPU and latency.",
    "denoise": "Edge-preserving smoothing for low light or noisy video. The heaviest filter.",
    "denoise_scale": "Runs denoise at reduced size: 0.5 is about 4× cheaper than 1.0, "
                     "with slightly softer results.",
    "start": "Start or stop the camera stream. Stopping always sends the camera a clean stop.",
    "preview": "Show the local preview window. Can be switched while streaming.",
    "restart": "Profile, output and crop changes only apply after the stream restarts.",
}
LIVE_KEYS = ("preview", "brightness", "contrast", "post_processing")

DEFAULTS = {
    "stream_quality_profile": "51-1",
    "preview": True,
    "crop_to_16_9": "auto",
    "brightness": 0,
    "contrast": 1.0,
    "stitch": {"enabled": True},
    "post_processing": {"enabled": True, "saturation": 1.0, "gamma": 1.0, "hue": 0.0,
                        "unsharp_msize": 3, "unsharp_amount": 0.5,
                        "denoise": False, "denoise_scale": 0.5},
    "obs_stream": {"enabled": True, "mode": "syphon" if sys.platform == "darwin" else "udp",
                   "syphon_name": "Gear360", "url": "udp://127.0.0.1:5000",
                   "bitrate": 8000000},
    "xr_stream": {"enabled": False, "port": 8443, "bitrate": 6000000},
    "vcam_stream": {"enabled": False},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "<LAN-IP>"


def _have(mod: str) -> bool:
    return importlib.util.find_spec(mod) is not None


class App(ttk.Frame):
    def __init__(self, root: tk.Tk):
        super().__init__(root, padding=0)
        self._dock_on = False
        self.root = root
        self.pack(fill="both", expand=True)
        root.title("Gear 360 Webcam")
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.runner = R.StreamRunner()
        self.status = StatusTracker()
        self.profiles = P.builtin_profiles()
        self.loaded: dict = {}          # snapshot of the selected preset/profile
        self.applied: dict | None = None  # settings the running stream was started with
        self.labels: dict = {}          # combobox label -> ("builtin"|"preset", key)
        self._live_job = None
        self._loading = False

        self._build_vars()
        self._build_ui()
        self.refresh_presets(select=None)
        self.after(100, self.poll)

    # ------------------------------------------------------------------ vars
    def _build_vars(self):
        v = tk
        self.v_preset = v.StringVar()
        self.v_mode = v.StringVar()
        self.v_quality = v.StringVar()
        self.v_crop = v.StringVar(value="auto")
        self.v_stitch = v.BooleanVar(value=True)
        self.v_pp_on = v.BooleanVar(value=True)
        self.v_sat = v.DoubleVar(); self.v_gamma = v.DoubleVar(); self.v_hue = v.DoubleVar()
        self.v_sharp = v.DoubleVar(); self.v_denoise = v.BooleanVar()
        self.v_dscale = v.DoubleVar()
        self.v_bright = v.DoubleVar(); self.v_contrast = v.DoubleVar()
        self.v_obs = v.StringVar(value="off")          # off | syphon | udp (one obs_stream)
        self.v_syph = v.BooleanVar(); self.v_udp = v.BooleanVar()   # chip views of v_obs
        self.v_syphon_name = v.StringVar(); self.v_udp_url = v.StringVar()
        self.v_bitrate = v.StringVar()
        self.v_xr = v.BooleanVar(); self.v_xr_port = v.StringVar()
        self.v_vcam = v.BooleanVar()
        self.v_preview = v.BooleanVar(value=True)
        self.v_status = v.StringVar(value="Not connected")
        self.v_hint = v.StringVar()
        self.v_cam_sum = v.StringVar(); self.v_out_sum = v.StringVar()
        self.v_pp_sum = v.StringVar(); self.v_log_sum = v.StringVar()
        self.v_resolved = v.StringVar()
        self.v_xr_url = v.StringVar()
        for var in (self.v_crop, self.v_stitch, self.v_pp_on, self.v_sat, self.v_gamma,
                    self.v_hue, self.v_sharp, self.v_denoise, self.v_dscale, self.v_bright,
                    self.v_contrast, self.v_obs, self.v_syphon_name, self.v_udp_url,
                    self.v_bitrate, self.v_xr, self.v_xr_port, self.v_vcam, self.v_preview,
                    self.v_quality):
            var.trace_add("write", lambda *_: self.on_change())
        self._syncing = False
        self.v_syph.trace_add("write", lambda *_: self._chip_obs("syphon", self.v_syph))
        self.v_udp.trace_add("write", lambda *_: self._chip_obs("udp", self.v_udp))
        self.v_obs.trace_add("write", lambda *_: self._obs_to_chips())

    def _chip_obs(self, mode, var):
        """Syphon and UDP share obs_stream, so turning one on turns the other off."""
        if self._syncing:
            return
        if var.get():
            self.v_obs.set(mode)
        elif self.v_obs.get() == mode:
            self.v_obs.set("off")

    def _obs_to_chips(self):
        self._syncing = True
        try:
            self.v_syph.set(self.v_obs.get() == "syphon")
            self.v_udp.set(self.v_obs.get() == "udp")
        finally:
            self._syncing = False

    # -------------------------------------------------------------------- UI
    def _build_ui(self):
        pal = PAL
        self.root.configure(bg=pal["bg"])
        st = ttk.Style(self.root)
        for name in ("Card.TCheckbutton", "Card.TFrame", "Card.TLabel"):
            st.configure(name, background=pal["card"], foreground=pal["text"])
        small = tkfont.nametofont("TkDefaultFont").copy()
        small.configure(size=max(9, int(small.cget("size")) - 1))
        self._small = small

        # Footer first so it keeps its place when the window is short.
        foot = tk.Frame(self, bg=pal["bar"], highlightthickness=0)
        foot.pack(side="bottom", fill="x")
        tk.Frame(foot, bg=pal["card_border"], height=1).pack(side="top", fill="x")
        row = tk.Frame(foot, bg=pal["bar"])
        row.pack(fill="x", padx=14, pady=10)
        self.btn_start = W.Pill(row, "Start", command=self.toggle_stream, kind="primary",
                                height=34, min_width=84, radius=8, bold=True)
        self.btn_start.pack(side="left")
        W.Tooltip(self.btn_start, TIPS["start"])
        self.btn_prev = W.Pill(row, "Preview", variable=self.v_preview, icon=W.eye_icon,
                               height=34, radius=8)
        self.btn_prev.pack(side="left", padx=(10, 0))
        W.Tooltip(self.btn_prev, TIPS["preview"])
        self.btn_restart = W.Pill(row, "Restart to apply", command=self.restart, height=34, radius=8)
        W.Tooltip(self.btn_restart, TIPS["restart"])
        self.status_lbl = tk.Label(row, textvariable=self.v_status, bg=pal["bar"], fg=pal["idle"],
                                   font=self._bold())
        self.status_lbl.pack(side="right")
        self.status_dot = tk.Canvas(row, width=10, height=10, bg=pal["bar"], highlightthickness=0)
        self.status_dot.pack(side="right", padx=(0, 6))
        # Fix-it hint, shown under the buttons only when something has gone wrong.
        self.hint_lbl = tk.Label(foot, textvariable=self.v_hint, bg=pal["bar"], fg=pal["text"],
                                 font=small, justify="left", anchor="w")
        foot.bind("<Configure>", lambda e: self.hint_lbl.config(wraplength=max(200, e.width - 28)))

        area = W.ScrollArea(self, bg=pal["bg"])
        area.pack(side="top", fill="both", expand=True)
        body = area.inner
        gap = {"fill": "x", "padx": 14, "pady": (0, 10)}

        # Toolbar: preset + actions menu + lens picker
        bar = tk.Frame(body, bg=pal["bg"])
        bar.pack(fill="x", padx=14, pady=(14, 4))
        self.cb_preset = ttk.Combobox(bar, textvariable=self.v_preset, state="readonly", width=10)
        self.cb_preset.pack(side="left", fill="x", expand=True)
        W.Tooltip(self.cb_preset, TIPS["preset"])
        self.cb_preset.bind("<<ComboboxSelected>>", lambda _e: self.on_select_preset())
        self.preset_menu = tk.Menu(self, tearoff=0)
        self.preset_menu.add_command(label="Save", command=self.save_existing)
        self.preset_menu.add_command(label="Save as copy…", command=self.save_copy)
        self.preset_menu.add_separator()
        self.preset_menu.add_command(label="Delete preset", command=self.delete_preset)
        mb = W.Pill(bar, "•••", height=28, radius=7, bg=pal["bg"])
        mb.command = lambda: self.preset_menu.tk_popup(mb.winfo_rootx(),
                                                       mb.winfo_rooty() + mb.winfo_height())
        mb.pack(side="left", padx=(6, 0))
        W.Tooltip(mb, TIPS["preset_menu"])
        self.lbl_mod = tk.Label(body, text="", bg=pal["bg"], fg=pal["modified"], font=small,
                                anchor="w")
        self._spacer = tk.Frame(body, bg=pal["bg"], height=6)
        self._spacer.pack(fill="x")

        # Camera
        cam = W.Section(body, "Camera", self.v_cam_sum, opened=True, note=NOTES["camera"])
        self.sections = {"camera": cam}
        cam.pack(**gap)
        b = cam.body
        W.LensPicker(b, self.v_mode, command=self.on_mode,
                     tips={k: TIPS[k] for k in ("front", "rear", "both")}).pack(fill="x", pady=(2, 8))
        self.cb_quality = ttk.Combobox(b, textvariable=self.v_quality, state="readonly", width=10)
        self._field(b, "Resolution", self.cb_quality, tip=TIPS["resolution"])
        self._field(b, "Crop to 16:9", ttk.Combobox(b, textvariable=self.v_crop, state="readonly",
                                                    values=["auto", "on", "off"], width=8),
                    fill=False, tip=TIPS["crop"])
        self.chk_stitch = ttk.Checkbutton(b, text="Stitch dual fisheye → equirect",
                                          variable=self.v_stitch, style="Card.TCheckbutton")
        W.Tooltip(self.chk_stitch, TIPS["stitch"])
        self.chk_stitch.pack(anchor="w", pady=(4, 0))

        # Outputs: one chip per output; settings show only for the ones that are on.
        out = W.Section(body, "Outputs", self.v_out_sum, note=NOTES["outputs"])
        self.sections["outputs"] = out
        out.pack(**gap)
        b = out.body
        chips = tk.Frame(b, bg=pal["card"])
        chips.pack(fill="x", pady=(2, 6))
        self.syphon_ok = sys.platform == "darwin" and _have("syphon")
        if self.syphon_ok:
            c = W.Pill(chips, "Syphon", variable=self.v_syph, bg=pal["card"])
            c.pack(side="left", padx=(0, 6)); W.Tooltip(c, TIPS["syphon"])
        c = W.Pill(chips, "UDP", variable=self.v_udp, bg=pal["card"])
        c.pack(side="left", padx=(0, 6)); W.Tooltip(c, TIPS["udp"])
        c = W.Pill(chips, "Quest / WebXR", variable=self.v_xr, bg=pal["card"])
        c.pack(side="left", padx=(0, 6)); W.Tooltip(c, TIPS["xr"])
        self.chip_vcam = W.Pill(chips, "Virtual camera", variable=self.v_vcam, bg=pal["card"])
        self.chip_vcam.pack(side="left"); W.Tooltip(self.chip_vcam, TIPS["vcam"])
        self.vcam_ok = _have("pyvirtualcam")
        if not self.vcam_ok:
            self.chip_vcam.set_enabled(False)

        self.d_syph = tk.Frame(b, bg=pal["card"])
        self._field(self.d_syph, "Syphon name", self._entry(self.d_syph, textvariable=self.v_syphon_name),
                    tip=TIPS["syphon_name"])
        self.d_udp = tk.Frame(b, bg=pal["card"])
        self._field(self.d_udp, "UDP url", self._entry(self.d_udp, textvariable=self.v_udp_url),
                    tip=TIPS["udp_url"])
        self._field(self.d_udp, "UDP bitrate", self._entry(self.d_udp, textvariable=self.v_bitrate, width=12),
                    fill=False, tip=TIPS["bitrate"])
        self.d_xr = tk.Frame(b, bg=pal["card"])
        self._field(self.d_xr, "XR port", self._entry(self.d_xr, textvariable=self.v_xr_port, width=8),
                    fill=False, tip=TIPS["xr_port"])
        link = tk.Label(self.d_xr, textvariable=self.v_xr_url, bg=pal["card"], fg=pal["link"],
                        cursor="hand2", font=small, anchor="w")
        link.pack(fill="x", padx=(LABEL_W, 0), pady=(0, 2))
        link.bind("<Button-1>", lambda _e: self.v_xr_url.get().startswith("https")
                  and webbrowser.open(self.v_xr_url.get()))
        self.d_vcam = tk.Label(b, bg=pal["card"], fg=pal["muted"], font=small, anchor="w",
                               justify="left", wraplength=380,
                               text="Virtual camera: no OBS app needed. Stop OBS's own virtual camera first.")
        self.d_none = tk.Label(b, bg=pal["card"], fg=pal["muted"], font=small, anchor="w")
        self._details = [(self.d_syph, lambda s: s["obs_stream"]["enabled"] and s["obs_stream"]["mode"] == "syphon"),
                         (self.d_udp, lambda s: s["obs_stream"]["enabled"] and s["obs_stream"]["mode"] == "udp"),
                         (self.d_xr, lambda s: s["xr_stream"]["enabled"]),
                         (self.d_vcam, lambda s: s["vcam_stream"]["enabled"])]

        # Post-processing (live), with its on/off switch in the header
        pp = W.Section(body, "Post-processing", self.v_pp_sum, note=NOTES["post"])
        self.sections["post"] = pp
        pp.pack(**gap)
        sw = W.Switch(pp.right, self.v_pp_on, bg=pal["card"])
        sw.pack(); W.Tooltip(sw, TIPS["pp_switch"])
        b = pp.body
        self._slider(b, "Saturation", self.v_sat, 0.0, 2.5)
        self._slider(b, "Gamma", self.v_gamma, 0.5, 2.5)
        self._slider(b, "Hue shift", self.v_hue, -90, 90)
        self._slider(b, "Sharpen", self.v_sharp, 0.0, 2.0)
        self._slider(b, "Brightness", self.v_bright, -100, 100)
        self._slider(b, "Contrast", self.v_contrast, 0.5, 2.0)
        self._field(b, "Denoise", W.Switch(b, self.v_denoise, bg=pal["card"]), fill=False,
                    tip=TIPS["denoise"])
        self._slider(b, "Denoise scale", self.v_dscale, 0.25, 1.0, tip=TIPS["denoise_scale"])

        # Log
        lg = W.Section(body, "Log", self.v_log_sum, note=NOTES["log"])
        self.sections["log"] = lg
        lg.pack(**gap)
        self.log = scrolledtext.ScrolledText(lg.body, height=10, state="disabled", font=("Menlo", 10),
                                             bg=pal["log_bg"], fg=pal["text"], relief="flat",
                                             highlightthickness=1,
                                             highlightbackground=pal["card_border"])
        self.log.pack(fill="both", expand=True)
        self.log_section = lg

    def _entry(self, parent, **kw):
        return tk.Entry(parent, relief="flat", bd=4, bg=PAL["control"], fg=PAL["text"],
                        insertbackground=PAL["text"], highlightthickness=1,
                        highlightbackground=PAL["control_border"], highlightcolor=PAL["accent"], **kw)

    def _bold(self):
        f = tkfont.nametofont("TkDefaultFont").copy()
        f.configure(weight="bold")
        return f

    def _field(self, parent, label, widget, fill=True, tip=None):
        row = tk.Frame(parent, bg=PAL["card"])
        row.pack(fill="x", pady=3)
        tk.Label(row, text=label, bg=PAL["card"], fg=PAL["muted"], anchor="w",
                 width=0).place(x=0, rely=0.5, anchor="w")
        row.configure(height=30)
        widget.pack(in_=row, side="left", padx=(LABEL_W, 0), fill="x" if fill else None,
                    expand=fill)
        tk.Misc.lift(widget, row)
        if tip:
            W.Tooltip(widget, tip)
        return row

    def _slider(self, parent, label, var, lo, hi, tip=None):
        row = tk.Frame(parent, bg=PAL["card"])
        row.pack(fill="x", pady=1)
        tk.Label(row, text=label, bg=PAL["card"], fg=PAL["muted"], anchor="w").place(
            x=0, rely=0.5, anchor="w")
        tk.Label(row, textvariable=var, bg=PAL["card"], fg=PAL["muted"], width=5,
                 anchor="e").pack(side="right")
        sc = ttk.Scale(row, from_=lo, to=hi, variable=var)
        sc.pack(side="left", fill="x", expand=True, padx=(LABEL_W, 8), pady=4)
        if tip:
            W.Tooltip(sc, tip)
        # tidy float display
        var.trace_add("write", lambda *_a, v=var: self._round(v))

    def _round(self, var):
        try:
            r = round(var.get(), 2)
            if r != var.get():
                var.set(r)
        except tk.TclError:
            pass

    # ------------------------------------------------------- profile helpers
    def _profile_of(self, key: str):
        key = str(key)
        if key in self.profiles:
            return key, self.profiles[key]
        if key + "-1" in self.profiles:
            return key + "-1", self.profiles[key + "-1"]
        return key, {}

    def _quality_label(self, key, p):
        return f"{p.get('cam_width')}x{p.get('cam_height')} @ {p.get('fps')} fps  (profile {key})"

    def _qualities_for(self, lens_mode: int) -> dict:
        return {self._quality_label(k, p): k for k, p in self.profiles.items()
                if p.get("lens_mode") == lens_mode}

    def on_mode(self):
        lens = MODES[self.v_mode.get()]
        self.qmap = self._qualities_for(lens)
        self.cb_quality["values"] = list(self.qmap)
        if self.v_quality.get() not in self.qmap and self.qmap:
            preferred = {0: "1", 1: "51-1", 2: "51-2"}[lens]   # sensible default per lens
            self.v_quality.set(next((l for l, k in self.qmap.items() if k == preferred),
                                    next(iter(self.qmap))))
        self.on_change()

    # ------------------------------------------------------------- presets
    def refresh_presets(self, select):
        self.labels = {}
        for k, p in self.profiles.items():
            kind = ("Dual" if p["lens_mode"] == 0 else "Front" if p["lens_mode"] == 1 else "Rear")
            self.labels[f"[Built-in] {kind} {p['cam_width']}x{p['cam_height']} @{p['fps']} ({k})"] = ("builtin", k)
        for name in sorted(P.load_presets()):
            self.labels[f"[Preset] {name}"] = ("preset", name)
        self.cb_preset["values"] = list(self.labels)
        if select is None:
            select = next((l for l, (k, n) in self.labels.items() if n == "51-1"),
                          next(iter(self.labels)))
        self.v_preset.set(select)
        self.on_select_preset()

    def _selected(self):
        return self.labels.get(self.v_preset.get(), ("builtin", "51-1"))

    def on_select_preset(self):
        kind, key = self._selected()
        if kind == "builtin":
            settings = _merge(DEFAULTS, {"stream_quality_profile": key})
        else:
            settings = _merge(DEFAULTS, P.load_presets().get(key, {}))
        self.form_from_settings(settings)
        self.loaded = self.settings_from_form()
        st = "disabled" if kind == "builtin" else "normal"
        self.preset_menu.entryconfigure("Save", state=st)
        self.preset_menu.entryconfigure("Delete preset", state=st)
        self.on_change()

    def save_existing(self):
        kind, name = self._selected()
        if kind != "preset":
            return
        P.save_preset(name, self.settings_from_form())
        self.loaded = self.settings_from_form()
        self.on_change()

    def save_copy(self):
        kind, name = self._selected()
        suggestion = (name + " copy") if kind == "preset" else ""
        new = simpledialog.askstring("Save as copy", "Name for the new preset:",
                                     initialvalue=suggestion, parent=self.root)
        if new is None:
            return
        try:
            new = P.validate_name(new)
        except ValueError as e:
            messagebox.showerror("Invalid name", str(e)); return
        if new in P.load_presets() and not messagebox.askyesno(
                "Overwrite?", f"Preset '{new}' exists. Overwrite it?"):
            return
        P.save_preset(new, self.settings_from_form())
        self.refresh_presets(select=f"[Preset] {new}")

    def delete_preset(self):
        kind, name = self._selected()
        if kind == "preset" and messagebox.askyesno("Delete", f"Delete preset '{name}'?"):
            P.delete_preset(name)
            self.refresh_presets(select=None)

    # ------------------------------------------------------ form <-> settings
    def form_from_settings(self, s: dict):
        self._loading = True
        try:
            key, p = self._profile_of(s["stream_quality_profile"])
            lens = p.get("lens_mode", 1)
            self.v_mode.set(next(l for l, m in MODES.items() if m == lens))
            self.qmap = self._qualities_for(lens)
            self.cb_quality["values"] = list(self.qmap)
            self.v_quality.set(self._quality_label(key, p))
            crop = s["crop_to_16_9"]
            self.v_crop.set("auto" if crop in (None, "auto") else "on" if crop else "off")
            self.v_stitch.set(bool(s["stitch"].get("enabled", True)))
            pp = s["post_processing"]
            self.v_pp_on.set(bool(pp.get("enabled", True)))
            self.v_sat.set(pp.get("saturation", 1.0)); self.v_gamma.set(pp.get("gamma", 1.0))
            self.v_hue.set(pp.get("hue", 0.0)); self.v_sharp.set(pp.get("unsharp_amount", 0.5))
            self.v_denoise.set(bool(pp.get("denoise", False)))
            self.v_dscale.set(pp.get("denoise_scale", 0.5))
            self.v_bright.set(s["brightness"]); self.v_contrast.set(s["contrast"])
            o = s["obs_stream"]
            mode = "udp" if o.get("mode") == "udp" or not self.syphon_ok else "syphon"
            self.v_obs.set(mode if o.get("enabled") else "off")
            self.v_syphon_name.set(o.get("syphon_name", "Gear360"))
            self.v_udp_url.set(o.get("url", "")); self.v_bitrate.set(str(o.get("bitrate", 8000000)))
            self.v_xr.set(bool(s["xr_stream"].get("enabled")))
            self.v_xr_port.set(str(s["xr_stream"].get("port", 8443)))
            self.v_vcam.set(bool(s["vcam_stream"].get("enabled")) and _have("pyvirtualcam"))
            self.v_preview.set(bool(s["preview"]))
        finally:
            self._loading = False

    def settings_from_form(self) -> dict:
        key = getattr(self, "qmap", {}).get(self.v_quality.get(), DEFAULTS["stream_quality_profile"])
        crop = {"auto": "auto", "on": True, "off": False}[self.v_crop.get()]

        def num(var, cast, default):
            try:
                return cast(var.get())
            except (ValueError, tk.TclError):
                return default

        obs = self.v_obs.get()
        return {
            "stream_quality_profile": key,
            "preview": bool(self.v_preview.get()),
            "crop_to_16_9": crop,
            "brightness": num(self.v_bright, float, 0),
            "contrast": num(self.v_contrast, float, 1.0),
            "stitch": {"enabled": bool(self.v_stitch.get())},
            "post_processing": {
                "enabled": bool(self.v_pp_on.get()),
                "saturation": num(self.v_sat, float, 1.0), "gamma": num(self.v_gamma, float, 1.0),
                "hue": num(self.v_hue, float, 0.0), "unsharp_msize": 3,
                "unsharp_amount": num(self.v_sharp, float, 0.5),
                "denoise": bool(self.v_denoise.get()),
                "denoise_scale": num(self.v_dscale, float, 0.5)},
            "obs_stream": {
                "enabled": obs != "off", "mode": "udp" if obs == "udp" else "syphon",
                "syphon_name": self.v_syphon_name.get() or "Gear360",
                "url": self.v_udp_url.get(), "bitrate": num(self.v_bitrate, int, 8000000)},
            "xr_stream": {"enabled": bool(self.v_xr.get()),
                          "port": num(self.v_xr_port, int, 8443), "bitrate": 6000000},
            "vcam_stream": {"enabled": bool(self.v_vcam.get())},
        }

    # --------------------------------------------------------- change tracking
    def on_change(self):
        if self._loading:
            return
        s = self.settings_from_form()
        key, p = self._profile_of(s["stream_quality_profile"])
        self.v_resolved.set(f"{p.get('cam_width')}x{p.get('cam_height')} @ {p.get('fps')} fps"
                            if p else "")
        dual = p.get("lens_mode") == 0
        self._refresh_view(s, p)
        self.v_xr_url.set(f"https://{_lan_ip()}:{s['xr_stream']['port']}" if s["xr_stream"]["enabled"] else "")
        modified = s != self.loaded
        self.lbl_mod.config(text="● Modified: use ••• › Save or Save as copy to keep changes"
                            if modified else "")
        if modified and not self.lbl_mod.winfo_manager():
            self.lbl_mod.pack(fill="x", padx=16, pady=(0, 2), before=self._spacer)
        elif not modified and self.lbl_mod.winfo_manager():
            self.lbl_mod.pack_forget()
        if self.runner.running and self.applied is not None:
            if self._live_job:
                self.after_cancel(self._live_job)
            self._live_job = self.after(150, self.push_live)
            self._update_restart_note()

    def _refresh_view(self, s: dict, p: dict):
        """Section summaries, the dual-only stitch box and per-output detail rows."""
        lens_key = self.v_mode.get()
        res = f"{p.get('cam_width')}×{p.get('cam_height')} @ {p.get('fps')}" if p else ""
        self.v_cam_sum.set(" · ".join(x for x in (LENS_NAMES.get(lens_key, ""), res) if x))
        if lens_key == "both":
            if not self.chk_stitch.winfo_manager():
                self.chk_stitch.pack(anchor="w", pady=(4, 0))
        else:
            self.chk_stitch.pack_forget()
        o = s["obs_stream"]
        outs = [o["enabled"] and ("UDP" if o["mode"] == "udp" else "Syphon"),
                s["xr_stream"]["enabled"] and "Quest", s["vcam_stream"]["enabled"] and "Virtual cam"]
        outs = [x for x in outs if x]
        self.v_out_sum.set(", ".join(outs) if outs else "None")
        self.v_pp_sum.set("On" if s["post_processing"]["enabled"] else "Off")
        for frame, _ in self._details:
            frame.pack_forget()
        self.d_none.pack_forget()
        for frame, shown in self._details:
            if shown(s):
                frame.pack(fill="x", pady=(2, 0))
        if not outs or not self.vcam_ok:
            self.d_none.config(text="No outputs on: only the preview window will show video."
                               if not outs else
                               "Virtual camera unavailable: pyvirtualcam is not installed.")
            self.d_none.pack(fill="x", pady=(4, 0))

    def _restart_diff(self) -> bool:
        s = self.settings_from_form()
        return any(s[k] != self.applied[k] for k in s if k not in LIVE_KEYS)

    def _update_restart_note(self):
        need = self.applied is not None and self._restart_diff()
        if need and not self.btn_restart.winfo_manager():
            self.btn_restart.pack(side="left", padx=(10, 0), after=self.btn_prev)
        elif not need and self.btn_restart.winfo_manager():
            self.btn_restart.pack_forget()

    def push_live(self):
        self._live_job = None
        if not self.runner.running or self.applied is None:
            return
        s = self.settings_from_form()
        msg = {k: s[k] for k in LIVE_KEYS if s[k] != self.applied[k]}
        if msg:
            self.runner.send(msg)
            self.applied.update(msg)

    # ------------------------------------------------------------- run control
    def toggle_stream(self):
        if self.runner.running:
            threading.Thread(target=self.runner.stop, daemon=True).start()
        else:
            self.start_stream()

    def start_stream(self):
        if R.other_stream_running():
            messagebox.showerror("Camera busy", "Another gear360_webcam.py is already running. "
                                 "Stop it first (only one process can hold the camera).")
            return
        s = self.settings_from_form()
        self.applied = copy.deepcopy(s)
        self.status.reset()
        self.runner.start(s)
        self._update_restart_note()

    def restart(self):
        def work():
            self.runner.stop()
            if not self.runner.wedged:
                self.after(0, self.start_stream)
        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        try:
            while True:
                line = self.runner.lines.get_nowait()
                self.log.config(state="normal")
                self.log.insert("end", line + "\n")
                self.log.see("end")
                self.log.config(state="disabled")
                self.v_log_sum.set(line if len(line) <= 48 else line[:47] + "…")
                self.status.feed(line)
        except Exception:
            pass
        st = self.runner.state
        problem = self.status.problem is not None
        if st == R.STOPPING:
            text = "Stopping…"
        elif problem or self.runner.running:
            text = self.status.text()
        else:
            text = "Not connected"
        self.v_status.set(text)
        hint = self.status.hint or ""
        if hint != self.v_hint.get():
            self.v_hint.set(hint)
            if hint:
                self.hint_lbl.pack(side="top", fill="x", padx=14, pady=(0, 10))
            else:
                self.hint_lbl.pack_forget()
        self.btn_start.configure_pill(text="Stop" if self.runner.running else "Start",
                                      kind="danger" if self.runner.running else "primary")
        self.btn_start.set_enabled(st != R.STOPPING)
        if problem:
            color = PAL["danger"]
        elif st == R.STREAMING:
            color = PAL["ok"]
        elif self.runner.running:
            color = PAL["accent"]
        else:
            color = PAL["idle"]
        if color != getattr(self, "_status_color", None):
            self._status_color = color
            self.status_lbl.config(fg=color)
            self.status_dot.delete("all")
            self.status_dot.create_oval(1, 1, 9, 9, fill=color, outline=color)
        streaming = st == R.STREAMING
        if streaming != self._dock_on:
            self._dock_on = streaming
            set_dock_icon("on" if streaming else "off")
        if not self.runner.running:
            self.applied = None
            self._update_restart_note()
        self.after(100, self.poll)

    def on_close(self):
        if not self.runner.running:
            self.root.destroy(); return
        if not messagebox.askokcancel("Quit", "The stream is running. Stop it and quit?"):
            return
        self.v_status.set("Stopping…")

        def work():
            self.runner.stop()
            self.after(0, self.root.destroy)
        threading.Thread(target=work, daemon=True).start()


def main():
    root = tk.Tk()
    W.init_palette(root)
    root.geometry("500x820")
    root.minsize(460, 420)
    set_dock_icon("off")
    App(root)
    root.mainloop()
