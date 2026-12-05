# SPDX-License-Identifier: GPL-3.0-only
"""Self-contained first-boot onboarding (02 Welcome / OOBE) for installed 02_OS targets.

Intentionally contains zero installer or root-privilege code so installed systems
never need the live ISO setup package.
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
EXT_SNAP_LAYOUTS = "02-snap-layouts@02os"

THEME_CARDS: dict[str, dict[str, object]] = {
    "01": {
        "code": "01",
        "subtitle": "Fixed bottom dock · 48 px · Sharp corners",
        "dock_pos": "BOTTOM",
        "dock_float": False,
    },
    "02": {
        "code": "02",
        "subtitle": "Floating auto-hide dock · 56 px · Round corners",
        "dock_pos": "BOTTOM",
        "dock_float": True,
    },
    "03": {
        "code": "03",
        "subtitle": "Full-height left dock · 40 px · Balanced corners",
        "dock_pos": "LEFT",
        "dock_float": False,
    },
}

SHORTCUTS: tuple[tuple[str, str, str], ...] = (
    ("Super + Z", "Snap Layouts", "Open the zone layout picker for the focused window"),
    ("Super + Y", "Auto-Tiling", "Toggle automatic keyboard-driven window tiling"),
    ("Super + G", "Floating Toggle", "Float or unfloat the focused window while tiling"),
    ("Super + /", "Launcher & Search", "Launch apps, switch windows, and run quick actions"),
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

OOBE_CSS = """
.oobe-window {
  background-color: #0b0f17;
  background-image: radial-gradient(circle at 50% 0%, alpha(#0ea5e9, 0.16), transparent 60%);
  color: #e2e8f0;
  font-family: "Inter", sans-serif;
}

.oobe-header {
  background-color: transparent;
  box-shadow: none;
}

.oobe-footer {
  background-color: alpha(#0f1520, 0.92);
  border-top: 1px solid alpha(#ffffff, 0.08);
  padding: 12px 24px;
}

.oobe-halo {
  padding: 22px 28px;
  border-radius: 30px;
  background-image: radial-gradient(circle at 50% 50%, alpha(#38bdf8, 0.24), alpha(#0ea5e9, 0.04) 68%, transparent 100%);
  border: 1px solid alpha(#38bdf8, 0.24);
}

.oobe-hero {
  font-size: 30px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: #f8fafc;
}

.oobe-title {
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.015em;
  color: #f8fafc;
}

.oobe-subtitle {
  font-size: 13px;
  color: alpha(#cbd5e1, 0.82);
}

.oobe-accent-btn {
  background-image: linear-gradient(180deg, #0ea5e9, #0284c7);
  color: #ffffff;
  font-weight: 700;
  border-radius: 10px;
  padding: 8px 18px;
}

.oobe-accent-btn:hover {
  background-image: linear-gradient(180deg, #38bdf8, #0ea5e9);
}

.oobe-preset-card {
  padding: 12px;
  border-radius: 14px;
  border: 2px solid alpha(#94a3b8, 0.24);
  background-color: alpha(#141c2b, 0.92);
  transition: border-color 140ms ease, background-color 140ms ease;
}

.oobe-preset-card:hover {
  border-color: alpha(#38bdf8, 0.65);
}

.oobe-preset-card.selected {
  border-color: #0ea5e9;
  background-color: alpha(#0ea5e9, 0.14);
}

.oobe-screen {
  min-width: 148px;
  min-height: 88px;
  border-radius: 8px;
  background-image: linear-gradient(155deg, #161b26, #0d1118);
  border: 1px solid alpha(#ffffff, 0.12);
}

.oobe-topbar {
  min-height: 9px;
  background-color: alpha(#000000, 0.55);
  border-bottom: 1px solid alpha(#ffffff, 0.08);
  border-top-left-radius: 7px;
  border-top-right-radius: 7px;
}

.oobe-win {
  background-color: #232a36;
  border: 1px solid alpha(#38bdf8, 0.35);
  margin: 7px 14px 5px 14px;
}

.oobe-win-01 { border-radius: 2px; }
.oobe-win-02 { border-radius: 8px; }
.oobe-win-03 { border-radius: 5px; margin: 7px 10px 7px 6px; }

.oobe-wintitle {
  min-height: 11px;
  padding: 2px 4px;
  background-color: alpha(#ffffff, 0.06);
}

.oobe-dot {
  min-width: 5px;
  min-height: 5px;
  border-radius: 999px;
  background-color: alpha(#e2e8f0, 0.55);
  margin: 0 1px;
}

.oobe-dot-close {
  background-color: #38bdf8;
}

.oobe-dock-bottom {
  min-height: 10px;
  min-width: 82px;
  border-radius: 4px;
  background-color: alpha(#ffffff, 0.22);
  margin-bottom: 2px;
}

.oobe-dock-float {
  min-height: 11px;
  min-width: 70px;
  border-radius: 999px;
  background-color: alpha(#38bdf8, 0.35);
  border: 1px solid alpha(#38bdf8, 0.55);
  margin-bottom: 4px;
}

.oobe-dock-left {
  min-width: 11px;
  background-color: alpha(#ffffff, 0.22);
  border-bottom-left-radius: 7px;
}

.oobe-code {
  font-size: 18px;
  font-weight: 800;
  color: #f8fafc;
}

.oobe-card-sub {
  font-size: 11px;
  color: alpha(#cbd5e1, 0.74);
}

.oobe-badge {
  font-size: 10px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  background-color: alpha(#0ea5e9, 0.22);
  color: #38bdf8;
}

.oobe-keycap {
  font-family: "JetBrains Mono", monospace;
  font-size: 11px;
  font-weight: 700;
  padding: 4px 10px;
  border-radius: 7px;
  background-color: alpha(#38bdf8, 0.14);
  color: #7dd3fc;
  border: 1px solid alpha(#38bdf8, 0.32);
}

.oobe-pill-demo {
  padding: 6px 14px;
  border-radius: 999px;
  background-color: alpha(#0b1220, 0.92);
  border: 1px solid alpha(#38bdf8, 0.45);
  color: #38bdf8;
  font-weight: 800;
  font-size: 13px;
}

.oobe-surface {
  padding: 16px 18px;
  border-radius: 14px;
  background-color: alpha(#131b29, 0.92);
  border: 1px solid alpha(#ffffff, 0.08);
}

.oobe-ready-badge {
  min-width: 78px;
  min-height: 78px;
  border-radius: 999px;
  background-image: linear-gradient(145deg, alpha(#0ea5e9, 0.28), alpha(#38bdf8, 0.12));
  border: 2px solid #38bdf8;
  color: #38bdf8;
}

.oobe-net-ok {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: alpha(#10b981, 0.16);
  color: #34d399;
  border: 1px solid alpha(#10b981, 0.36);
}

.oobe-net-off {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: alpha(#f59e0b, 0.16);
  color: #fbbf24;
  border: 1px solid alpha(#f59e0b, 0.36);
}
"""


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


def _greeting_name() -> str:
    try:
        from gi.repository import GLib

        real = (GLib.get_real_name() or "").strip()
        if real and real.lower() != "unknown":
            return real.split(",")[0].strip() or real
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

    def make_logo(width: int = 88, height: int = 80) -> Gtk.Widget:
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

    class WelcomeWindow(Adw.ApplicationWindow):
        TOTAL_PAGES = 5

        def __init__(self, app: Adw.Application) -> None:
            super().__init__(application=app, title="Welcome to 02_OS")
            self.set_default_size(760, 620)
            self.set_size_request(560, 480)
            self.add_css_class("oobe-window")

            self._config_dir = config_dir
            self._syncing = True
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

            self._toast_overlay = Adw.ToastOverlay()
            self.set_content(self._toast_overlay)

            toolbar = Adw.ToolbarView()
            self._toast_overlay.set_child(toolbar)

            header = Adw.HeaderBar()
            header.add_css_class("oobe-header")
            self._skip_btn = Gtk.Button(label="Skip Setup")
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
            self._carousel.append(self._build_step_network_power())
            self._carousel.append(self._build_step_ready())

            # Bottom navigation bar with carousel indicator dots
            footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            footer.add_css_class("oobe-footer")

            self._back_btn = Gtk.Button(label="Back")
            self._back_btn.connect("clicked", self._on_back)

            dots = Adw.CarouselIndicatorDots(carousel=self._carousel)
            dots.set_hexpand(True)
            dots.set_halign(Gtk.Align.CENTER)

            self._next_btn = Gtk.Button(label="Get Started")
            self._next_btn.add_css_class("oobe-accent-btn")
            self._next_btn.connect("clicked", self._on_next)

            footer.append(self._back_btn)
            footer.append(dots)
            footer.append(self._next_btn)
            toolbar.add_bottom_bar(footer)

            self._sync_theme_cards()
            self._refresh_wifi()
            self._syncing = False
            self._on_page_changed(self._carousel, 0)

        def _wrap_page(self, child: Gtk.Widget, max_width: int = 640) -> Gtk.ScrolledWindow:
            clamp = Adw.Clamp(maximum_size=max_width, tightening_threshold=460)
            clamp.set_margin_top(16)
            clamp.set_margin_bottom(22)
            clamp.set_margin_start(22)
            clamp.set_margin_end(22)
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

        # Step 1: Welcome to 02_OS
        def _build_step_welcome(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
            col.set_halign(Gtk.Align.CENTER)
            col.set_valign(Gtk.Align.CENTER)
            col.set_vexpand(True)

            halo = Gtk.Box()
            halo.set_halign(Gtk.Align.CENTER)
            halo.add_css_class("oobe-halo")
            halo.append(make_logo(98, 88))
            col.append(halo)

            who = _greeting_name()
            h1 = Gtk.Label(label=f"Welcome to 02_OS, {who}")
            h1.add_css_class("oobe-hero")
            h1.set_wrap(True)
            h1.set_justify(Gtk.Justification.CENTER)
            col.append(h1)

            sub = Gtk.Label(
                label="Take a quick minute to pick your desktop layout, window flow, and power defaults. Every step is optional and can be changed anytime.",
                wrap=True,
                justify=Gtk.Justification.CENTER,
            )
            sub.set_max_width_chars(52)
            sub.add_css_class("oobe-subtitle")
            col.append(sub)

            return self._wrap_page(col, max_width=580)

        # Step 2: Choose Your Theme (01, 02, 03)
        def _build_step_theme(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
            col.set_valign(Gtk.Align.CENTER)

            t = Gtk.Label(label="Choose Your Theme", xalign=0)
            t.add_css_class("oobe-title")
            s = Gtk.Label(
                label="Select layout 01, 02, or 03. Changes apply immediately via 02 Appearance.",
                xalign=0,
                wrap=True,
            )
            s.add_css_class("oobe-subtitle")
            col.append(t)
            col.append(s)

            cards_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            cards_row.set_homogeneous(True)
            for code in VALID_THEMES:
                card = self._build_theme_card(code)
                self._theme_buttons[code] = card
                cards_row.append(card)
            col.append(cards_row)

            grp = Adw.PreferencesGroup(title=esc("Style & Window Controls"))
            self._scheme_row = Adw.ComboRow(
                title=esc("Color scheme"),
                subtitle=esc("Switch between dark slate and light surfaces"),
            )
            self._scheme_row.set_model(Gtk.StringList.new(["Dark (Default)", "Light"]))
            self._scheme_row.set_selected(0 if self._is_dark else 1)
            self._scheme_row.connect("notify::selected", self._on_scheme_changed)
            grp.add(self._scheme_row)

            self._btn_side_row = Adw.ComboRow(
                title=esc("Window buttons position"),
                subtitle=esc("Minimize, maximize, and close buttons (Right by default)"),
            )
            self._btn_side_row.set_model(Gtk.StringList.new(["Right (Default)", "Left"]))
            self._btn_side_row.set_selected(0 if self._button_side == "right" else 1)
            self._btn_side_row.connect("notify::selected", self._on_button_side_changed)
            grp.add(self._btn_side_row)
            col.append(grp)

            return self._wrap_page(col, max_width=660)

        def _build_theme_card(self, code: str) -> Gtk.Button:
            meta = THEME_CARDS[code]
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("oobe-preset-card")
            btn.connect("clicked", lambda _b, c=code: self._on_select_theme(c))

            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            btn.set_child(col)

            screen = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            screen.add_css_class("oobe-screen")
            topbar = Gtk.Box()
            topbar.add_css_class("oobe-topbar")
            screen.append(topbar)

            is_left = meta["dock_pos"] == "LEFT"
            body = Gtk.Box(
                orientation=Gtk.Orientation.HORIZONTAL if is_left else Gtk.Orientation.VERTICAL
            )
            body.set_vexpand(True)
            screen.append(body)

            if is_left:
                ldock = Gtk.Box()
                ldock.add_css_class("oobe-dock-left")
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

            if not is_left:
                bdock = Gtk.Box()
                bdock.set_halign(Gtk.Align.CENTER)
                bdock.add_css_class("oobe-dock-float" if meta["dock_float"] else "oobe-dock-bottom")
                body.append(bdock)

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

        def _on_select_theme(self, code: str) -> None:
            self._active_theme = code
            self._sync_theme_cards()
            _run_appearance_cli("--apply", code, "--button-side", self._button_side)
            self._toast(f"Applied theme {code}.")

        def _on_scheme_changed(self, row: Adw.ComboRow, _pspec) -> None:
            if self._syncing:
                return
            dark = row.get_selected() == 0
            self._is_dark = dark
            if self._s_iface is not None:
                self._s_iface.set_string("color-scheme", "prefer-dark" if dark else "default")
                self._s_iface.set_string("gtk-theme", "adw-gtk3-dark" if dark else "adw-gtk3")
            self._toast("Switched to dark theme." if dark else "Switched to light theme.")

        def _on_button_side_changed(self, row: Adw.ComboRow, _pspec) -> None:
            if self._syncing:
                return
            side = "right" if row.get_selected() == 0 else "left"
            self._button_side = side
            self._sync_theme_cards()
            if not _run_appearance_cli("--buttons", side) and self._s_wm is not None:
                layout = BUTTON_LAYOUT_RIGHT if side == "right" else BUTTON_LAYOUT_LEFT
                self._s_wm.set_string("button-layout", layout)
            self._toast(f"Window buttons moved to the {side}.")

        # Step 3: Window Layouts
        def _build_step_layouts(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
            col.set_valign(Gtk.Align.CENTER)

            t = Gtk.Label(label="Window Layouts", xalign=0)
            t.add_css_class("oobe-title")
            s = Gtk.Label(
                label="Arrange windows by dragging to the top-center bar or tiling automatically with the keyboard.",
                xalign=0,
                wrap=True,
            )
            s.add_css_class("oobe-subtitle")
            col.append(t)
            col.append(s)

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

            toggles = Adw.PreferencesGroup(title=esc("Quick Toggles"))
            self._snap_row = Adw.SwitchRow(
                title=esc("Snap Layouts"),
                subtitle=esc("Drag a window to the top-center bar to snap it into multi-zone layouts"),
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

            keys_grp = Adw.PreferencesGroup(title=esc("Essential Shortcuts"))
            for combo, label, desc in SHORTCUTS:
                row = Adw.ActionRow(title=esc(label), subtitle=esc(desc))
                row.set_activatable(False)
                cap = Gtk.Label(label=combo)
                cap.add_css_class("oobe-keycap")
                cap.set_valign(Gtk.Align.CENTER)
                row.add_suffix(cap)
                keys_grp.add(row)
            col.append(keys_grp)

            return self._wrap_page(col, max_width=640)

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

        # Step 4: Network & Power
        def _build_step_network_power(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
            col.set_valign(Gtk.Align.CENTER)

            t = Gtk.Label(label="Network & Power", xalign=0)
            t.add_css_class("oobe-title")
            s = Gtk.Label(
                label="Check your Wi-Fi connection and decide whether this machine should stay awake while idle.",
                xalign=0,
                wrap=True,
            )
            s.add_css_class("oobe-subtitle")
            col.append(t)
            col.append(s)

            net_grp = Adw.PreferencesGroup(title=esc("Connectivity"))
            self._wifi_row = Adw.ActionRow(
                title=esc("Wi-Fi & Ethernet"),
                subtitle=esc("Checking network status..."),
            )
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
            net_grp.add(self._wifi_row)
            col.append(net_grp)

            pwr_grp = Adw.PreferencesGroup(title=esc("Power Behavior"))
            self._awake_row = Adw.SwitchRow(
                title=esc("Don't Sleep (Keep Awake)"),
                subtitle=esc("Disable automatic suspend and screen blanking when idle"),
                active=self._keep_awake,
            )
            self._awake_row.connect("notify::active", self._on_keep_awake_toggled)
            pwr_grp.add(self._awake_row)
            col.append(pwr_grp)

            return self._wrap_page(col, max_width=640)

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

        # Step 5: You're Ready
        def _build_step_ready(self) -> Gtk.Widget:
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
            col.set_halign(Gtk.Align.CENTER)
            col.set_valign(Gtk.Align.CENTER)
            col.set_vexpand(True)

            badge = Gtk.Box()
            badge.set_halign(Gtk.Align.CENTER)
            badge.set_valign(Gtk.Align.CENTER)
            badge.add_css_class("oobe-ready-badge")
            ico = Gtk.Image.new_from_icon_name("emblem-ok-symbolic")
            ico.set_pixel_size(36)
            ico.set_halign(Gtk.Align.CENTER)
            ico.set_valign(Gtk.Align.CENTER)
            ico.set_hexpand(True)
            ico.set_vexpand(True)
            badge.append(ico)
            col.append(badge)

            h1 = Gtk.Label(label="You're Ready")
            h1.add_css_class("oobe-hero")
            col.append(h1)

            sub = Gtk.Label(
                label="Your preferences are active right now. Enjoy a clean, fast 02_OS session.",
                wrap=True,
                justify=Gtk.Justification.CENTER,
            )
            sub.add_css_class("oobe-subtitle")
            col.append(sub)

            pill_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
            pill_card.add_css_class("oobe-surface")
            pill_demo = Gtk.Label(label="● 02")
            pill_demo.add_css_class("oobe-pill-demo")
            pill_demo.set_valign(Gtk.Align.CENTER)
            pill_txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            pt = Gtk.Label(label="Meet the 02 top-bar pill", xalign=0)
            pt.add_css_class("heading")
            pb = Gtk.Label(
                label="Click the compact 02 status indicator in the top panel anytime to inspect your local agent service, open preferences, or adjust quick settings.",
                xalign=0,
                wrap=True,
            )
            pb.add_css_class("oobe-subtitle")
            pb.set_max_width_chars(44)
            pill_txt.append(pt)
            pill_txt.append(pb)
            pill_card.append(pill_demo)
            pill_card.append(pill_txt)
            col.append(pill_card)

            btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            btns.set_halign(Gtk.Align.CENTER)
            btns.set_margin_top(8)
            app_btn = Gtk.Button(label="Open 02 Appearance")
            app_btn.connect("clicked", lambda _b: self._finish(open_appearance=True))
            start_btn = Gtk.Button(label="Start Using 02_OS")
            start_btn.add_css_class("oobe-accent-btn")
            start_btn.connect("clicked", lambda _b: self._finish(open_appearance=False))
            btns.append(app_btn)
            btns.append(start_btn)
            col.append(btns)

            return self._wrap_page(col, max_width=580)

        def _on_page_changed(self, _carousel: Adw.Carousel, index: int) -> None:
            self._back_btn.set_visible(index > 0)
            is_last = index >= self.TOTAL_PAGES - 1
            self._skip_btn.set_visible(not is_last)
            if index == 0:
                self._next_btn.set_label("Get Started")
            elif is_last:
                self._next_btn.set_label("Start Using 02_OS")
            else:
                self._next_btn.set_label("Next")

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
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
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
