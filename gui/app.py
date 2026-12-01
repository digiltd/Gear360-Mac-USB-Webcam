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
import webbrowser
from tkinter import messagebox, scrolledtext, simpledialog, ttk

from gui import runner as R
from utils import presets as P
from utils.dock_icon import set_dock_icon

MODES = {"Dual (360°)": 0, "Front lens": 1, "Rear lens": 2}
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
        super().__init__(root, padding=10)
        self._dock_on = False
        self.root = root
        self.pack(fill="both", expand=True)
        root.title("Gear 360 Webcam")
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.runner = R.StreamRunner()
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
        self.v_obs = v.StringVar(value="Off")
        self.v_syphon_name = v.StringVar(); self.v_udp_url = v.StringVar()
        self.v_bitrate = v.StringVar()
        self.v_xr = v.BooleanVar(); self.v_xr_port = v.StringVar()
        self.v_vcam = v.BooleanVar()
        self.v_preview = v.BooleanVar(value=True)
        self.v_status = v.StringVar(value=R.IDLE)
        self.v_note = v.StringVar()
        self.v_resolved = v.StringVar()
        self.v_xr_url = v.StringVar()
        for var in (self.v_crop, self.v_stitch, self.v_pp_on, self.v_sat, self.v_gamma,
                    self.v_hue, self.v_sharp, self.v_denoise, self.v_dscale, self.v_bright,
                    self.v_contrast, self.v_obs, self.v_syphon_name, self.v_udp_url,
                    self.v_bitrate, self.v_xr, self.v_xr_port, self.v_vcam, self.v_preview,
                    self.v_quality):
            var.trace_add("write", lambda *_: self.on_change())

    # -------------------------------------------------------------------- UI
    def _build_ui(self):
        pad = {"padx": 4, "pady": 3}

        # Preset bar
        bar = ttk.LabelFrame(self, text="Profile / preset", padding=6)
        bar.pack(fill="x")
        self.cb_preset = ttk.Combobox(bar, textvariable=self.v_preset, state="readonly", width=44)
        self.cb_preset.grid(row=0, column=0, **pad)
        self.cb_preset.bind("<<ComboboxSelected>>", lambda _e: self.on_select_preset())
        self.btn_save = ttk.Button(bar, text="Save", command=self.save_existing)
        self.btn_save.grid(row=0, column=1, **pad)
        ttk.Button(bar, text="Save as copy…", command=self.save_copy).grid(row=0, column=2, **pad)
        self.btn_del = ttk.Button(bar, text="Delete", command=self.delete_preset)
        self.btn_del.grid(row=0, column=3, **pad)
        self.lbl_mod = ttk.Label(bar, text="", foreground="#b36b00")
        self.lbl_mod.grid(row=1, column=0, columnspan=4, sticky="w", padx=4)

        cols = ttk.Frame(self)
        cols.pack(fill="x", pady=6)
        left = ttk.Frame(cols); left.pack(side="left", fill="both", expand=True, anchor="n")
        right = ttk.Frame(cols); right.pack(side="left", fill="both", expand=True, anchor="n")

        # Camera
        cam = ttk.LabelFrame(left, text="Camera", padding=6)
        cam.pack(fill="x", pady=(0, 6))
        ttk.Label(cam, text="Lens").grid(row=0, column=0, sticky="w", **pad)
        self.cb_mode = ttk.Combobox(cam, textvariable=self.v_mode, state="readonly",
                                    values=list(MODES), width=16)
        self.cb_mode.grid(row=0, column=1, **pad)
        self.cb_mode.bind("<<ComboboxSelected>>", lambda _e: self.on_mode())
        ttk.Label(cam, text="Resolution").grid(row=1, column=0, sticky="w", **pad)
        self.cb_quality = ttk.Combobox(cam, textvariable=self.v_quality, state="readonly", width=30)
        self.cb_quality.grid(row=1, column=1, **pad)
        ttk.Label(cam, textvariable=self.v_resolved, foreground="gray").grid(
            row=2, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(cam, text="Crop to 16:9").grid(row=3, column=0, sticky="w", **pad)
        ttk.Combobox(cam, textvariable=self.v_crop, state="readonly", width=8,
                     values=["auto", "on", "off"]).grid(row=3, column=1, sticky="w", **pad)
        self.chk_stitch = ttk.Checkbutton(cam, text="Stitch dual fisheye → equirect",
                                          variable=self.v_stitch)
        self.chk_stitch.grid(row=4, column=0, columnspan=2, sticky="w", **pad)

        # Outputs
        out = ttk.LabelFrame(left, text="Outputs", padding=6)
        out.pack(fill="x")
        ttk.Label(out, text="OBS").grid(row=0, column=0, sticky="w", **pad)
        modes = ["Off", "UDP"]
        if sys.platform == "darwin" and _have("syphon"):
            modes.insert(1, "Syphon (macOS)")
        ttk.Combobox(out, textvariable=self.v_obs, state="readonly", values=modes,
                     width=16).grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(out, text="Syphon name").grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(out, textvariable=self.v_syphon_name, width=22).grid(row=1, column=1, **pad)
        ttk.Label(out, text="UDP url").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(out, textvariable=self.v_udp_url, width=22).grid(row=2, column=1, **pad)
        ttk.Label(out, text="UDP bitrate").grid(row=3, column=0, sticky="w", **pad)
        ttk.Entry(out, textvariable=self.v_bitrate, width=12).grid(row=3, column=1, sticky="w", **pad)
        xr = ttk.Checkbutton(out, text="Quest / VR headset (WebXR)", variable=self.v_xr)
        xr.grid(row=4, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(out, text="XR port").grid(row=5, column=0, sticky="w", **pad)
        ttk.Entry(out, textvariable=self.v_xr_port, width=8).grid(row=5, column=1, sticky="w", **pad)
        link = ttk.Label(out, textvariable=self.v_xr_url, foreground="#1a5fb4", cursor="hand2")
        link.grid(row=6, column=0, columnspan=2, sticky="w", **pad)
        link.bind("<Button-1>", lambda _e: self.v_xr_url.get().startswith("https")
                  and webbrowser.open(self.v_xr_url.get()))
        vc = ttk.Checkbutton(out, text="OBS Virtual Camera (no OBS app needed)", variable=self.v_vcam)
        vc.grid(row=7, column=0, columnspan=2, sticky="w", **pad)
        if not _have("pyvirtualcam"):
            vc.state(["disabled"]); vc.config(text=vc.cget("text") + " – pyvirtualcam not installed")

        # Post-processing
        pp = ttk.LabelFrame(right, text="Post-processing (live)", padding=6)
        pp.pack(fill="x")
        ttk.Checkbutton(pp, text="Enabled", variable=self.v_pp_on).grid(
            row=0, column=0, columnspan=3, sticky="w", **pad)
        self._slider(pp, 1, "Saturation", self.v_sat, 0.0, 2.5)
        self._slider(pp, 2, "Gamma", self.v_gamma, 0.5, 2.5)
        self._slider(pp, 3, "Hue shift", self.v_hue, -90, 90)
        self._slider(pp, 4, "Sharpen", self.v_sharp, 0.0, 2.0)
        ttk.Checkbutton(pp, text="Denoise", variable=self.v_denoise).grid(
            row=5, column=0, sticky="w", **pad)
        self._slider(pp, 6, "Denoise scale", self.v_dscale, 0.25, 1.0)
        self._slider(pp, 7, "Brightness", self.v_bright, -100, 100)
        self._slider(pp, 8, "Contrast", self.v_contrast, 0.5, 2.0)

        # Controls
        ctl = ttk.Frame(self)
        ctl.pack(fill="x", pady=4)
        self.btn_start = ttk.Button(ctl, text="Start", command=self.toggle_stream, width=10)
        self.btn_start.pack(side="left", padx=4)
        self.btn_restart = ttk.Button(ctl, text="Restart to apply", command=self.restart)
        ttk.Checkbutton(ctl, text="Preview window", variable=self.v_preview).pack(side="left", padx=10)
        ttk.Label(ctl, textvariable=self.v_status, font=("", 12, "bold")).pack(side="right", padx=8)
        ttk.Label(ctl, textvariable=self.v_note, foreground="#b36b00").pack(side="right")

        self.log = scrolledtext.ScrolledText(self, height=9, state="disabled", font=("Menlo", 10))
        self.log.pack(fill="both", expand=True)

    def _slider(self, parent, row, label, var, lo, hi):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=4)
        ttk.Scale(parent, from_=lo, to=hi, variable=var, length=170).grid(row=row, column=1, padx=4)
        ttk.Label(parent, width=5, textvariable=var).grid(row=row, column=2)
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
        self.btn_save.state(["disabled"] if kind == "builtin" else ["!disabled"])
        self.btn_del.state(["disabled"] if kind == "builtin" else ["!disabled"])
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
            self.v_obs.set("Off" if not o.get("enabled") else
                           "UDP" if o.get("mode") == "udp" else "Syphon (macOS)")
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
                "enabled": obs != "Off", "mode": "udp" if obs == "UDP" else "syphon",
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
        self.chk_stitch.state(["!disabled"] if dual else ["disabled"])
        self.v_xr_url.set(f"https://{_lan_ip()}:{s['xr_stream']['port']}" if s["xr_stream"]["enabled"] else "")
        self.lbl_mod.config(text="● modified – use Save / Save as copy to keep changes"
                            if s != self.loaded else "")
        if self.runner.running and self.applied is not None:
            if self._live_job:
                self.after_cancel(self._live_job)
            self._live_job = self.after(150, self.push_live)
            self._update_restart_note()

    def _restart_diff(self) -> bool:
        s = self.settings_from_form()
        return any(s[k] != self.applied[k] for k in s if k not in LIVE_KEYS)

    def _update_restart_note(self):
        need = self.applied is not None and self._restart_diff()
        self.v_note.set("Changes need a restart" if need else "")
        if need:
            self.btn_restart.pack(side="left", padx=4)
        else:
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
        except Exception:
            pass
        st = self.runner.state
        self.v_status.set(st)
        self.btn_start.config(text="Stop" if self.runner.running else "Start")
        self.btn_start.state(["disabled"] if st == R.STOPPING else ["!disabled"])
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
    root.minsize(760, 640)
    set_dock_icon("off")
    App(root)
    root.mainloop()
