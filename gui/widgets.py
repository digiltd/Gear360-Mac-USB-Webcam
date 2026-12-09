"""
gui/widgets.py — Small custom Tk widgets for the single-column GUI.

ttk on macOS (aqua) can't be recoloured, so the switch, pill buttons, chips,
lens picker and collapsible sections are drawn on tk.Canvas. Colours come from
one palette picked at startup (light or dark, from the macOS appearance).
"""

import subprocess
import sys
import tkinter as tk
import tkinter.font as tkfont


# --------------------------------------------------------------- palette
def _is_dark() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        out = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                             capture_output=True, text=True, timeout=1).stdout
        return "dark" in out.lower()
    except Exception:
        return False


LIGHT = dict(bg="#ececee", card="#f8f8fa", card_border="#d2d2d7", bar="#f4f4f6",
             text="#1d1d1f", muted="#55555c", accent="#2f62d6", on_accent="#ffffff",
             chip_on_bg="#e3ebfb", chip_on_fg="#1a4fb8", control="#ffffff",
             control_border="#c4c4c8", track_off="#86868b", knob="#ffffff",
             danger="#a8281f", ok="#1c7a3a", idle="#5f5f66", link="#1a4fb8",
             disabled_fg="#a0a0a6", log_bg="#ffffff", modified="#9a5b00")
DARK = dict(bg="#232326", card="#2c2c30", card_border="#3e3e44", bar="#28282b",
            text="#ececf0", muted="#a6a6ae", accent="#4a7cf0", on_accent="#ffffff",
            chip_on_bg="#26375e", chip_on_fg="#b9ceff", control="#38383d",
            control_border="#4d4d54", track_off="#5d5d64", knob="#f2f2f5",
            danger="#ff7b70", ok="#5fd387", idle="#a6a6ae", link="#8fb0ff",
            disabled_fg="#6e6e76", log_bg="#1c1c1f", modified="#e0a346")

PAL = dict(LIGHT)


def init_palette(root: tk.Misc | None = None):
    """Pick light/dark. Cards take the exact system window colour, because aqua
    ttk widgets (combobox, scale, checkbutton) paint that colour behind themselves."""
    PAL.clear()
    dark = _is_dark()
    PAL.update(DARK if dark else LIGHT)
    if root is not None and sys.platform == "darwin":
        try:
            r, g, b = (v // 257 for v in root.winfo_rgb("systemWindowBackgroundColor"))
            PAL["card"] = "#%02x%02x%02x" % (r, g, b)
            k = 0.94 if not dark else 0.82          # page a little darker than the cards
            PAL["bg"] = "#%02x%02x%02x" % (int(r * k), int(g * k), int(b * k))
        except tk.TclError:
            pass
    return PAL


def round_rect(cv: tk.Canvas, x1, y1, x2, y2, r, **kw):
    """Rounded rectangle as a smoothed polygon (antialiased on macOS)."""
    r = min(r, (x2 - x1) / 2, (y2 - y1) / 2)
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, splinesteps=24, **kw)


class _CanvasControl(tk.Canvas):
    """Canvas that behaves like a focusable button (click / Space / Return)."""

    def __init__(self, parent, width, height, bg=None, **kw):
        bg = bg or parent.cget("bg")
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0,
                         bd=0, takefocus=1, cursor="hand2", **kw)
        self._enabled = True
        self._focus = False
        self.bind("<Button-1>", lambda _e: self._activate())
        self.bind("<KeyPress-space>", lambda _e: self._activate())
        self.bind("<Return>", lambda _e: self._activate())
        self.bind("<FocusIn>", lambda _e: self._set_focus(True))
        self.bind("<FocusOut>", lambda _e: self._set_focus(False))

    def _set_focus(self, f):
        self._focus = f
        self.redraw()

    def _activate(self):
        if self._enabled:
            self.focus_set()
            self.on_activate()

    def on_activate(self):
        pass

    def set_enabled(self, on: bool):
        self._enabled = on
        self.config(cursor="hand2" if on else "arrow", takefocus=1 if on else 0)
        self.redraw()

    def _focus_ring(self, x1, y1, x2, y2, r):
        if self._focus:
            round_rect(self, x1, y1, x2, y2, r, fill="", outline=PAL["accent"], width=2)

    def redraw(self):
        pass


# ---------------------------------------------------------------- switch
class Switch(_CanvasControl):
    W, H = 40, 24

    def __init__(self, parent, variable: tk.BooleanVar, bg=None):
        super().__init__(parent, self.W + 4, self.H + 4, bg=bg)
        self.var = variable
        variable.trace_add("write", lambda *_: self.redraw())
        self.redraw()

    def on_activate(self):
        self.var.set(not self.var.get())

    def redraw(self):
        self.delete("all")
        on = bool(self.var.get())
        track = PAL["accent"] if on else PAL["track_off"]
        if not self._enabled:
            track = PAL["card_border"]
        round_rect(self, 2, 2, 2 + self.W, 2 + self.H, self.H / 2, fill=track, outline="")
        kx = 2 + (self.W - self.H + 2 if on else 2)
        self.create_oval(kx, 4, kx + self.H - 4, self.H, fill=PAL["knob"], outline="")
        self._focus_ring(0, 0, self.W + 3, self.H + 3, (self.H + 4) / 2)


# ------------------------------------------------------------ pill / chip
class Pill(_CanvasControl):
    """Rounded button. kind: primary | danger | chip. `variable` makes it a toggle."""

    def __init__(self, parent, text, command=None, variable=None, kind="chip",
                 icon=None, height=32, min_width=0, radius=None, bold=False, bg=None):
        self.font = tkfont.nametofont("TkDefaultFont").copy()
        if bold:
            self.font.configure(weight="bold")
        self.text, self.command, self.var, self.kind, self.icon = text, command, variable, kind, icon
        self.h, self.min_width = height, min_width
        self.radius = height / 2 if radius is None else radius
        super().__init__(parent, self._width(), height, bg=bg)
        if variable is not None:
            variable.trace_add("write", lambda *_: self.redraw())
        self.redraw()

    def _width(self):
        w = self.font.measure(self.text) + 28 + (22 if self.icon else 0)
        return max(w, self.min_width)

    def configure_pill(self, text=None, kind=None):
        changed = False
        if text is not None and text != self.text:
            self.text, changed = text, True
        if kind is not None and kind != self.kind:
            self.kind, changed = kind, True
        if changed:
            self.config(width=self._width())
            self.redraw()

    def on_activate(self):
        if self.var is not None:
            self.var.set(not self.var.get())
        if self.command:
            self.command()

    def redraw(self):
        self.delete("all")
        w, h = int(self.cget("width")), self.h
        on = bool(self.var.get()) if self.var is not None else False
        if self.kind == "primary":
            fill, fg, border = PAL["accent"], PAL["on_accent"], ""
        elif self.kind == "danger":
            fill, fg, border = PAL["control"], PAL["danger"], PAL["danger"]
        elif on:
            fill, fg, border = PAL["chip_on_bg"], PAL["chip_on_fg"], PAL["accent"]
        else:
            fill, fg, border = PAL["control"], PAL["text"], PAL["control_border"]
        if not self._enabled:
            fg = PAL["disabled_fg"]
            if self.kind == "primary":
                fill = PAL["card_border"]
        round_rect(self, 1, 1, w - 1, h - 1, self.radius, fill=fill,
                   outline=border or fill, width=1.5 if self.kind == "danger" else 1)
        tx = w / 2
        if self.icon:
            tx += 11
            self.icon(self, tx - self.font.measure(self.text) / 2 - 13, h / 2, fg)
        self.create_text(tx, h / 2, text=self.text, fill=fg, font=self.font)
        self._focus_ring(0, 0, w - 1, h - 1, self.radius)


def eye_icon(cv, cx, cy, color):
    cv.create_oval(cx - 8, cy - 5, cx + 8, cy + 5, outline=color, width=1.6)
    cv.create_oval(cx - 2.6, cy - 2.6, cx + 2.6, cy + 2.6, fill=color, outline=color)


# ------------------------------------------------------------ lens picker
def lens_icon(cv, cx, cy, kind, color, r=8.5):
    """Top-down camera body with a dot per active lens: front = top, rear = bottom."""
    cv.create_oval(cx - r, cy - r, cx + r, cy + r, outline=color, width=1.6)
    d, off = r * 0.26, r * 0.45
    if kind in ("front", "both"):
        cv.create_oval(cx - d, cy - off - d, cx + d, cy - off + d, fill=color, outline=color)
    if kind in ("rear", "both"):
        cv.create_oval(cx - d, cy + off - d, cx + d, cy + off + d, fill=color, outline=color)


class LensButton(_CanvasControl):
    """One lens choice: large icon with a centred label underneath."""
    W, H = 96, 76

    def __init__(self, parent, key, label, variable: tk.StringVar, command=None, bg=None):
        self.key, self.label, self.var, self.command = key, label, variable, command
        self.font = tkfont.nametofont("TkDefaultFont").copy()
        super().__init__(parent, self.W, self.H, bg=bg)
        variable.trace_add("write", lambda *_: self.redraw())
        self.redraw()

    def on_activate(self):
        if self.var.get() != self.key:
            self.var.set(self.key)
            if self.command:
                self.command()

    def redraw(self):
        self.delete("all")
        sel = self.var.get() == self.key
        fill = PAL["accent"] if sel else PAL["control"]
        fg = PAL["on_accent"] if sel else PAL["text"]
        round_rect(self, 1, 1, self.W - 1, self.H - 1, 10, fill=fill,
                   outline=fill if sel else PAL["control_border"])
        lens_icon(self, self.W / 2, 29, self.key, fg, r=15)
        self.create_text(self.W / 2, 60, text=self.label, fill=fg, font=self.font)
        self._focus_ring(0, 0, self.W - 1, self.H - 1, 10)


class LensPicker(tk.Frame):
    """Front / Rear / Both buttons, centred, bound to a StringVar. Arrow keys move."""
    ITEMS = (("front", "Front"), ("rear", "Rear"), ("both", "Both"))

    def __init__(self, parent, variable: tk.StringVar, command=None, tips=None):
        super().__init__(parent, bg=parent.cget("bg"))
        row = tk.Frame(self, bg=self.cget("bg"))
        row.pack(anchor="center")
        self.buttons = []
        for i, (key, label) in enumerate(self.ITEMS):
            b = LensButton(row, key, label, variable, command, bg=self.cget("bg"))
            b.pack(side="left", padx=5)
            b.bind("<Left>", lambda _e, i=i: self._move(i - 1))
            b.bind("<Right>", lambda _e, i=i: self._move(i + 1))
            if tips and key in tips:
                Tooltip(b, tips[key])
            self.buttons.append(b)

    def _move(self, i):
        b = self.buttons[i % len(self.buttons)]
        b.focus_set()
        b.on_activate()


# ------------------------------------------------------------ tooltip
class Tooltip:
    """Small dark bubble shown above a widget after a short hover."""
    DELAY = 550

    def __init__(self, widget, text, wrap=280):
        self.w, self.text, self.wrap = widget, text, wrap
        self.tip = None
        self._job = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _e=None):
        self._cancel()
        self._job = self.w.after(self.DELAY, self._show)

    def _cancel(self):
        if self._job:
            self.w.after_cancel(self._job)
            self._job = None

    def _show(self):
        self._job = None
        if self.tip or not self.w.winfo_viewable():
            return
        t = tk.Toplevel(self.w)
        t.wm_overrideredirect(True)
        try:
            t.wm_attributes("-topmost", True)
        except tk.TclError:
            pass
        small = tkfont.nametofont("TkDefaultFont").copy()
        small.configure(size=max(9, int(small.cget("size")) - 1))
        tk.Label(t, text=self.text, bg="#2b2b2f", fg="#f5f5f7", font=small, justify="left",
                 wraplength=self.wrap, padx=9, pady=6).pack()
        t.update_idletasks()
        tw, th = t.winfo_reqwidth(), t.winfo_reqheight()
        x = self.w.winfo_rootx() + self.w.winfo_width() // 2 - tw // 2
        x = max(4, min(x, self.w.winfo_screenwidth() - tw - 4))
        y = self.w.winfo_rooty() - th - 6
        if y < 30:                                   # no room above: show below
            y = self.w.winfo_rooty() + self.w.winfo_height() + 6
        t.wm_geometry("+%d+%d" % (x, y))
        self.tip = t

    def _hide(self, _e=None):
        self._cancel()
        if self.tip:
            self.tip.destroy()
            self.tip = None


# ------------------------------------------------------------ section
class Section(tk.Frame):
    """Card with a clickable header (chevron, title, summary, optional right widget)
    and a body that collapses."""

    def __init__(self, parent, title, summary_var=None, opened=False, note=None):
        super().__init__(parent, bg=PAL["card"], highlightthickness=1,
                         highlightbackground=PAL["card_border"], highlightcolor=PAL["card_border"])
        self.opened = opened
        head = tk.Frame(self, bg=PAL["card"], cursor="hand2", takefocus=1)
        head.pack(fill="x")
        self.head = head
        bold = tkfont.nametofont("TkDefaultFont").copy()
        bold.configure(weight="bold")
        small = tkfont.nametofont("TkDefaultFont").copy()
        small.configure(size=max(9, int(small.cget("size")) - 1))
        self.chev = tk.Canvas(head, width=14, height=14, bg=PAL["card"], highlightthickness=0, bd=0)
        self.chev.pack(side="left", padx=(12, 6), pady=11)
        tk.Label(head, text=title, font=bold, bg=PAL["card"], fg=PAL["text"]).pack(side="left")
        self.right = tk.Frame(head, bg=PAL["card"])
        self.right.pack(side="right", padx=(6, 10))
        self.summary = tk.Label(head, textvariable=summary_var, font=small, bg=PAL["card"],
                                fg=PAL["muted"], anchor="e")
        self.summary.pack(side="right", fill="x", expand=True, padx=(8, 0))
        for w in (head, self.chev, self.summary, *head.winfo_children()):
            if w is not self.right:
                w.bind("<Button-1>", lambda _e: self.toggle())
        head.bind("<KeyPress-space>", lambda _e: self.toggle())
        head.bind("<Return>", lambda _e: self.toggle())
        head.bind("<FocusIn>", lambda _e: head.config(highlightthickness=0) or self._draw_chev(True))
        head.bind("<FocusOut>", lambda _e: self._draw_chev(False))
        self.body = tk.Frame(self, bg=PAL["card"])
        if note:
            self._add_note(note, small)
        self._draw_chev(False)
        if opened:
            self.body.pack(fill="x", padx=14, pady=(0, 12))

    def _add_note(self, text, font):
        """'About this section' line at the top of the body; the text is collapsed by default."""
        box = tk.Frame(self.body, bg=PAL["card"])
        box.pack(fill="x", pady=(0, 6))
        self._note_open = False
        link = tk.Label(box, text="▸  About this section", bg=PAL["card"], fg=PAL["link"],
                        font=font, cursor="hand2", anchor="w", takefocus=1)
        link.pack(anchor="w")
        msg = tk.Label(box, text=text, bg=PAL["card"], fg=PAL["muted"], font=font,
                       justify="left", anchor="w", wraplength=360)

        def toggle(_e=None):
            self._note_open = not self._note_open
            link.config(text=("▾" if self._note_open else "▸") + "  About this section")
            if self._note_open:
                msg.pack(fill="x", pady=(3, 2))
            else:
                msg.pack_forget()

        link.bind("<Button-1>", toggle)
        link.bind("<KeyPress-space>", toggle)
        link.bind("<Return>", toggle)
        box.bind("<Configure>", lambda e: msg.config(wraplength=max(200, e.width - 8)))

    def _draw_chev(self, focus):
        c = self.chev
        c.delete("all")
        color = PAL["accent"] if focus else PAL["text"]
        if self.opened:
            c.create_line(2, 4, 7, 10, 12, 4, fill=color, width=2, capstyle="round", joinstyle="round")
        else:
            c.create_line(4, 2, 10, 7, 4, 12, fill=color, width=2, capstyle="round", joinstyle="round")

    def toggle(self):
        self.opened = not self.opened
        if self.opened:
            self.body.pack(fill="x", padx=14, pady=(0, 12))
        else:
            self.body.pack_forget()
        self._draw_chev(self.head.focus_get() is self.head)


# ------------------------------------------------------------ scroll area
class ScrollArea(tk.Frame):
    """Vertically scrolling container; put widgets in `.inner`."""

    def __init__(self, parent, bg):
        super().__init__(parent, bg=bg)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.sb = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _e: self._update())
        self.canvas.bind("<Configure>", lambda e: (self.canvas.itemconfig(self._win, width=e.width),
                                                   self._update()))
        self.canvas.configure(yscrollincrement=1)      # scroll in pixels
        self.bind_all("<MouseWheel>", self._wheel, add="+")
        try:   # Tk 9: trackpads send <TouchpadScroll>, not <MouseWheel>
            self.bind_all("<TouchpadScroll>", self._touchpad, add="+")
        except tk.TclError:
            pass
        # ttk combobox/scale change their value on wheel/trackpad events: scrolling the
        # page over the Resolution box would silently switch profile. Scroll instead.
        for cls in ("TCombobox", "TScale"):
            for seq, fn in (("<MouseWheel>", self._wheel), ("<TouchpadScroll>", self._touchpad)):
                try:
                    self.bind_class(cls, seq, lambda e, fn=fn: (fn(e), "break")[1])
                except tk.TclError:
                    pass
        self._sb_shown = False

    def _update(self):
        self.canvas.configure(scrollregion=(0, 0, self.canvas.winfo_width(),
                                            self.inner.winfo_reqheight()))

    def _on_scroll(self, lo, hi):
        need = float(lo) > 0 or float(hi) < 1
        if need != self._sb_shown:
            self._sb_shown = need
            if need:
                self.sb.pack(side="right", fill="y")
            else:
                self.sb.pack_forget()
        self.sb.set(lo, hi)

    def _mine(self, e) -> bool:
        w = e.widget
        if isinstance(w, str) or not str(w).startswith(str(self)):
            return False
        if isinstance(w, tk.Text):        # the log scrolls itself
            return False
        return self._sb_shown

    def _wheel(self, e):
        """Mouse wheel: Tk 9 reports 120 per notch; Tk 8.6 on macOS reports small ints."""
        if not self._mine(e) or not e.delta:
            return
        steps = e.delta / 120 if abs(e.delta) >= 120 else e.delta
        self.canvas.yview_scroll(int(round(-steps * 40)) or (-1 if steps > 0 else 1), "units")

    def _touchpad(self, e):
        """Trackpad: delta packs (dx, dy) in pixels; decode with tk::PreciseScrollDeltas."""
        if not self._mine(e):
            return
        try:
            _dx, dy = self.tk.splitlist(self.tk.call("::tk::PreciseScrollDeltas", e.delta))
            dy = int(float(dy))
        except tk.TclError:
            return
        if dy:
            self.canvas.yview_scroll(-dy, "units")
