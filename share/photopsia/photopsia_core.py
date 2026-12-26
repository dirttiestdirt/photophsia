#!/usr/bin/env python3
"""PHOTOPSIA core: configuration, CAVA bridge, motion model, demo signal, diagnostics.

Standard library only, so `photopsia doctor` still works when GTK is missing.
This module only ever READS your CAVA configuration. The config it feeds to CAVA is a
derived copy written to ~/.cache/photopsia/cava.conf.
"""
from __future__ import annotations

import configparser
import ctypes
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

APP = "photopsia"
VERSION = "1.1.0"


def _xdg(var: str, fallback: str) -> str:
    return os.environ.get(var) or os.path.expanduser(fallback)


CONFIG_DIR = os.path.join(_xdg("XDG_CONFIG_HOME", "~/.config"), APP)
CACHE_DIR = os.path.join(_xdg("XDG_CACHE_HOME", "~/.cache"), APP)
RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
PID_FILE = os.path.join(RUNTIME_DIR, "photopsia.pid")
LOCK_FILE = os.path.join(RUNTIME_DIR, "photopsia.lock")
USER_CONFIG = os.path.join(CONFIG_DIR, "photopsia.conf")
DERIVED_CAVA_CONFIG = os.path.join(CACHE_DIR, "cava.conf")
CAVA_LOG = os.path.join(CACHE_DIR, "cava.log")


def log(msg: str) -> None:
    print(f"[photopsia {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- config

DEFAULTS = {
    # placement
    "position": "bottom",      # bottom | top | center
    "layer": "bottom",         # background | bottom | top | overlay
    "margin": 0,               # px between the visualizer baseline and the screen edge (0 = flush with the bottom)
    "monitor": "",             # connector name such as DP-1; empty = compositor default
    # bars
    "fullwidth": True,         # stretch across the whole screen edge (bars share the width evenly)
    "bars": 192,               # even number; in fullwidth mode bar_width:bar_gap only sets the ratio
    "bar_width": 3,
    "bar_gap": 7,
    "height": 300,             # height of a full-scale bar in px
    "min_height": 3,           # idle dot height in px
    "rounded": True,
    # light
    "bloom": 1.0,              # 0 disables the glow layers entirely
    "bloom_radius": 1.0,       # scales how far the glow spreads
    "peak_caps": True,
    "tint": 0.35,              # 0 = neutral white everywhere, 1 = cooler low end
    # motion
    "attack": 55.0,            # how fast bars chase rising audio (1/s)
    "fall": 11.0,              # fall acceleration; higher = snappier drop
    "idle_fade": True,         # dim the whole thing after ~3 s of silence
    "idle_opacity": 0.22,
    "fps": 0,                  # 0 = follow the display refresh rate; otherwise cap
    # system
    "cava": "cava",
    "cava_base_config": "~/.config/cava/config_base",
    "renderer": "ngl",         # ngl | vulkan | cairo | auto (GTK renderer)
}

_CHOICES = {
    "position": ("bottom", "top", "center"),
    "layer": ("background", "bottom", "top", "overlay"),
    "renderer": ("ngl", "vulkan", "cairo", "gl", "auto", ""),
}


def load_config(path: str | None = None, overrides: dict | None = None) -> dict:
    cfg = dict(DEFAULTS)
    path = path or USER_CONFIG
    cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#",))
    try:
        cp.read(path, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError) as exc:
        log(f"could not read {path}: {exc}; using defaults")
    section = cp["photopsia"] if cp.has_section("photopsia") else {}
    for key, default in DEFAULTS.items():
        if key not in section:
            continue
        raw = section[key].strip()
        try:
            if isinstance(default, bool):
                cfg[key] = raw.lower() in ("1", "true", "yes", "on")
            elif isinstance(default, int):
                cfg[key] = int(float(raw))
            elif isinstance(default, float):
                cfg[key] = float(raw)
            else:
                cfg[key] = raw
        except ValueError:
            log(f"ignoring invalid value for '{key}': {raw!r}")
    for key, value in (overrides or {}).items():
        if value is not None and key in DEFAULTS:
            cfg[key] = value
    return _sanitize(cfg)


def _sanitize(cfg: dict) -> dict:
    for key, choices in _CHOICES.items():
        if cfg[key] not in choices:
            log(f"'{key}' must be one of {choices}; falling back to '{DEFAULTS[key]}'")
            cfg[key] = DEFAULTS[key]
    cfg["bars"] = max(8, min(256, int(cfg["bars"]))) // 2 * 2
    cfg["bar_width"] = max(1, int(cfg["bar_width"]))
    cfg["bar_gap"] = max(0, int(cfg["bar_gap"]))
    cfg["height"] = max(20, int(cfg["height"]))
    cfg["min_height"] = max(1, int(cfg["min_height"]))
    cfg["margin"] = max(0, int(cfg["margin"]))
    cfg["bloom"] = max(0.0, float(cfg["bloom"]))
    cfg["bloom_radius"] = max(0.2, float(cfg["bloom_radius"]))
    cfg["tint"] = max(0.0, min(1.0, float(cfg["tint"])))
    cfg["attack"] = max(5.0, float(cfg["attack"]))
    cfg["fall"] = max(1.0, float(cfg["fall"]))
    cfg["fps"] = max(0, int(cfg["fps"]))
    cfg["idle_opacity"] = max(0.0, min(1.0, float(cfg["idle_opacity"])))
    cfg["cava_base_config"] = os.path.expanduser(str(cfg["cava_base_config"]))
    cfg["cava"] = os.path.expanduser(str(cfg["cava"]))
    return cfg


BLOOM_R1 = 30.0   # wide halo blur radius (px at bloom_radius = 1)
BLOOM_R2 = 8.0    # tight glow blur radius


def compute_layout(cfg: dict) -> dict:
    """Surface geometry. The surface is only as big as the bars plus room for the bloom."""
    pitch = cfg["bar_width"] + cfg["bar_gap"]
    span = cfg["bars"] * pitch - cfg["bar_gap"]
    pad = (int(math.ceil(BLOOM_R1 * cfg["bloom_radius"] * 2.3)) + 8) if cfg["bloom"] > 0 else 8
    if cfg["position"] == "center":
        pad_bottom, edge_margin = pad, 0
    else:
        pad_bottom = min(pad, cfg["margin"])
        edge_margin = cfg["margin"] - pad_bottom
    if cfg["fullwidth"]:
        span = 0
    return {
        "pad": pad,
        "pad_bottom": pad_bottom,
        "edge_margin": edge_margin,
        "span": span,
        "width": 1 if cfg["fullwidth"] else span + 2 * pad,
        "height": cfg["height"] + pad + pad_bottom,
    }


# --------------------------------------------------------------------------- CAVA

def _new_parser() -> configparser.RawConfigParser:
    cp = configparser.RawConfigParser(
        strict=False, interpolation=None, delimiters=("=",),
        comment_prefixes=("#", ";"), inline_comment_prefixes=None, allow_no_value=True,
    )
    cp.optionxform = str  # keep key case
    return cp


def build_cava_config(cfg: dict, out_path: str = DERIVED_CAVA_CONFIG):
    """Derive a raw-output CAVA config from the user's base config (read-only).

    Everything except [color] and [output] is carried over untouched (input source,
    smoothing, EQ, sensitivity...), so the visualizer 'hears' and shapes the spectrum
    exactly like the terminal CAVA does. Returns (path, base_file_used_or_None).
    """
    cp = _new_parser()
    used = None
    for cand in (cfg["cava_base_config"], os.path.expanduser("~/.config/cava/config")):
        if cand and os.path.isfile(cand):
            try:
                cp.read(cand, encoding="utf-8")
                used = cand
                break
            except (configparser.Error, UnicodeDecodeError, OSError) as exc:
                log(f"could not parse {cand}: {exc}")
                cp = _new_parser()

    old_output = dict(cp["output"]) if cp.has_section("output") else {}
    for sec in ("output", "color"):
        if cp.has_section(sec):
            cp.remove_section(sec)
    if not cp.has_section("general"):
        cp.add_section("general")
    for key in ("bar_width", "bar_spacing"):  # ncurses-only
        cp.remove_option("general", key)
    cp.set("general", "bars", str(cfg["bars"]))
    if not cp.has_option("general", "framerate"):
        cp.set("general", "framerate", "90")

    cp.add_section("output")
    out = {
        "method": "raw",
        "raw_target": "/dev/stdout",
        "data_format": "ascii",
        "ascii_max_range": "1000",
        "bar_delimiter": "59",
        "frame_delimiter": "10",
    }
    for key in ("channels", "mono_option", "reverse"):
        if key in old_output and old_output[key] is not None:
            out[key] = old_output[key]
    for key, value in out.items():
        cp.set("output", key, value)

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# Generated by PHOTOPSIA at every launch. Do not edit.\n")
        fh.write(f"# Derived (read-only) from: {used or 'built-in CAVA defaults'}\n")
        cp.write(fh, space_around_delimiters=True)
    os.chmod(tmp, 0o600)
    os.replace(tmp, out_path)
    return out_path, used


def _set_pdeathsig() -> None:
    """Make CAVA die with us, even if we are SIGKILLed."""
    try:
        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
    except Exception:
        pass


class CavaSource:
    """Runs `cava` with raw ASCII output and exposes the newest frame as floats in 0..1."""

    STALE_AFTER = 0.6  # seconds without a frame -> report silence so bars fall

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.n = cfg["bars"]
        self.latest = [0.0] * self.n
        self._zeros = [0.0] * self.n
        self.proc = None
        self._ended = None
        self._next_start = 0.0
        self._backoff = 1.0
        self.last_frame = 0.0
        self.frames = 0
        self.error = None

    def start(self) -> bool:
        try:
            path, _used = build_cava_config(self.cfg)
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(CAVA_LOG, "wb") as logf:
                self.proc = subprocess.Popen(
                    [self.cfg["cava"], "-p", path],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=logf,
                    preexec_fn=_set_pdeathsig, close_fds=True,
                )
        except OSError as exc:
            self.error = f"cannot start cava: {exc}"
            log(self.error)
            self._schedule_retry(time.monotonic())
            return False
        self._ended = None
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        return True

    def _read(self, proc) -> None:
        n = self.n
        stream = proc.stdout
        try:
            for line in iter(stream.readline, b""):
                parts = [p for p in line.strip().split(b";") if p]
                if not parts:
                    continue
                try:
                    vals = [min(1.0, int(p) / 1000.0) for p in parts]
                except ValueError:
                    continue
                if len(vals) != n:
                    vals = (vals + [0.0] * n)[:n]
                self.latest = vals
                self.last_frame = time.monotonic()
                self.frames += 1
        except (OSError, ValueError):
            pass
        self._ended = proc

    def _schedule_retry(self, now: float) -> None:
        self._next_start = now + self._backoff
        self._backoff = min(self._backoff * 2.0, 10.0)

    def poll(self, now: float) -> list:
        if self._ended is not None and self._ended is self.proc:
            tail = ""
            try:
                with open(CAVA_LOG, "r", errors="replace") as fh:
                    lines = fh.read().strip().splitlines()
                tail = lines[-1] if lines else ""
            except OSError:
                pass
            log("cava exited; restarting" + (f" ({tail.strip()[:120]})" if tail else ""))
            self.stop()
            self._schedule_retry(now)
        if self.proc is None and now >= self._next_start:
            self.start()
        if self.frames and self._backoff > 1.0 and now - self.last_frame < 0.2:
            self._backoff = 1.0
        if now - self.last_frame > self.STALE_AFTER:
            return self._zeros
        return self.latest

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.0)
        except OSError:
            pass
        try:
            proc.stdout.close()
        except OSError:
            pass


# --------------------------------------------------------------------------- demo signal

def _smooth(e0: float, e1: float, x: float) -> float:
    t = (x - e0) / (e1 - e0)
    t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
    return t * t * (3.0 - 2.0 * t)


class DemoSource:
    """Synthetic 'music' with the same stereo layout as CAVA (bass centre, treble edges)."""

    def __init__(self, cfg: dict):
        self.n = cfg["bars"]
        self.t0 = time.monotonic()

    def poll(self, now: float) -> list:
        t = now - self.t0
        n = self.n
        mid = (n - 1) / 2.0
        bpm = 112.0
        beat = (t * bpm / 60.0)
        kick = math.exp(-(beat % 1.0) * 6.5)
        off = math.exp(-((beat * 2.0 + 1.0) % 1.0) * 11.0)
        swell = 0.70 + 0.30 * math.sin(t * 0.45)
        out = []
        for i in range(n):
            d = abs(i - mid) / mid                              # 0 = bass, 1 = treble
            tilt = 0.92 - 0.50 * d ** 0.8
            body = 0.30 + 0.42 * (0.5 + 0.5 * math.sin(t * 2.3 + d * 7.0 + 0.8 * math.sin(t * 0.7) + (0.25 if i < n // 2 else 0.0)))
            v = tilt * body * swell
            v += kick * math.exp(-d * 4.5) * 0.62
            v += off * _smooth(0.40, 1.0, d) * (0.5 + 0.5 * math.sin(t * 41.0 + i * 1.9)) ** 2 * 0.45
            out.append(max(0.0, min(1.0, v)))
        return out

    def stop(self) -> None:
        pass


# --------------------------------------------------------------------------- motion model

class Dynamics:
    """Turns raw spectrum targets into fluid, physically plausible bar motion.

    level : displayed height 0..1 (instant-ish attack, accelerating fall)
    pk    : glow envelope 0..1 (kicks on sharp rises and on very tall bars, then lingers)
    cap   : peak-hold marker height
    """

    def __init__(self, n: int, cfg: dict):
        self.n = n
        self.attack = cfg["attack"]
        self.fall = cfg["fall"]
        self.idle_fade = cfg["idle_fade"]
        self.idle_opacity = cfg["idle_opacity"]
        self.level = [0.0] * n
        self.vel = [0.0] * n
        self.pk = [0.0] * n
        self.cap = [0.0] * n
        self.cap_vel = [0.0] * n
        self.cap_hold = [0.0] * n
        self.energy = 0.0
        self.master = 1.0
        self.silent_for = 0.0
        self._want = 1.0

    def step(self, target, dt: float) -> None:
        n = self.n
        level, vel, pk = self.level, self.vel, self.pk
        cap, cap_vel, cap_hold = self.cap, self.cap_vel, self.cap_hold
        a_gain = 1.0 - math.exp(-dt * self.attack)
        pk_decay = math.exp(-dt * 6.0)
        pk_gain = 1.0 - math.exp(-dt * 45.0)
        inv_dt = 1.0 / dt
        fall = self.fall
        total = 0.0
        loudest = 0.0
        for i in range(n):
            t = target[i]
            t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
            v = level[i]
            if t >= v:
                nv = v + (t - v) * a_gain
                vel[i] = 0.0
            else:
                vel[i] += fall * dt
                nv = v - (0.10 + vel[i]) * dt
                if nv < t:
                    nv = t
            level[i] = nv

            drive = 0.0
            rise = (nv - v) * inv_dt
            if rise > 0.0:
                drive = min(1.0, rise / 14.0) * min(1.0, nv * 2.0)
            high = _smooth(0.62, 1.0, nv) * 0.70
            if high > drive:
                drive = high
            p = pk[i] * pk_decay
            if drive > p:
                p += (drive - p) * pk_gain
            pk[i] = p

            if nv >= cap[i]:
                cap[i] = nv
                cap_hold[i] = 0.10
                cap_vel[i] = 0.0
            elif cap_hold[i] > 0.0:
                cap_hold[i] -= dt
            else:
                cap_vel[i] += 6.0 * dt
                c = cap[i] - cap_vel[i] * dt
                cap[i] = c if c > nv else nv
            total += nv
            if nv > loudest:
                loudest = nv

        avg = total / n
        self.energy += (avg - self.energy) * (1.0 - math.exp(-dt * 8.0))
        if loudest > 0.02 or max(target) > 0.02:
            self.silent_for = 0.0
        else:
            self.silent_for += dt
        self._want = self.idle_opacity if (self.idle_fade and self.silent_for > 3.0) else 1.0
        self.master += (self._want - self.master) * (1.0 - math.exp(-dt * 1.8))

    def settled(self) -> bool:
        return (max(self.level) < 0.003 and max(self.pk) < 0.004 and max(self.cap) < 0.004
                and abs(self.master - self._want) < 0.004)


# --------------------------------------------------------------------------- diagnostics

def probe_audio(cfg: dict, seconds: float = 4.0):
    """Run CAVA for a few seconds and report what it hears. Returns (frames, peak, error)."""
    if not shutil.which(cfg["cava"]) and not os.path.isfile(cfg["cava"]):
        return 0, 0.0, f"'{cfg['cava']}' not found"
    src = CavaSource(cfg)
    if not src.start():
        return 0, 0.0, src.error
    peak = 0.0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.02)
        if src.proc is not None and src.proc.poll() is not None and not src.frames:
            break
        peak = max(peak, max(src.latest))
    frames = src.frames
    src.stop()
    err = None
    if frames == 0:
        try:
            with open(CAVA_LOG, "r", errors="replace") as fh:
                err = fh.read().strip()[-400:] or "cava produced no output"
        except OSError:
            err = "cava produced no output"
    return frames, peak, err


def _cmd_out(*cmd) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    out = re.sub(r"\x1b\][^\x07]*\x07", "", out)           # terminal title sequences
    out = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out)         # CSI sequences
    return "".join(ch for ch in out if ch.isprintable() or ch == "\n").strip()


def doctor(cfg: dict, seconds: float = 4.0) -> int:
    hard_fail = False

    def row(state: str, label: str, detail: str = "") -> None:
        mark = {"ok": " ok ", "warn": "warn", "fail": "FAIL", "info": "info"}[state]
        print(f"  [{mark}] {label}" + (f"  -  {detail}" if detail else ""))

    print(f"PHOTOPSIA {VERSION} diagnostics\n")
    print("Session")
    sess = os.environ.get("XDG_SESSION_TYPE", "?")
    row("ok" if os.environ.get("WAYLAND_DISPLAY") else "warn", "Wayland display",
        os.environ.get("WAYLAND_DISPLAY") or f"WAYLAND_DISPLAY not set (session type: {sess}); run this inside Hyprland")
    hypr = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    ver = _cmd_out("hyprctl", "version").splitlines()
    row("ok" if hypr else "info", "Hyprland", (ver[0] if ver else "") if hypr else "not detected (any wlroots-style compositor works)")
    gpu = _cmd_out("nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader")
    if gpu:
        row("info", "NVIDIA GPU", gpu.splitlines()[0])

    print("\nPython / GTK")
    row("ok" if sys.version_info >= (3, 8) else "fail", "Python", sys.version.split()[0])
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gsk", "4.0")
        gi.require_version("Graphene", "1.0")
        from gi.repository import Gtk
        v = f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}.{Gtk.get_micro_version()}"
        if (Gtk.get_major_version(), Gtk.get_minor_version()) >= (4, 10):
            row("ok", "GTK 4 (needs >= 4.10)", v)
        else:
            row("fail", "GTK 4 (needs >= 4.10)", v)
            hard_fail = True
    except Exception as exc:  # noqa: BLE001
        row("fail", "python-gobject + GTK 4", str(exc).splitlines()[0])
        hard_fail = True
    try:
        import gi
        gi.require_version("Gtk4LayerShell", "1.0")
        from gi.repository import Gtk4LayerShell  # noqa: F401
        row("ok", "gtk4-layer-shell typelib")
    except Exception as exc:  # noqa: BLE001
        row("fail", "gtk4-layer-shell", f"{str(exc).splitlines()[0]}  (sudo pacman -S gtk4-layer-shell)")
        hard_fail = True
    try:
        import cairo  # noqa: F401
        row("ok", "pycairo (click-through input region)")
    except Exception:  # noqa: BLE001
        row("warn", "pycairo missing", "the overlay would catch mouse clicks (sudo pacman -S python-cairo)")

    print("\nCAVA")
    cava_bin = shutil.which(cfg["cava"]) or (cfg["cava"] if os.path.isfile(cfg["cava"]) else None)
    if cava_bin:
        row("ok", "cava binary", f"{cava_bin} ({_cmd_out(cava_bin, '-v') or 'version unknown'})")
    else:
        row("fail", "cava binary", "not found in PATH (sudo pacman -S cava)")
        hard_fail = True
    base = cfg["cava_base_config"]
    row("ok" if os.path.isfile(base) else "warn", "your CAVA base config",
        f"{base} (read-only)" if os.path.isfile(base) else f"{base} not found; falling back to ~/.config/cava/config or CAVA defaults")
    try:
        path, used = build_cava_config(cfg)
        row("ok", "derived raw-output config", f"{path}  <-  {used or 'CAVA defaults'}")
    except OSError as exc:
        row("fail", "derived raw-output config", str(exc))
        hard_fail = True

    print("\nAudio")
    if cava_bin and not hard_fail:
        sink = _cmd_out("pactl", "get-default-sink")
        if sink:
            row("info", "default output (pactl)", sink)
        print(f"  ...listening for {seconds:.0f}s (play some audio now)")
        frames, peak, err = probe_audio(cfg, seconds)
        if frames == 0:
            row("fail", "CAVA produced no frames", (err or "").replace("\n", " | "))
            hard_fail = True
        elif peak < 0.02:
            row("warn", "CAVA runs but hears silence", f"{frames} frames, peak {peak:.2f}. Play audio, or set [input] source in your CAVA config")
        else:
            row("ok", "audio reaches CAVA", f"{frames} frames, peak level {peak:.2f}")
    else:
        row("info", "audio probe skipped", "fix the failures above first")

    print("\nResult:", "problems found" if hard_fail else "everything needed is in place")
    return 1 if hard_fail else 0


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="photopsia_core")
    ap.add_argument("--doctor", action="store_true")
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--config")
    ap.add_argument("--print-cava-config", action="store_true")
    ap.add_argument("--version", action="store_true")
    args = ap.parse_args(argv)
    if args.version:
        print(f"PHOTOPSIA {VERSION}")
        return 0
    cfg = load_config(args.config)
    if args.print_cava_config:
        path, _ = build_cava_config(cfg)
        with open(path, encoding="utf-8") as fh:
            sys.stdout.write(fh.read())
        return 0
    if args.doctor:
        return doctor(cfg, args.seconds)
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
