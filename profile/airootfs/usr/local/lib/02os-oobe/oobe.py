# SPDX-License-Identifier: GPL-3.0-only
"""Self-contained Porcelain & Luminous Cyan first-boot onboarding (02 Welcome / OOBE).

Intentionally contains zero installation or privilege-elevation code so installed
systems remain completely independent from live-media tooling.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import getpass
import html
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

APP_ID = "xyz.o2os.Welcome"
DEFAULT_ARCHISO_MARKER = Path("/run/archiso")
APPEARANCE_BIN = Path("/usr/local/bin/02os-appearance")
LOGO_PATH = Path("/usr/share/pixmaps/02os-logo.svg")
VALID_THEMES = ("01", "02", "03")

BUTTON_LAYOUT_RIGHT = "appmenu:minimize,maximize,close"
BUTTON_LAYOUT_LEFT = "close,minimize,maximize:"

SCHEMA_INTERFACE = "org.gnome.desktop.interface"
SCHEMA_WM_PREFS = "org.gnome.desktop.wm.preferences"
SCHEMA_MUTTER = "org.gnome.mutter"
SCHEMA_SHELL = "org.gnome.shell"
SCHEMA_POP = "org.gnome.shell.extensions.pop-shell"
SCHEMA_POWER = "org.gnome.settings-daemon.plugins.power"
SCHEMA_SESSION = "org.gnome.desktop.session"
EXT_SNAP_LAYOUTS = "02-snap-layout@02os"

THEME_CARDS: dict[str, dict[str, object]] = {
    "01": {
        "code": "01",
        "subtitle": "Unified edge-to-edge bottom taskbar · Sharp corners",
        "dock_pos": "TASKBAR",
    },
    "02": {
        "code": "02",
        "subtitle": "Translucent top bar + floating pill dock · Round corners",
        "dock_pos": "FLOAT",
    },
    "03": {
        "code": "03",
        "subtitle": "Sleek top bar + full-height left dock rail · Balanced",
        "dock_pos": "LEFT",
    },
}

SHORTCUTS: tuple[tuple[str, str, str], ...] = (
    ("Super + Z", "Snap Layouts", "Pick multi-zone layouts for the focused window"),
    ("Super + Y", "Auto-Tiling", "Toggle keyboard-driven automatic tiling"),
    ("Super + G", "Floating Toggle", "Float or unfloat the focused window while tiling"),
    ("Super + /", "Launcher & Search", "Launch apps, switch windows, and run actions"),
)

INLINE_LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="-340 -300 680 620" width="96" height="88">
  <defs>
    <linearGradient id="ink" gradientUnits="userSpaceOnUse" x1="-280" y1="280" x2="300" y2="-280">
      <stop offset="0" stop-color="#008cf8"/>
      <stop offset="1" stop-color="#00d7fe"/>
    </linearGradient>
    <linearGradient id="zero-ink" gradientUnits="userSpaceOnUse" x1="-110" y1="280" x2="470" y2="-280">
      <stop offset="0" stop-color="#008cf8"/>
      <stop offset="1" stop-color="#00d7fe"/>
    </linearGradient>
  </defs>
  <g fill="none" stroke="url(#ink)" stroke-width="32.19950" stroke-linecap="round" stroke-linejoin="round">
    <g transform="translate(-170 0)"><path id="zero" stroke="url(#zero-ink)" d="M0.6484 -266.1914 C-73.6602 -266.1914 -131.3516 -210.0391 -131.3516 -134.6328 L-131.3516 146.5156 C-131.3516 210.2656 -82.8047 258.7734 -18.8984 258.7734 L20.1914 258.7734 C84.0977 258.7734 132.6484 210.2656 132.6484 146.5156 L132.6484 -134.6328 C132.6484 -210.0391 74.957 -266.1914 0.6484 -266.1914 Z"/></g>
    <path id="two" fill="url(#ink)" stroke="none" d="M-4.1094 -133.4727 C-5.3008 -217.668 66.3789 -283.5312 156.9609 -282.4844 C250.2383 -285.3164 320.3008 -217.1797 318.5039 -129.3789 C319.4336 -81.7344 303.0703 -45.2812 270.8047 -12.5312 L41.5312 227.3477 C36.0586 233.0938 36.3555 238.1719 42.418 242.5781 L300.0469 242.668 C309.043 242.668 316.332 249.6055 316.332 258.1602 C316.332 267.043 309.0977 274.2461 300.1719 274.2461 L-150 274.1406 L-149.9492 242.2344 L-79.5664 247.4297 C-40.3242 253.918 -7.6016 235.0078 10.793 213.125 L248.375 -34.8867 C273.8555 -60.418 287.4141 -90.7891 286.7188 -129.6445 C288.8711 -198.5 232.4844 -253.4727 157.1836 -250.4609 C83.8594 -250.9688 25.7344 -199.2812 27.1172 -132.7148 C27.1172 -124.0898 20.125 -117.1016 11.5039 -117.1016 C2.8789 -117.1016 -4.1094 -124.0898 -4.1094 -133.4727 Z"/>
  </g>
</svg>
"""

OOBE_PORCELAIN_CSS = """
.oobe-window {
  background-color: #F5F8FC;
  background-image: radial-gradient(circle at 50% 0%, rgba(0, 180, 255, 0.12), transparent 56%);
  color: #0F172A;
  font-family: "Inter", sans-serif;
}

.oobe-header {
  background-color: transparent;
  box-shadow: none;
  min-height: 44px;
}

.oobe-footer {
  background-color: #FFFFFF;
  border-top: 1px solid rgba(15, 23, 42, 0.08);
  padding: 13px 26px;
}

.oobe-hero {
  font-size: 32px;
  font-weight: 800;
  letter-spacing: -0.025em;
  color: #0B1220;
}

.oobe-title {
  font-size: 23px;
  font-weight: 700;
  letter-spacing: -0.018em;
  color: #0F172A;
}

.oobe-subtitle {
  font-size: 13.5px;
  color: #475569;
}

.oobe-kicker {
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.06em;
  color: #0284C7;
}

.oobe-accent-btn {
  background-image: linear-gradient(135deg, #008CF8, #00C6FF);
  color: #FFFFFF;
  font-weight: 700;
  border-radius: 10px;
  padding: 9px 20px;
  border: none;
  box-shadow: 0 4px 12px rgba(0, 140, 248, 0.28);
}

.oobe-accent-btn:hover {
  background-image: linear-gradient(135deg, #007CE0, #00B8F0);
  box-shadow: 0 6px 16px rgba(0, 140, 248, 0.36);
}

.oobe-theme-toggle {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background-color: #FFFFFF;
  color: #475569;
  border: 1px solid rgba(15, 23, 42, 0.10);
}

.oobe-preset-card {
  padding: 14px;
  border-radius: 16px;
  border: 1.5px solid rgba(15, 23, 42, 0.09);
  background-color: #FFFFFF;
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.05), 0 1px 2px rgba(15, 23, 42, 0.04);
  transition: border-color 140ms ease, background-color 140ms ease, box-shadow 140ms ease;
}

.oobe-preset-card:hover {
  border-color: rgba(0, 153, 250, 0.55);
}

.oobe-preset-card.selected {
  border: 2px solid #0099FA;
  background-color: #F0F9FF;
  box-shadow: 0 0 0 3px rgba(0, 153, 250, 0.14);
}

.oobe-screen {
  min-width: 176px;
  min-height: 106px;
  border-radius: 10px;
  background-image: linear-gradient(155deg, #1E2534, #0F131C);
  border: 1px solid rgba(15, 23, 42, 0.14);
}

.oobe-topbar {
  min-height: 12px;
  padding: 0 6px;
  background-color: rgba(10, 14, 22, 0.72);
  border-bottom: 1px solid rgba(255, 255, 255, 0.09);
  border-top-left-radius: 9px;
  border-top-right-radius: 9px;
}

.oobe-topbar-pill {
  font-size: 7px;
  font-weight: 800;
  color: #38BDF8;
}

.oobe-win {
  background-color: #262E3D;
  border: 1px solid rgba(56, 189, 248, 0.35);
  margin: 8px 16px 6px 16px;
}

.oobe-win-01 { border-radius: 3px; margin: 10px 14px 8px 14px; }
.oobe-win-02 { border-radius: 8px; }
.oobe-win-03 { border-radius: 6px; margin: 8px 10px 8px 6px; }

.oobe-wintitle {
  min-height: 11px;
  padding: 2px 5px;
  background-color: rgba(255, 255, 255, 0.07);
}

.oobe-dot {
  min-width: 5px;
  min-height: 5px;
  border-radius: 999px;
  background-color: rgba(226, 232, 240, 0.58);
  margin: 0 1px;
}

.oobe-dot-close {
  background-color: #38BDF8;
}

.oobe-taskbar-01 {
  min-height: 14px;
  padding: 2px 7px;
  background-color: rgba(15, 20, 30, 0.92);
  border-top: 1px solid rgba(255, 255, 255, 0.12);
  border-bottom-left-radius: 9px;
  border-bottom-right-radius: 9px;
}

.oobe-tb-app {
  min-width: 7px;
  min-height: 7px;
  border-radius: 2px;
  background-color: rgba(226, 232, 240, 0.55);
}

.oobe-tb-app-active {
  background-color: #00B4FF;
}

.oobe-tb-tray {
  min-width: 14px;
  min-height: 5px;
  border-radius: 999px;
  background-color: rgba(148, 163, 184, 0.55);
}

.oobe-dock-float {
  min-height: 13px;
  padding: 2px 8px;
  border-radius: 999px;
  background-color: rgba(20, 26, 38, 0.88);
  border: 1px solid rgba(56, 189, 248, 0.45);
  margin-bottom: 5px;
}

.oobe-dock-left {
  min-width: 14px;
  padding: 5px 3px;
  background-color: rgba(15, 20, 30, 0.86);
  border-right: 1px solid rgba(255, 255, 255, 0.10);
  border-bottom-left-radius: 9px;
}

.oobe-code {
  font-size: 18px;
  font-weight: 800;
  color: #0B1220;
}

.oobe-card-sub {
  font-size: 11.5px;
  color: #475569;
}

.oobe-badge {
  font-size: 10px;
  font-weight: 800;
  padding: 2px 8px;
  border-radius: 999px;
  background-image: linear-gradient(135deg, #008CF8, #00C6FF);
  color: #FFFFFF;
}

.oobe-swatch-box {
  padding: 4px;
  border-radius: 12px;
  background-color: #EDF3FA;
  border: 1px solid rgba(15, 23, 42, 0.08);
}

.oobe-swatch-btn {
  padding: 7px 14px;
  border-radius: 9px;
  font-size: 12.5px;
  font-weight: 600;
  color: #475569;
  background-color: transparent;
  border: none;
}

.oobe-swatch-btn.selected {
  background-color: #FFFFFF;
  color: #0284C7;
  font-weight: 700;
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.09);
}

.oobe-swatch-dot-dark {
  min-width: 12px;
  min-height: 12px;
  border-radius: 999px;
  background-color: #181C24;
  border: 1px solid rgba(15, 23, 42, 0.25);
}

.oobe-swatch-dot-light {
  min-width: 12px;
  min-height: 12px;
  border-radius: 999px;
  background-color: #FFFFFF;
  border: 1px solid rgba(15, 23, 42, 0.25);
}

.oobe-keycap-card {
  padding: 12px 14px;
  border-radius: 14px;
  background-color: #FFFFFF;
  border: 1px solid rgba(15, 23, 42, 0.08);
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
}

.oobe-keycap {
  font-family: "JetBrains Mono", monospace;
  font-size: 11px;
  font-weight: 700;
  padding: 4px 10px;
  border-radius: 7px;
  background-color: #F0F9FF;
  color: #0369A1;
  border: 1px solid #BAE6FD;
  box-shadow: 0 1px 0 #7DD3FC;
}

.oobe-surface {
  padding: 16px 18px;
  border-radius: 16px;
  background-color: #FFFFFF;
  border: 1px solid rgba(15, 23, 42, 0.08);
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.04), 0 1px 2px rgba(15, 23, 42, 0.03);
}

.oobe-pill-demo {
  padding: 5px 12px;
  border-radius: 999px;
  background-color: #0F172A;
  border: 1px solid rgba(0, 180, 255, 0.45);
  color: #38BDF8;
  font-weight: 800;
  font-size: 12px;
}

.oobe-net-ok {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: #ECFDF5;
  color: #047857;
  border: 1px solid #A7F3D0;
}

.oobe-net-off {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: #FFFBEB;
  color: #B45309;
  border: 1px solid #FDE68A;
}

.oobe-info-pill {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: #F0F9FF;
  color: #0369A1;
  border: 1px solid #BAE6FD;
}
"""

OOBE_OBSIDIAN_CSS = """
.oobe-window.obsidian-dark {
  background-color: #101318;
  background-image: radial-gradient(circle at 50% 0%, rgba(0, 180, 255, 0.11), transparent 56%);
  color: #F1F5F9;
}

.obsidian-dark .oobe-footer {
  background-color: #141820;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}

.obsidian-dark .oobe-hero,
.obsidian-dark .oobe-title,
.obsidian-dark .oobe-code {
  color: #F8FAFC;
}

.obsidian-dark .oobe-subtitle,
.obsidian-dark .oobe-card-sub {
  color: #94A3B8;
}

.obsidian-dark .oobe-theme-toggle {
  background-color: #1E2430;
  color: #E2E8F0;
  border-color: rgba(255, 255, 255, 0.12);
}

.obsidian-dark .oobe-preset-card,
.obsidian-dark .oobe-keycap-card,
.obsidian-dark .oobe-surface {
  background-color: #181C24;
  border-color: rgba(255, 255, 255, 0.09);
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.24);
}

.obsidian-dark .oobe-preset-card.selected {
  background-color: rgba(0, 168, 255, 0.14);
  border-color: #00B4FF;
}

.obsidian-dark .oobe-swatch-box {
  background-color: #141820;
  border-color: rgba(255, 255, 255, 0.09);
}

.obsidian-dark .oobe-swatch-btn {
  color: #94A3B8;
}

.obsidian-dark .oobe-swatch-btn.selected {
  background-color: #232A36;
  color: #38BDF8;
}

.obsidian-dark .oobe-keycap,
.obsidian-dark .oobe-info-pill {
  background-color: rgba(0, 180, 255, 0.14);
  color: #7DD3FC;
  border-color: rgba(0, 180, 255, 0.34);
  box-shadow: none;
}

.obsidian-dark .oobe-net-ok {
  background-color: rgba(16, 185, 129, 0.18);
  color: #6EE7B7;
  border-color: rgba(16, 185, 129, 0.38);
}

.obsidian-dark .oobe-net-off {
  background-color: rgba(245, 158, 11, 0.18);
  color: #FDE68A;
  border-color: rgba(245, 158, 11, 0.38);
}
"""

OOBE_CSS = OOBE_PORCELAIN_CSS + "\n" + OOBE_OBSIDIAN_CSS


def esc(text: str | None) -> str:
    """Escape strings for Pango markup using GLib.markup_escape_text."""
    raw = "" if text is None else str(text)
    try:
        from gi.repository import GLib

        return GLib.markup_escape_text(raw, -1)
    except Exception:
        return html.escape(raw, quote=True)


def resolve_config_dir(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return Path(explicit)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg)
    return Path.home() / ".config"


def marker_path(config_dir: Path | None = None) -> Path:
    return resolve_config_dir(config_dir) / "02os" / "oobe-done"


def should_skip_autostart(
    *,
    config_dir: Path | None = None,
    archiso_marker: Path = DEFAULT_ARCHISO_MARKER,
) -> bool:
    """Return True when `--autostart` must exit immediately without showing onboarding."""
    if archiso_marker.exists():
        return True
    if marker_path(config_dir).is_file():
        return True
    return False


def write_done_marker(config_dir: Path | None = None) -> Path:
    """Atomically write `~/.config/02os/oobe-done` with fsync + rename."""
    dest = marker_path(config_dir)
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "version": "1.0.0",
        },
        indent=2,
    ) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".oobe-done.", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, dest)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return dest


def _greeting_first_name() -> str:
    try:
        from gi.repository import GLib

        real = (GLib.get_real_name() or "").strip()
        if real and real.lower() != "unknown":
            clean = real.split(",")[0].strip()
            if clean:
                return clean.split()[0]
    except Exception:
        pass
    try:
        return getpass.getuser()
    except Exception:
        return "there"


def _run_appearance_cli(*args: str) -> bool:
    exe = str(APPEARANCE_BIN) if APPEARANCE_BIN.is_file() else shutil.which("02os-appearance")
    if not exe:
        return False
    try:
        res = subprocess.run(
            [exe, *args],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=10,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _read_appearance_status() -> dict[str, object]:
    exe = str(APPEARANCE_BIN) if APPEARANCE_BIN.is_file() else shutil.which("02os-appearance")
    if exe:
        try:
            res = subprocess.run(
                [exe, "--status"],
                capture_output=True,
                text=True,
                check=False,
                timeout=6,
            )
            if res.returncode == 0 and res.stdout.strip():
                return json.loads(res.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return {
        "theme": "02",
        "button_side": "right",
        "color_scheme": "prefer-dark",
        "keep_awake_ac": False,
        "keep_awake_battery": False,
    }


def _query_firewall_status() -> tuple[bool, str]:
    try:
        if shutil.which("systemctl"):
            res = subprocess.run(
                ["systemctl", "is-active", "ufw.service"],
                capture_output=True,
                text=True,
                check=False,
                timeout=3,
            )
            if res.returncode == 0 and res.stdout.strip() == "active":
                return True, "Active — blocking unsolicited incoming connections"
    except (OSError, subprocess.SubprocessError):
        pass
    ufw_conf = Path("/etc/ufw/ufw.conf")
    try:
        if ufw_conf.is_file() and "ENABLED=yes" in ufw_conf.read_text(encoding="utf-8", errors="replace"):
            return True, "Enabled — default deny incoming connections"
    except OSError:
        pass
    return False, "Installed (default deny incoming when enabled)"


def _query_wifi_status() -> tuple[bool, str]:
    if not shutil.which("nmcli"):
        return False, "Network status unavailable"
    try:
        gen = subprocess.run(
            ["nmcli", "-t", "-f", "STATE,CONNECTIVITY", "general"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if gen.returncode != 0 or not gen.stdout.strip():
            return False, "Not connected"
        parts = gen.stdout.strip().splitlines()[0].split(":", 1)
        state = parts[0].strip().lower()
        conn = parts[1].strip().lower() if len(parts) > 1 else ""
        online = state.startswith("connected") or conn in ("full", "limited")
        if not online:
            return False, "Not connected — open Wi-Fi settings to join a network"

        act = subprocess.run(
            ["nmcli", "-t", "-f", "NAME,TYPE", "connection", "show", "--active"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if act.returncode == 0:
            for line in act.stdout.splitlines():
                if ":" in line:
                    cname, ctype = line.rsplit(":", 1)
                    if ctype != "loopback" and cname:
                        return True, f"Connected via {cname} ({ctype})"
        return True, "Connected"
    except (OSError, subprocess.SubprocessError):
        return False, "Network status unavailable"


def launch_gui(config_dir: Path | None = None) -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk

    schema_source = Gio.SettingsSchemaSource.get_default()

    def open_schema(schema_id: str):
        if schema_source is None:
            return None
        schema = schema_source.lookup(schema_id, True)
        if schema is None:
            return None
        return Gio.Settings.new_full(schema, None, None)

    def animations_enabled() -> bool:
        try:
            s = Gtk.Settings.get_default()
            if s is not None:
                return bool(s.get_property("gtk-enable-animations"))
        except Exception:
            pass
        return True

    def make_logo(width: int = 96, height: int = 88) -> Gtk.Widget:
        tex = None
        try:
            if LOGO_PATH.is_file():
                tex = Gdk.Texture.new_from_filename(str(LOGO_PATH))
        except Exception:
            tex = None
        if tex is None:
            try:
                tex = Gdk.Texture.new_from_bytes(GLib.Bytes.new(INLINE_LOGO_SVG.encode("utf-8")))
            except Exception:
                tex = None
        if tex is not None:
            pic = Gtk.Picture.new_for_paintable(tex)
            pic.set_size_request(width, height)
            pic.set_content_fit(Gtk.ContentFit.CONTAIN)
            return pic
        area = Gtk.DrawingArea()
        area.set_content_width(width)
        area.set_content_height(height)

        def _draw(_area, cr, w, h):
            cx, cy = w * 0.32, h * 0.5
            rx, ry = w * 0.19, h * 0.36
            cr.set_line_width(max(3.0, min(w, h) * 0.085))
            cr.set_source_rgb(0.0, 0.72, 0.99)
            cr.new_sub_path()
            cr.arc(cx, cy - ry * 0.42, rx, math.pi, 0)
            cr.arc(cx, cy + ry * 0.42, rx, 0, math.pi)
            cr.close_path()
            cr.stroke()
            cr.select_font_face("Inter", 0, 1)
            cr.set_font_size(h * 0.78)
            cr.move_to(w * 0.50, h * 0.80)
            cr.show_text("2")

        area.set_draw_func(_draw)
        return area

    class OobePortalEmblem(Gtk.Overlay):
        """Borderless Cairo concentric cyan ripple rings behind 02 logo or completion check."""

        def __init__(self, logo_size: int = 104, *, check_mode: bool = False) -> None:
            super().__init__()
            self._check_mode = check_mode
            self._phase = 0.0
            self._timer_id = 0
            canvas = int(logo_size * 1.92)
            self.set_halign(Gtk.Align.CENTER)
            self.set_valign(Gtk.Align.CENTER)
            self.set_size_request(canvas, canvas)

            self._rings = Gtk.DrawingArea()
            self._rings.set_content_width(canvas)
            self._rings.set_content_height(canvas)
            self._rings.set_draw_func(self._draw)
            self.set_child(self._rings)

            if not check_mode:
                logo = make_logo(logo_size, int(logo_size * 0.91))
                logo.set_halign(Gtk.Align.CENTER)
                logo.set_valign(Gtk.Align.CENTER)
                self.add_overlay(logo)

            self.connect("map", self._on_map)
            self.connect("unmap", self._on_unmap)

        def _on_map(self, *_args) -> None:
            if self._timer_id == 0 and animations_enabled():
                self._timer_id = GLib.timeout_add(45, self._tick)

        def _on_unmap(self, *_args) -> None:
            if self._timer_id:
                GLib.source_remove(self._timer_id)
                self._timer_id = 0

        def _tick(self) -> bool:
            self._phase = (self._phase + 0.055) % math.tau
            self._rings.queue_draw()
            return True

        def _draw(self, _area, cr, w: int, h: int) -> None:
            import cairo

            cx, cy = w / 2.0, h / 2.0
            max_r = min(w, h) * 0.48
            pulse = math.sin(self._phase) * 0.035

            glow = cairo.RadialGradient(cx, cy, max_r * 0.12, cx, cy, max_r)
            glow.add_color_stop_rgba(0.0, 0.0, 0.72, 1.0, 0.16 + pulse * 0.5)
            glow.add_color_stop_rgba(0.55, 0.0, 0.60, 0.98, 0.07)
            glow.add_color_stop_rgba(1.0, 0.0, 0.60, 0.98, 0.0)
            cr.set_source(glow)
            cr.arc(cx, cy, max_r, 0, math.tau)
            cr.fill()

            for frac, alpha, lw in (
                (0.62 + pulse * 0.4, 0.24, 1.5),
                (0.79 + pulse * 0.7, 0.14, 1.2),
                (0.95 + pulse * 0.5, 0.07, 1.0),
            ):
                cr.set_source_rgba(0.0, 0.64, 0.99, max(0.0, alpha))
                cr.set_line_width(lw)
                cr.arc(cx, cy, max_r * frac, 0, math.tau)
                cr.stroke()

            if self._check_mode:
                badge_r = max_r * 0.44
                grad = cairo.LinearGradient(cx - badge_r, cy - badge_r, cx + badge_r, cy + badge_r)
                grad.add_color_stop_rgb(0.0, 0.0, 0.549, 0.973)
                grad.add_color_stop_rgb(1.0, 0.0, 0.776, 1.0)
                cr.set_source(grad)
                cr.arc(cx, cy, badge_r, 0, math.tau)
                cr.fill()

                cr.set_source_rgb(1.0, 1.0, 1.0)
                cr.set_line_width(max(3.6, badge_r * 0.15))
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.set_line_join(cairo.LINE_JOIN_ROUND)
                cr.move_to(cx - badge_r * 0.36, cy + badge_r * 0.02)
                cr.line_to(cx - badge_r * 0.08, cy + badge_r * 0.30)
                cr.line_to(cx + badge_r * 0.38, cy - badge_r * 0.24)
                cr.stroke()

    class SnapGridPreviewWidget(Gtk.DrawingArea):
        """Clean Cairo 6-zone Snap Layouts illustration."""

        # Each layout is a list of normalized (x, y, w, h) rectangles inside 0..1
        _LAYOUTS: tuple[tuple[tuple[float, float, float, float], ...], ...] = (
            ((0.0, 0.0, 0.48, 1.0), (0.52, 0.0, 0.48, 1.0)),
            ((0.0, 0.0, 0.64, 1.0), (0.68, 0.0, 0.32, 1.0)),
            ((0.0, 0.0, 0.31, 1.0), (0.345, 0.0, 0.31, 1.0), (0.69, 0.0, 0.31, 1.0)),
            ((0.0, 0.0, 0.52, 1.0), (0.56, 0.0, 0.44, 0.47), (0.56, 0.53, 0.44, 0.47)),
            ((0.0, 0.0, 0.48, 0.47), (0.52, 0.0, 0.48, 0.47), (0.0, 0.53, 0.48, 0.47), (0.52, 0.53, 0.48, 0.47)),
            ((0.0, 0.0, 0.23, 1.0), (0.26, 0.0, 0.48, 1.0), (0.77, 0.0, 0.23, 1.0)),
        )

        def __init__(self) -> None:
            super().__init__()
            self._dark = False
            self.set_content_height(104)
            self.set_hexpand(True)
            self.set_draw_func(self._draw)

        def set_dark_mode(self, dark: bool) -> None:
            self._dark = dark
            self.queue_draw()

        @staticmethod
        def _rrect(cr, x: float, y: float, w: float, h: float, r: float) -> None:
            r = min(r, w / 2.0, h / 2.0)
            cr.new_sub_path()
            cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
            cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
            cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
            cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
            cr.close_path()

        def _draw(self, _area, cr, width: int, height: int) -> None:
            if width < 100 or height < 40:
                return
            self._rrect(cr, 1, 1, width - 2, height - 2, 14)
            cr.set_source_rgb(0.094, 0.110, 0.141) if self._dark else cr.set_source_rgb(0.933, 0.957, 0.984)
            cr.fill_preserve()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.09) if self._dark else cr.set_source_rgba(0.06, 0.09, 0.16, 0.08)
            cr.set_line_width(1.0)
            cr.stroke()

            pad = 14.0
            gap = 10.0
            count = len(self._LAYOUTS)
            cell_w = (width - pad * 2 - gap * (count - 1)) / count
            cell_h = height - pad * 2

            for idx, zones in enumerate(self._LAYOUTS):
                cx = pad + idx * (cell_w + gap)
                cy = pad
                self._rrect(cr, cx, cy, cell_w, cell_h, 8)
                cr.set_source_rgb(0.125, 0.149, 0.196) if self._dark else cr.set_source_rgb(1.0, 1.0, 1.0)
                cr.fill_preserve()
                cr.set_source_rgba(0.0, 0.60, 0.98, 0.35 if idx == 0 else 0.14)
                cr.set_line_width(1.4 if idx == 0 else 1.0)
                cr.stroke()

                inner_pad = 6.0
                ix, iy = cx + inner_pad, cy + inner_pad
                iw, ih = cell_w - inner_pad * 2, cell_h - inner_pad * 2
                for z_idx, (zx, zy, zw, zh) in enumerate(zones):
                    self._rrect(cr, ix + zx * iw, iy + zy * ih, zw * iw, zh * ih, 4)
                    if idx == 0 and z_idx == 0:
                        cr.set_source_rgba(0.0, 0.60, 0.98, 0.85)
                    elif self._dark:
                        cr.set_source_rgba(0.58, 0.64, 0.72, 0.30)
                    else:
                        cr.set_source_rgba(0.0, 0.58, 0.96, 0.16)
                    cr.fill()

    class WelcomeWindow(Adw.ApplicationWindow):
        TOTAL_PAGES = 5

        def __init__(self, app: Adw.Application) -> None:
            super().__init__(application=app, title="Welcome to 02_OS")
            self.set_default_size(880, 620)
            self.set_size_request(700, 520)
            self.add_css_class("oobe-window")

            self._config_dir = config_dir
            self._syncing = True
            self._ui_dark = False
            self._s_iface = open_schema(SCHEMA_INTERFACE)
            self._s_wm = open_schema(SCHEMA_WM_PREFS)
            self._s_mutter = open_schema(SCHEMA_MUTTER)
            self._s_shell = open_schema(SCHEMA_SHELL)
            self._s_pop = open_schema(SCHEMA_POP)
            self._s_power = open_schema(SCHEMA_POWER)
            self._s_session = open_schema(SCHEMA_SESSION)

            status = _read_appearance_status()
            self._active_theme = str(status.get("theme") or "02")
            if self._active_theme not in VALID_THEMES:
                self._active_theme = "02"
            self._button_side = "left" if status.get("button_side") == "left" else "right"
            self._is_dark = str(status.get("color_scheme") or "prefer-dark") != "default"
            self._keep_awake = bool(status.get("keep_awake_ac", False))

            self._theme_buttons: dict[str, Gtk.Button] = {}
            self._theme_badges: dict[str, Gtk.Label] = {}
            self._card_titlebars: dict[str, Gtk.Box] = {}
            self._snap_preview: SnapGridPreviewWidget | None = None

            self._toast_overlay = Adw.ToastOverlay()
            self.set_content(self._toast_overlay)

            toolbar = Adw.ToolbarView()
            self._toast_overlay.set_child(toolbar)

            header = Adw.HeaderBar()
            header.add_css_class("oobe-header")
            header.set_show_title(False)

            self._ui_mode_btn = Gtk.Button(icon_name="weather-clear-night-symbolic")
            self._ui_mode_btn.add_css_class("flat")
            self._ui_mode_btn.add_css_class("oobe-theme-toggle")
            self._ui_mode_btn.set_tooltip_text("Toggle Porcelain Light / Obsidian Dark")
            self._ui_mode_btn.connect("clicked", lambda _b: self._toggle_ui_surface())
            header.pack_start(self._ui_mode_btn)

            self._skip_btn = Gtk.Button(label="Skip")
            self._skip_btn.add_css_class("flat")
            self._skip_btn.connect("clicked", lambda _b: self._finish(open_appearance=False))
            header.pack_end(self._skip_btn)
            toolbar.add_top_bar(header)

            self._carousel = Adw.Carousel()
            self._carousel.set_allow_mouse_drag(True)
            self._carousel.set_allow_scroll_wheel(False)
            self._carousel.set_vexpand(True)
            self._carousel.set_hexpand(True)
            self._carousel.connect("page-changed", self._on_page_changed)
            toolbar.set_content(self._carousel)

            self._carousel.append(self._build_step_welcome())
            self._carousel.append(self._build_step_theme())
            self._carousel.append(self._build_step_layouts())
            self._carousel.append(self._build_step_privacy_network())
            self._carousel.append(self._build_step_ready())

            # Bottom navigation bar with carousel indicator dots
            footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            footer.add_css_class("oobe-footer")

            self._back_btn = Gtk.Button(label="← Back")
            self._back_btn.connect("clicked", self._on_back)

            dots = Adw.CarouselIndicatorDots(carousel=self._carousel)
            dots.set_hexpand(True)
            dots.set_halign(Gtk.Align.CENTER)

            self._next_btn = Gtk.Button(label="Get Started →")
            self._next_btn.add_css_class("oobe-accent-btn")
            self._next_btn.connect("clicked", self._on_next)

            footer.append(self._back_btn)
            footer.append(dots)
            footer.append(self._next_btn)
            toolbar.add_bottom_bar(footer)

            self._sync_theme_cards()
            self._sync_style_swatches()
            self._refresh_wifi()
            self._syncing = False
            self._on_page_changed(self._carousel, 0)

        def _toggle_ui_surface(self) -> None:
            self._ui_dark = not self._ui_dark
            mgr = Adw.StyleManager.get_default()
            if self._ui_dark:
                mgr.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
                self.add_css_class("obsidian-dark")
                self._ui_mode_btn.set_icon_name("weather-clear-symbolic")
            else:
                mgr.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
                self.remove_css_class("obsidian-dark")
                self._ui_mode_btn.set_icon_name("weather-clear-night-symbolic")
            if self._snap_preview is not None:
                self._snap_preview.set_dark_mode(self._ui_dark)

        def _wrap_page(self, child: Gtk.Widget, max_width: int = 740) -> Gtk.ScrolledWindow:
            clamp = Adw.Clamp(maximum_size=max_width, tightening_threshold=520)
            clamp.set_margin_top(12)
            clamp.set_margin_bottom(22)
            clamp.set_margin_start(28)
            clamp.set_margin_end(28)
            clamp.set_child(child)
            sc = Gtk.ScrolledWindow()
            sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sc.set_hexpand(True)
            sc.set_vexpand(True)
            sc.set_child(clamp)
            return sc

        def _toast(self, text: str) -> None:
            t = Adw.Toast.new(text)
            t.set_timeout(2)
            self._toast_overlay.add_toast(t)

        # Step 1: Welcome Hero
        def _build_step_welcome(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
            col.set_halign(Gtk.Align.CENTER)
            col.set_valign(Gtk.Align.CENTER)
            col.set_vexpand(True)

            emblem = OobePortalEmblem(logo_size=104)
            col.append(emblem)

            who = _greeting_first_name()
            h1 = Gtk.Label(label=f"Welcome, {who}")
            h1.add_css_class("oobe-hero")
            h1.set_wrap(True)
            h1.set_justify(Gtk.Justification.CENTER)
            col.append(h1)

            sub = Gtk.Label(
                label="Take a minute to choose your desktop layout, window flow, and privacy overview. Everything can be adjusted anytime in 02 Appearance.",
                wrap=True,
                justify=Gtk.Justification.CENTER,
            )
            sub.set_max_width_chars(56)
            sub.add_css_class("oobe-subtitle")
            col.append(sub)

            return self._wrap_page(col, max_width=640)

        # Step 2: Choose Your Theme (01, 02, 03) + Color Style + Window Buttons
        def _build_step_theme(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
            col.set_valign(Gtk.Align.CENTER)

            head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            k = Gtk.Label(label="STEP 1 OF 4 · APPEARANCE", xalign=0)
            k.add_css_class("oobe-kicker")
            t = Gtk.Label(label="Choose Your Theme", xalign=0)
            t.add_css_class("oobe-title")
            s = Gtk.Label(
                label="Pick layout 01, 02, or 03 — your live desktop updates immediately behind this window.",
                xalign=0,
                wrap=True,
            )
            s.add_css_class("oobe-subtitle")
            head.append(k)
            head.append(t)
            head.append(s)
            col.append(head)

            cards_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            cards_row.set_homogeneous(True)
            for code in VALID_THEMES:
                card = self._build_theme_card(code)
                self._theme_buttons[code] = card
                cards_row.append(card)
            col.append(cards_row)

            # Swatch controls card: Desktop Color Style + Window Buttons Right/Left
            ctrl_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            ctrl_card.add_css_class("oobe-surface")
            ctrl_card.set_homogeneous(True)

            # Desktop Color Scheme swatches
            scheme_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            sc_lbl = Gtk.Label(label="Desktop Color Style", xalign=0)
            sc_lbl.add_css_class("heading")
            sc_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            sc_box.add_css_class("oobe-swatch-box")
            sc_box.set_homogeneous(True)

            self._dark_swatch_btn = self._make_swatch_button("Dark", "oobe-swatch-dot-dark", lambda: self._set_desktop_scheme(True))
            self._light_swatch_btn = self._make_swatch_button("Light", "oobe-swatch-dot-light", lambda: self._set_desktop_scheme(False))
            sc_box.append(self._dark_swatch_btn)
            sc_box.append(self._light_swatch_btn)
            scheme_col.append(sc_lbl)
            scheme_col.append(sc_box)

            # Window Buttons segmented control
            btn_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            bt_lbl = Gtk.Label(label="Window Buttons", xalign=0)
            bt_lbl.add_css_class("heading")
            bt_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            bt_box.add_css_class("oobe-swatch-box")
            bt_box.set_homogeneous(True)

            self._btn_right_seg = Gtk.Button(label="Right (Default)")
            self._btn_right_seg.add_css_class("flat")
            self._btn_right_seg.add_css_class("oobe-swatch-btn")
            self._btn_right_seg.connect("clicked", lambda _b: self._set_button_side("right"))

            self._btn_left_seg = Gtk.Button(label="Left")
            self._btn_left_seg.add_css_class("flat")
            self._btn_left_seg.add_css_class("oobe-swatch-btn")
            self._btn_left_seg.connect("clicked", lambda _b: self._set_button_side("left"))

            bt_box.append(self._btn_right_seg)
            bt_box.append(self._btn_left_seg)
            btn_col.append(bt_lbl)
            btn_col.append(bt_box)

            ctrl_card.append(scheme_col)
            ctrl_card.append(btn_col)
            col.append(ctrl_card)

            return self._wrap_page(col, max_width=760)

        @staticmethod
        def _make_swatch_button(label: str, dot_css: str, on_click) -> Gtk.Button:
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("oobe-swatch-btn")
            btn.connect("clicked", lambda _b: on_click())
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            row.set_halign(Gtk.Align.CENTER)
            dot = Gtk.Box()
            dot.add_css_class(dot_css)
            dot.set_valign(Gtk.Align.CENTER)
            row.append(dot)
            row.append(Gtk.Label(label=label))
            btn.set_child(row)
            return btn

        def _build_theme_card(self, code: str) -> Gtk.Button:
            meta = THEME_CARDS[code]
            dock_pos = str(meta["dock_pos"])
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("oobe-preset-card")
            btn.connect("clicked", lambda _b, c=code: self._on_select_theme(c))

            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
            btn.set_child(col)

            screen = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            screen.add_css_class("oobe-screen")

            # 01 uses a unified bottom taskbar with NO top bar; 02 & 03 show sleek translucent top bar!
            if dock_pos != "TASKBAR":
                topbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                topbar.add_css_class("oobe-topbar")
                sp = Gtk.Box()
                sp.set_hexpand(True)
                pill = Gtk.Label(label="02 •")
                pill.add_css_class("oobe-topbar-pill")
                pill.set_valign(Gtk.Align.CENTER)
                topbar.append(sp)
                topbar.append(pill)
                screen.append(topbar)

            is_left = dock_pos == "LEFT"
            body = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL if is_left else Gtk.Orientation.VERTICAL
            )
            body.set_vexpand(True)
            screen.append(body)

            if is_left:
                ldock = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                ldock.add_css_class("oobe-dock-left")
                for i in range(4):
                    a = Gtk.Box()
                    a.add_css_class("oobe-tb-app")
                    if i == 0:
                        a.add_css_class("oobe-tb-app-active")
                    ldock.append(a)
                body.append(ldock)

            win = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            win.add_css_class("oobe-win")
            win.add_css_class(f"oobe-win-{code}")
            win.set_vexpand(True)
            win.set_hexpand(True)
            tbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
            tbar.add_css_class("oobe-wintitle")
            self._card_titlebars[code] = tbar
            win.append(tbar)
            body.append(win)

            if dock_pos == "TASKBAR":
                tbar_bot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                tbar_bot.add_css_class("oobe-taskbar-01")
                left_sp = Gtk.Box()
                left_sp.set_hexpand(True)
                tbar_bot.append(left_sp)
                for i in range(4):
                    a = Gtk.Box()
                    a.add_css_class("oobe-tb-app")
                    if i == 1:
                        a.add_css_class("oobe-tb-app-active")
                    a.set_valign(Gtk.Align.CENTER)
                    tbar_bot.append(a)
                right_sp = Gtk.Box()
                right_sp.set_hexpand(True)
                tbar_bot.append(right_sp)
                tray = Gtk.Box()
                tray.add_css_class("oobe-tb-tray")
                tray.set_valign(Gtk.Align.CENTER)
                tbar_bot.append(tray)
                body.append(tbar_bot)
            elif dock_pos == "FLOAT":
                fdock = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
                fdock.set_halign(Gtk.Align.CENTER)
                fdock.add_css_class("oobe-dock-float")
                for i in range(4):
                    a = Gtk.Box()
                    a.add_css_class("oobe-tb-app")
                    if i == 1:
                        a.add_css_class("oobe-tb-app-active")
                    a.set_valign(Gtk.Align.CENTER)
                    fdock.append(a)
                body.append(fdock)

            col.append(screen)

            head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            lbl = Gtk.Label(label=code, xalign=0)
            lbl.add_css_class("oobe-code")
            lbl.set_hexpand(True)
            badge = Gtk.Label(label="Active")
            badge.add_css_class("oobe-badge")
            badge.set_visible(False)
            self._theme_badges[code] = badge
            head.append(lbl)
            head.append(badge)
            col.append(head)

            sub = Gtk.Label(label=str(meta["subtitle"]), xalign=0, wrap=True)
            sub.add_css_class("oobe-card-sub")
            col.append(sub)
            return btn

        def _sync_theme_cards(self) -> None:
            for code, btn in self._theme_buttons.items():
                sel = code == self._active_theme
                if sel:
                    btn.add_css_class("selected")
                else:
                    btn.remove_css_class("selected")
                self._theme_badges[code].set_visible(sel)
            for tbar in self._card_titlebars.values():
                while (ch := tbar.get_first_child()) is not None:
                    tbar.remove(ch)
                if self._button_side == "right":
                    sp = Gtk.Box()
                    sp.set_hexpand(True)
                    tbar.append(sp)
                    order = (False, False, True)
                else:
                    order = (True, False, False)
                for is_close in order:
                    d = Gtk.Box()
                    d.add_css_class("oobe-dot")
                    if is_close:
                        d.add_css_class("oobe-dot-close")
                    d.set_valign(Gtk.Align.CENTER)
                    tbar.append(d)

        def _sync_style_swatches(self) -> None:
            if self._is_dark:
                self._dark_swatch_btn.add_css_class("selected")
                self._light_swatch_btn.remove_css_class("selected")
            else:
                self._light_swatch_btn.add_css_class("selected")
                self._dark_swatch_btn.remove_css_class("selected")

            if self._button_side == "right":
                self._btn_right_seg.add_css_class("selected")
                self._btn_left_seg.remove_css_class("selected")
            else:
                self._btn_left_seg.add_css_class("selected")
                self._btn_right_seg.remove_css_class("selected")

        def _on_select_theme(self, code: str) -> None:
            self._active_theme = code
            self._sync_theme_cards()
            _run_appearance_cli("--apply", code, "--button-side", self._button_side)
            self._toast(f"Applied theme {code}.")

        def _set_desktop_scheme(self, dark: bool) -> None:
            self._is_dark = dark
            self._sync_style_swatches()
            if self._s_iface is not None:
                self._s_iface.set_string("color-scheme", "prefer-dark" if dark else "default")
                self._s_iface.set_string("gtk-theme", "adw-gtk3-dark" if dark else "adw-gtk3")
            self._toast("Switched desktop to dark style." if dark else "Switched desktop to light style.")

        def _set_button_side(self, side: str) -> None:
            self._button_side = side
            self._sync_theme_cards()
            self._sync_style_swatches()
            if not _run_appearance_cli("--buttons", side) and self._s_wm is not None:
                layout = BUTTON_LAYOUT_RIGHT if side == "right" else BUTTON_LAYOUT_LEFT
                self._s_wm.set_string("button-layout", layout)
            self._toast(f"Window buttons moved to the {side}.")

        # Step 3: Window Mastery (Snap Layouts & Auto-Tiling)
        def _build_step_layouts(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            col.set_valign(Gtk.Align.CENTER)

            head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            k = Gtk.Label(label="STEP 2 OF 4 · WINDOW MASTERY", xalign=0)
            k.add_css_class("oobe-kicker")
            t = Gtk.Label(label="Snap Layouts & Auto-Tiling", xalign=0)
            t.add_css_class("oobe-title")
            s = Gtk.Label(
                label="Drag windows to the top-center trigger zone for 6 multi-zone Snap Layouts, or tile automatically with the keyboard.",
                xalign=0,
                wrap=True,
            )
            s.add_css_class("oobe-subtitle")
            head.append(k)
            head.append(t)
            head.append(s)
            col.append(head)

            self._snap_preview = SnapGridPreviewWidget()
            col.append(self._snap_preview)

            snap_active = True
            if self._s_shell is not None:
                enabled = list(self._s_shell.get_strv("enabled-extensions"))
                if EXT_SNAP_LAYOUTS in enabled:
                    snap_active = True
                elif self._s_mutter is not None:
                    snap_active = self._s_mutter.get_boolean("edge-tiling")

            tile_active = False
            if self._s_pop is not None:
                tile_active = self._s_pop.get_boolean("tile-by-default")

            toggles = Adw.PreferencesGroup()
            self._snap_row = Adw.SwitchRow(
                title=esc("Snap Layouts & Edge Snapping"),
                subtitle=esc("Enable multi-zone top-edge snap picker (02-snap-layout@02os) and edge tiling"),
                active=snap_active,
            )
            self._snap_row.connect("notify::active", self._on_snap_toggled)
            toggles.add(self._snap_row)

            self._tile_row = Adw.SwitchRow(
                title=esc("Auto-Tiling (Super+Y)"),
                subtitle=esc("Automatically tile open windows cleanly across your workspace"),
                active=tile_active,
            )
            self._tile_row.connect("notify::active", self._on_tile_toggled)
            toggles.add(self._tile_row)
            col.append(toggles)

            # 2x2 physical keycap cards
            key_grid = Gtk.Grid(column_spacing=10, row_spacing=10)
            key_grid.set_column_homogeneous(True)
            for idx, (combo, label, desc) in enumerate(SHORTCUTS):
                card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
                card.add_css_class("oobe-keycap-card")
                txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                txt.set_hexpand(True)
                lt = Gtk.Label(label=label, xalign=0)
                lt.add_css_class("heading")
                ld = Gtk.Label(label=desc, xalign=0, wrap=True)
                ld.add_css_class("oobe-card-sub")
                txt.append(lt)
                txt.append(ld)
                cap = Gtk.Label(label=combo)
                cap.add_css_class("oobe-keycap")
                cap.set_valign(Gtk.Align.CENTER)
                card.append(txt)
                card.append(cap)
                key_grid.attach(card, idx % 2, idx // 2, 1, 1)
            col.append(key_grid)

            return self._wrap_page(col, max_width=760)

        def _on_snap_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
            if self._syncing:
                return
            enabled = row.get_active()
            if self._s_mutter is not None:
                self._s_mutter.set_boolean("edge-tiling", enabled)
            if shutil.which("gnome-extensions"):
                subprocess.run(
                    ["gnome-extensions", "enable" if enabled else "disable", EXT_SNAP_LAYOUTS],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                    timeout=5,
                )

        def _on_tile_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
            if self._syncing:
                return
            if self._s_pop is not None:
                self._s_pop.set_boolean("tile-by-default", row.get_active())

        # Step 4: Private & Protected by Default (Security + Local Agent + Wi-Fi + Power)
        def _build_step_privacy_network(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15)
            col.set_valign(Gtk.Align.CENTER)

            head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            k = Gtk.Label(label="STEP 3 OF 4 · PRIVACY & CONNECTIVITY", xalign=0)
            k.add_css_class("oobe-kicker")
            t = Gtk.Label(label="Private & Protected by Default", xalign=0)
            t.add_css_class("oobe-title")
            s = Gtk.Label(
                label="02_OS keeps your firewall active, runs your local 02 agent strictly on-device, and sends zero telemetry.",
                xalign=0,
                wrap=True,
            )
            s.add_css_class("oobe-subtitle")
            head.append(k)
            head.append(t)
            head.append(s)
            col.append(head)

            sec_grp = Adw.PreferencesGroup(title=esc("System Protection & Network"))

            # Row 1: Firewall (UFW)
            fw_ok, fw_detail = _query_firewall_status()
            fw_row = Adw.ActionRow(
                title=esc("Firewall (UFW)"),
                subtitle=esc(fw_detail),
            )
            fw_row.set_activatable(False)
            fw_row.add_prefix(Gtk.Image.new_from_icon_name("security-high-symbolic"))
            fw_badge = Gtk.Label(label="Active" if fw_ok else "Ready")
            fw_badge.add_css_class("oobe-net-ok" if fw_ok else "oobe-info-pill")
            fw_badge.set_valign(Gtk.Align.CENTER)
            fw_row.add_suffix(fw_badge)
            sec_grp.add(fw_row)

            # Row 2: 02 Agent & Local Dashboard
            ag_row = Adw.ActionRow(
                title=esc("02 Agent & Local Dashboard"),
                subtitle=esc("Runs 100% locally on your machine — click 02 • in the top bar or run '02 dashboard' (127.0.0.1:8732)"),
            )
            ag_row.set_activatable(False)
            ag_row.add_prefix(Gtk.Image.new_from_icon_name("system-run-symbolic"))
            pill_demo = Gtk.Label(label="02 •")
            pill_demo.add_css_class("oobe-pill-demo")
            pill_demo.set_valign(Gtk.Align.CENTER)
            ag_row.add_suffix(pill_demo)
            sec_grp.add(ag_row)

            # Row 3: Wi-Fi / Network
            self._wifi_row = Adw.ActionRow(
                title=esc("Wi-Fi & Network"),
                subtitle=esc("Checking network status..."),
            )
            self._wifi_row.add_prefix(Gtk.Image.new_from_icon_name("network-wireless-symbolic"))
            self._wifi_badge = Gtk.Label(label="Checking")
            self._wifi_badge.set_valign(Gtk.Align.CENTER)
            self._wifi_row.add_suffix(self._wifi_badge)

            ref_btn = Gtk.Button(icon_name="view-refresh-symbolic")
            ref_btn.add_css_class("flat")
            ref_btn.set_valign(Gtk.Align.CENTER)
            ref_btn.set_tooltip_text("Refresh connection status")
            ref_btn.connect("clicked", lambda _b: self._refresh_wifi())
            self._wifi_row.add_suffix(ref_btn)

            wifi_btn = Gtk.Button(label="Wi-Fi Settings")
            wifi_btn.set_valign(Gtk.Align.CENTER)
            wifi_btn.connect("clicked", self._on_open_wifi)
            self._wifi_row.add_suffix(wifi_btn)
            sec_grp.add(self._wifi_row)
            col.append(sec_grp)

            pwr_grp = Adw.PreferencesGroup(title=esc("Power Behavior"))
            self._awake_row = Adw.SwitchRow(
                title=esc("Don't Sleep (Keep Awake)"),
                subtitle=esc("Disable automatic suspend and screen blanking while idle"),
                active=self._keep_awake,
            )
            self._awake_row.connect("notify::active", self._on_keep_awake_toggled)
            pwr_grp.add(self._awake_row)
            col.append(pwr_grp)

            return self._wrap_page(col, max_width=740)

        def _refresh_wifi(self) -> None:
            online, detail = _query_wifi_status()
            self._wifi_row.set_subtitle(esc(detail))
            self._wifi_badge.remove_css_class("oobe-net-ok")
            self._wifi_badge.remove_css_class("oobe-net-off")
            if online:
                self._wifi_badge.set_label("Online")
                self._wifi_badge.add_css_class("oobe-net-ok")
            else:
                self._wifi_badge.set_label("Offline")
                self._wifi_badge.add_css_class("oobe-net-off")

        @staticmethod
        def _on_open_wifi(_btn) -> None:
            if shutil.which("gnome-control-center"):
                try:
                    subprocess.Popen(
                        ["gnome-control-center", "wifi"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                except OSError:
                    pass

        def _on_keep_awake_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
            if self._syncing:
                return
            keep = row.get_active()
            if not _run_appearance_cli("--keep-awake", "on" if keep else "off"):
                if self._s_power is not None:
                    mode = "nothing" if keep else "suspend"
                    self._s_power.set_string("sleep-inactive-ac-type", mode)
                    self._s_power.set_string("sleep-inactive-battery-type", mode)
                if self._s_session is not None:
                    self._s_session.set_uint("idle-delay", 0 if keep else 300)
            self._toast("Keep Awake enabled." if keep else "Automatic sleep restored.")

        # Step 5: You're All Set
        def _build_step_ready(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
            col.set_halign(Gtk.Align.CENTER)
            col.set_valign(Gtk.Align.CENTER)
            col.set_vexpand(True)

            emblem = OobePortalEmblem(logo_size=88, check_mode=True)
            col.append(emblem)

            h1 = Gtk.Label(label="You're All Set")
            h1.add_css_class("oobe-hero")
            col.append(h1)

            sub = Gtk.Label(
                label="Your layout, window controls, and protection defaults are live right now. Enjoy a clean, fast 02_OS session.",
                wrap=True,
                justify=Gtk.Justification.CENTER,
            )
            sub.set_max_width_chars(54)
            sub.add_css_class("oobe-subtitle")
            col.append(sub)

            btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            btns.set_halign(Gtk.Align.CENTER)
            btns.set_margin_top(6)
            app_btn = Gtk.Button(label="Open 02 Appearance")
            app_btn.connect("clicked", lambda _b: self._finish(open_appearance=True))
            start_btn = Gtk.Button(label="Start Using 02_OS")
            start_btn.add_css_class("oobe-accent-btn")
            start_btn.connect("clicked", lambda _b: self._finish(open_appearance=False))
            btns.append(app_btn)
            btns.append(start_btn)
            col.append(btns)

            return self._wrap_page(col, max_width=640)

        def _on_page_changed(self, _carousel: Adw.Carousel, index: int) -> None:
            self._back_btn.set_visible(index > 0)
            is_last = index >= self.TOTAL_PAGES - 1
            self._skip_btn.set_visible(not is_last)
            if index == 0:
                self._next_btn.set_label("Get Started →")
            elif is_last:
                self._next_btn.set_label("Start Using 02_OS")
            else:
                self._next_btn.set_label("Continue →")

        def _on_back(self, _btn) -> None:
            idx = max(0, int(round(self._carousel.get_position())) - 1)
            self._carousel.scroll_to(self._carousel.get_nth_page(idx), True)

        def _on_next(self, _btn) -> None:
            idx = int(round(self._carousel.get_position()))
            if idx >= self.TOTAL_PAGES - 1:
                self._finish(open_appearance=False)
                return
            self._carousel.scroll_to(self._carousel.get_nth_page(idx + 1), True)

        def _finish(self, open_appearance: bool = False) -> None:
            write_done_marker(self._config_dir)
            if open_appearance:
                exe = str(APPEARANCE_BIN) if APPEARANCE_BIN.is_file() else shutil.which("02os-appearance")
                if exe:
                    try:
                        subprocess.Popen(
                            [exe],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            start_new_session=True,
                        )
                    except OSError:
                        pass
            self.close()

    class WelcomeApplication(Adw.Application):
        def __init__(self) -> None:
            super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
            self._win: WelcomeWindow | None = None

        def do_startup(self) -> None:
            Adw.Application.do_startup(self)
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            provider = Gtk.CssProvider()
            provider.load_from_string(OOBE_CSS)
            display = Gdk.Display.get_default()
            if display is not None:
                Gtk.StyleContext.add_provider_for_display(
                    display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
                )

        def do_activate(self) -> None:
            if self._win is None:
                self._win = WelcomeWindow(self)
            self._win.present()

    app = WelcomeApplication()
    return app.run(None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="02os-oobe",
        description="02 Welcome — first-boot desktop onboarding for 02_OS.",
    )
    parser.add_argument(
        "--autostart",
        action="store_true",
        help="Exit 0 immediately if /run/archiso exists or ~/.config/02os/oobe-done is present.",
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=None,
        help="Override XDG user config directory.",
    )
    parser.add_argument(
        "--archiso-marker",
        type=Path,
        default=DEFAULT_ARCHISO_MARKER,
        help=argparse.SUPPRESS,
    )
    args = parser.parse_args(argv)

    if args.autostart and should_skip_autostart(
        config_dir=args.config_dir,
        archiso_marker=args.archiso_marker,
    ):
        return 0

    return launch_gui(config_dir=args.config_dir)


if __name__ == "__main__":
    sys.exit(main())
