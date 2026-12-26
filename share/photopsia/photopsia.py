#!/usr/bin/env python3
"""PHOTOPSIA: a glowing white audio visualizer for Wayland / Hyprland, fed by CAVA.

GTK4 + gtk4-layer-shell. Every frame is composed from GSK render nodes, so the bloom is a
real GPU gaussian blur and the transparent background is a true alpha surface.
"""
import argparse
import ctypes
import ctypes.util
import fcntl
import os
import shutil
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import photopsia_core as core  # noqa: E402


def _scan_arg(name):
    argv = sys.argv
    for i, a in enumerate(argv):
        if a == name and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


_WINDOWED = "--windowed" in sys.argv
_early = core.load_config(_scan_arg("--config"))
if _early["renderer"] not in ("", "auto") and "GSK_RENDERER" not in os.environ:
    os.environ["GSK_RENDERER"] = _early["renderer"]


def _preload_layer_shell():
    """gtk4-layer-shell must be loaded before libwayland-client, i.e. before GTK."""
    for name in ("libgtk4-layer-shell.so.0", "libgtk4-layer-shell.so",
                 ctypes.util.find_library("gtk4-layer-shell")):
        if not name:
            continue
        try:
            ctypes.CDLL(name, mode=ctypes.RTLD_GLOBAL)
            return True
        except OSError:
            continue
    return False


LAYER_LIB_OK = True
if not _WINDOWED:
    os.environ.setdefault("GDK_BACKEND", "wayland")
    LAYER_LIB_OK = _preload_layer_shell()

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, Gio, GLib, Graphene, Gsk, Gtk  # noqa: E402

LayerShell = None
if not _WINDOWED:
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell as LayerShell  # noqa: E402
    except (ValueError, ImportError):
        LayerShell = None

log = core.log
_smooth = core._smooth


def _stop(offset, r, g, b, a):
    s = Gsk.ColorStop()
    s.offset = offset
    c = Gdk.RGBA()
    c.red, c.green, c.blue, c.alpha = r, g, b, a
    s.color = c
    return s


class Visualizer(Gtk.Widget):
    __gtype_name__ = "PhotopsiaVisualizer"

    def __init__(self, cfg, layout, source):
        super().__init__()
        self.cfg = cfg
        self.L = layout
        self.source = source
        self.n = cfg["bars"]
        self.dyn = core.Dynamics(self.n, cfg)
        self.set_size_request(layout["width"], layout["height"])
        self.set_can_target(False)
        self._last = None
        self._interval = (1.0 / cfg["fps"]) if cfg["fps"] > 0 else 0.0
        self._drawn_settled = False
        self.frame_count = 0
        # reusable GI objects (allocation is the expensive part of the Python <-> GTK bridge)
        self._rect = Graphene.Rect()
        self._rr = Gsk.RoundedRect()
        self._rgba = Gdk.RGBA()
        self._rgba.red = self._rgba.green = self._rgba.blue = 1.0
        self._p0 = Graphene.Point()
        self._p1 = Graphene.Point()
        self._pt = Graphene.Point()
        self._stops = self._build_stops(cfg["tint"])
        self.add_tick_callback(self._on_tick)

    @staticmethod
    def _build_stops(tint):
        # offset 0 = top of a full-scale bar, 1 = baseline.
        # A bar only reveals the part of this gradient that it reaches, so tall bars end in
        # near-pure white while short bars stay a softer, dimmer white.
        lo = (1.0 - 0.18 * tint, 1.0 - 0.11 * tint, 1.0 - 0.03 * tint)
        mid = (1.0 - 0.04 * tint, 1.0 - 0.025 * tint, 1.0 - 0.006 * tint)
        return [
            _stop(0.00, 1.0, 1.0, 1.0, 1.00),
            _stop(0.20, 1.0, 1.0, 1.0, 0.99),
            _stop(0.60, mid[0], mid[1], mid[2], 0.84),
            _stop(1.00, lo[0], lo[1], lo[2], 0.64),
        ]

    # -- animation clock ---------------------------------------------------------------
    def _on_tick(self, _widget, clock):
        now = clock.get_frame_time() / 1_000_000.0
        if self._last is None:
            if os.environ.get("PHOTOPSIA_DEBUG"):
                log(f"surface allocated {self.get_width()}x{self.get_height()}")
            self._last = now
            self.queue_draw()
            return GLib.SOURCE_CONTINUE
        dt = now - self._last
        if self._interval and dt < self._interval * 0.92:
            return GLib.SOURCE_CONTINUE
        self._last = now
        dt = min(max(dt, 0.0005), 0.05)
        self.dyn.step(self.source.poll(time.monotonic()), dt)
        if self.dyn.settled():
            if not self._drawn_settled:       # one final frame, then stop redrawing = ~0% CPU/GPU
                self._drawn_settled = True
                self.queue_draw()
        else:
            self._drawn_settled = False
            self.queue_draw()
        return GLib.SOURCE_CONTINUE

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        if w > 0 and h > 0:
            if os.environ.get("PHOTOPSIA_DEBUG") and not getattr(self, "_logged", False):
                self._logged = True
                log(f"first draw at {w}x{h}")
            self.draw(snapshot, w, h)
            self.frame_count += 1

    # -- drawing -----------------------------------------------------------------------
    def draw(self, snap, w, h):
        cfg, dyn, n = self.cfg, self.dyn, self.n
        if cfg["fullwidth"]:
            side = 12.0
            pitch = (w - 2.0 * side) / n
            bw = max(1.5, pitch * cfg["bar_width"] / float(cfg["bar_width"] + cfg["bar_gap"]))
            span = n * pitch - (pitch - bw)
        else:
            bw = float(cfg["bar_width"])
            pitch = bw + cfg["bar_gap"]
            span = n * pitch - cfg["bar_gap"]
        x0 = (w - span) / 2.0
        base = float(h - self.L["pad_bottom"])
        hmax = float(cfg["height"])
        minh = float(cfg["min_height"])
        top = base - hmax
        bloom = cfg["bloom"]
        level, pk, cap = dyn.level, dyn.pk, dyn.cap
        gain = 0.80 + 0.70 * min(1.0, dyn.energy * 1.8)     # whole-spectrum pulse on loud passages

        xs = [x0 + i * pitch for i in range(n)]
        hs = [minh + v * (hmax - minh) for v in level]

        rect, rgba, rr = self._rect, self._rgba, self._rr
        append_color = snap.append_color
        rect_init = rect.init

        if cfg["position"] == "top":
            snap.save()
            self._pt.init(0.0, float(h))
            snap.translate(self._pt)
            snap.scale(1.0, -1.0)
        if dyn.master < 0.999:
            snap.push_opacity(dyn.master)

        if bloom > 0.0:
            r1 = core.BLOOM_R1 * cfg["bloom_radius"]
            r2 = core.BLOOM_R2 * cfg["bloom_radius"]
            # 1) wide, soft bloom
            snap.push_blur(r1)
            for i in range(n):
                v = level[i]
                b = _smooth(0.05, 0.95, v)
                a = bloom * gain * (0.06 + 0.44 * b * b + 0.60 * pk[i])
                if a < 0.01:
                    continue
                rgba.alpha = a if a < 1.0 else 1.0
                bh = hs[i]
                rect_init(xs[i] - bw * 1.3, base - bh - bw * 0.6, bw * 3.6, bh + bw * 1.2)
                append_color(rgba, rect)
            for i in range(n):          # peak flares at the tips
                p = pk[i]
                if p > 0.20:
                    a = bloom * gain * 1.10 * p
                    rgba.alpha = a if a < 1.0 else 1.0
                    s = bw * (2.6 + 3.2 * p)
                    rect_init(xs[i] + bw * 0.5 - s * 0.5, base - hs[i] - s * 0.5, s, s)
                    append_color(rgba, rect)
            snap.pop()
            # 2) tight glow hugging the bars
            snap.push_blur(r2)
            for i in range(n):
                v = level[i]
                b = _smooth(0.05, 0.95, v)
                a = bloom * (0.07 + 0.42 * b + 0.34 * pk[i])
                if a < 0.01:
                    continue
                rgba.alpha = a if a < 1.0 else 1.0
                bh = hs[i]
                rect_init(xs[i] - bw * 0.2, base - bh - bw * 0.25, bw * 1.4, bh + bw * 0.5)
                append_color(rgba, rect)
            snap.pop()

        # 3) crisp bars: bars are the alpha mask, one height-keyed gradient is the source
        snap.push_mask(Gsk.MaskMode.ALPHA)
        rgba.alpha = 1.0
        rounded = cfg["rounded"]
        for i in range(n):
            bh = hs[i]
            rect_init(xs[i], base - bh, bw, bh)
            if rounded:
                rr.init_from_rect(rect, min(bw * 0.5, bh * 0.5))
                snap.push_rounded_clip(rr)
                append_color(rgba, rect)
                snap.pop()
            else:
                append_color(rgba, rect)
        snap.pop()
        self._p0.init(0.0, top)
        self._p1.init(0.0, base)
        rect_init(x0 - 2.0, top - 6.0, span + 4.0, hmax + 6.0)
        snap.append_linear_gradient(rect, self._p0, self._p1, self._stops)
        snap.pop()

        # 4) peak-hold caps
        if cfg["peak_caps"]:
            ch = max(2.0, bw * 0.45)
            for i in range(n):
                ctop = base - (minh + cap[i] * (hmax - minh))
                if base - hs[i] - ctop < ch + 6.0:
                    continue
                a = 0.40 + 0.50 * pk[i]
                rgba.alpha = a if a < 1.0 else 1.0
                rect_init(xs[i], ctop - ch - 2.0, bw, ch)
                append_color(rgba, rect)

        if dyn.master < 0.999:
            snap.pop()
        if cfg["position"] == "top":
            snap.restore()


# --------------------------------------------------------------------------- window / app

CSS = """
window.photopsia, window.photopsia.background, window.photopsia > * {
    background: transparent; background-color: transparent;
    box-shadow: none; border: none; outline: none;
}
"""


def _install_css():
    prov = Gtk.CssProvider()
    if hasattr(prov, "load_from_string"):
        prov.load_from_string(CSS)
    else:
        prov.load_from_data(CSS.encode())
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def _find_monitor(name):
    if not name:
        return None
    mons = Gdk.Display.get_default().get_monitors()
    for i in range(mons.get_n_items()):
        m = mons.get_item(i)
        if m.get_connector() == name:
            return m
    log(f"monitor '{name}' not found; letting the compositor choose")
    return None


def _pick_monitor(cfg):
    """Configured monitor, else the first one GDK reports."""
    mon = _find_monitor(cfg["monitor"])
    if mon is None:
        mons = Gdk.Display.get_default().get_monitors()
        if mons.get_n_items():
            mon = mons.get_item(0)
    return mon


def _setup_layer(win, cfg, layout, mon=None):
    LS = LayerShell
    LS.init_for_window(win)
    LS.set_namespace(win, "photopsia")
    LS.set_layer(win, {"background": LS.Layer.BACKGROUND, "bottom": LS.Layer.BOTTOM,
                       "top": LS.Layer.TOP, "overlay": LS.Layer.OVERLAY}[cfg["layer"]])
    LS.set_keyboard_mode(win, LS.KeyboardMode.NONE)
    LS.set_exclusive_zone(win, -1)
    if cfg["fullwidth"]:
        LS.set_anchor(win, LS.Edge.LEFT, True)
        LS.set_anchor(win, LS.Edge.RIGHT, True)
    if cfg["position"] == "bottom":
        LS.set_anchor(win, LS.Edge.BOTTOM, True)
        LS.set_margin(win, LS.Edge.BOTTOM, layout["edge_margin"])
    elif cfg["position"] == "top":
        LS.set_anchor(win, LS.Edge.TOP, True)
        LS.set_margin(win, LS.Edge.TOP, layout["edge_margin"])
    if mon is None:
        mon = _find_monitor(cfg["monitor"])
    if mon is not None:
        LS.set_monitor(win, mon)


def _click_through(win):
    try:
        import cairo
        win.get_surface().set_input_region(cairo.Region())
    except Exception as exc:  # noqa: BLE001
        log(f"click-through unavailable ({exc}); the overlay may intercept clicks")


class PhotopsiaApp(Gtk.Application):
    def __init__(self, cfg, args):
        super().__init__(application_id="io.github.photopsia.visualizer",
                         flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.cfg, self.args = cfg, args
        self.source = None
        self.viz = None
        self.connect("activate", self._on_activate)

    def _on_activate(self, _app):
        cfg, args = self.cfg, self.args
        layout = core.compute_layout(cfg)
        _install_css()
        mon = None
        if cfg["fullwidth"]:
            mon = _pick_monitor(cfg)
            layout["width"] = mon.get_geometry().width if mon is not None else 1920
        self.source = core.DemoSource(cfg) if args.demo else core.CavaSource(cfg)
        if not args.demo:
            self.source.start()
        self.viz = Visualizer(cfg, layout, self.source)

        win = Gtk.Window(application=self)
        win.set_title("PHOTOPSIA")
        win.add_css_class("photopsia")
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_default_size(layout["width"], layout["height"])
        win.set_child(self.viz)
        win.connect("realize", lambda w: _click_through(w))
        if not args.windowed:
            _setup_layer(win, cfg, layout, mon)
        win.present()

        if args.duration:
            GLib.timeout_add(int(args.duration * 1000), self._quit)
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, self._quit)
        log(f"running: {cfg['bars']} bars, {layout['width']}x{layout['height']}px, "
            f"layer={cfg['layer']}, position={cfg['position']}, "
            f"source={'demo' if args.demo else 'cava'}, renderer={os.environ.get('GSK_RENDERER', 'auto')}")

    def _quit(self, *_):
        if self.source:
            self.source.stop()
        self.quit()
        return GLib.SOURCE_REMOVE


def _acquire_lock():
    fd = os.open(core.LOCK_FILE, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    with open(core.PID_FILE, "w") as fh:
        fh.write(str(os.getpid()))
    return fd


def parse_args():
    ap = argparse.ArgumentParser(prog="photopsia.py", description="PHOTOPSIA glowing white audio visualizer")
    ap.add_argument("--config", help="path to photopsia.conf")
    ap.add_argument("--demo", action="store_true", help="synthetic animation, no audio needed")
    ap.add_argument("--duration", type=float, default=0, help="quit after N seconds")
    ap.add_argument("--windowed", action="store_true", help="debug: normal window instead of a layer-shell surface")
    ap.add_argument("--layer", choices=("background", "bottom", "top", "overlay"))
    ap.add_argument("--position", choices=("bottom", "top", "center"))
    ap.add_argument("--monitor")
    ap.add_argument("--fullwidth", action=argparse.BooleanOptionalAction, default=None,
                    help="stretch across the whole screen edge (default from config)")
    ap.add_argument("--bars", type=int)
    ap.add_argument("--height", type=int)
    ap.add_argument("--cava-config", dest="cava_base_config", help="CAVA config to derive from (read-only)")
    return ap.parse_args()


def main():
    args = parse_args()
    cfg = core.load_config(args.config, {
        "layer": args.layer, "position": args.position, "monitor": args.monitor,
        "fullwidth": args.fullwidth, "bars": args.bars, "height": args.height, "cava_base_config": args.cava_base_config,
    })
    if not args.windowed:
        if LayerShell is None or not LAYER_LIB_OK:
            log("gtk4-layer-shell is missing. Install it (sudo pacman -S gtk4-layer-shell) or run `photopsia doctor`.")
            return 2
        if not os.environ.get("WAYLAND_DISPLAY"):
            log("WAYLAND_DISPLAY is not set; start PHOTOPSIA from inside your Hyprland session.")
            return 2
    if not args.demo and not (os.path.isfile(cfg["cava"]) or shutil.which(cfg["cava"])):
        log(f"cava not found ('{cfg['cava']}'). Install it with: sudo pacman -S cava")
        return 2
    lock = _acquire_lock()
    if lock is None:
        log("already running")
        return 1
    if not args.windowed and not Gtk.init_check():
        log("could not open the Wayland display")
        return 2
    if not args.windowed and not LayerShell.is_supported():
        log("this compositor does not support wlr-layer-shell; use --windowed for a plain window")
        return 2
    app = PhotopsiaApp(cfg, args)
    try:
        return app.run([sys.argv[0]])
    finally:
        if app.source:
            app.source.stop()
        try:
            os.unlink(core.PID_FILE)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
