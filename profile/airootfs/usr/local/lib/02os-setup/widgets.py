# SPDX-License-Identifier: GPL-3.0-only
"""Flagship Porcelain & Luminous Cyan GTK4/Cairo widgets for 02 Setup."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable

from gi.repository import Adw, Gdk, GLib, Gtk

from backend.disks import MIB, DiskInfo, PartitionInfo, format_bytes
from backend.plan import ManualPartitionSpec, score_password_strength
from theme import INLINE_LOGO_SVG, LOGO_PATH, esc, make_action_row, make_combo_row, make_group, make_switch_row

# Segment semantic palette (RGB floats 0..1)
SEGMENT_COLORS: dict[str, tuple[float, float, float]] = {
    "esp": (0.961, 0.620, 0.043),        # amber #f59e0b
    "existing": (0.388, 0.400, 0.945),   # indigo #6366f1
    "o2os": (0.000, 0.600, 0.980),       # cyan #0099fa
    "o2os_luks": (0.000, 0.776, 1.000),  # bright cyan #00c6ff
    "delete": (0.937, 0.267, 0.267),     # red #ef4444
    "other": (0.580, 0.639, 0.722),      # slate #94a3b8
    "free": (0.886, 0.910, 0.941),       # porcelain slate #e2e8f0
}

SEGMENT_COLORS_DARK_FREE = (0.145, 0.176, 0.231)

SEGMENT_HEX: dict[str, str] = {
    "esp": "#f59e0b",
    "existing": "#6366f1",
    "o2os": "#0099fa",
    "o2os_luks": "#00c6ff",
    "delete": "#ef4444",
    "other": "#94a3b8",
    "free": "#e2e8f0",
}

# Curated major timezone coordinates (lat, lon) for interactive WorldTimezoneMapWidget.
TIMEZONE_COORDS: dict[str, tuple[float, float]] = {
    "Pacific/Honolulu": (21.3, -157.8),
    "America/Anchorage": (61.2, -149.9),
    "America/Los_Angeles": (34.0, -118.2),
    "America/Vancouver": (49.3, -123.1),
    "America/Denver": (39.7, -104.9),
    "America/Phoenix": (33.4, -112.1),
    "America/Chicago": (41.9, -87.6),
    "America/Mexico_City": (19.4, -99.1),
    "America/New_York": (40.7, -74.0),
    "America/Toronto": (43.7, -79.4),
    "America/Bogota": (4.7, -74.1),
    "America/Lima": (-12.0, -77.0),
    "America/Santiago": (-33.4, -70.7),
    "America/Halifax": (44.6, -63.6),
    "America/Sao_Paulo": (-23.5, -46.6),
    "America/Argentina/Buenos_Aires": (-34.6, -58.4),
    "Atlantic/Reykjavik": (64.1, -21.9),
    "UTC": (0.0, 0.0),
    "Europe/London": (51.5, -0.1),
    "Europe/Dublin": (53.3, -6.3),
    "Europe/Lisbon": (38.7, -9.1),
    "Europe/Madrid": (40.4, -3.7),
    "Europe/Paris": (48.9, 2.3),
    "Europe/Amsterdam": (52.4, 4.9),
    "Europe/Zurich": (47.4, 8.5),
    "Europe/Berlin": (52.5, 13.4),
    "Europe/Rome": (41.9, 12.5),
    "Europe/Stockholm": (59.3, 18.1),
    "Europe/Oslo": (59.9, 10.7),
    "Europe/Copenhagen": (55.7, 12.6),
    "Europe/Prague": (50.1, 14.4),
    "Europe/Warsaw": (52.2, 21.0),
    "Europe/Helsinki": (60.2, 24.9),
    "Europe/Athens": (38.0, 23.7),
    "Europe/Kyiv": (50.4, 30.5),
    "Europe/Istanbul": (41.0, 29.0),
    "Europe/Moscow": (55.8, 37.6),
    "Africa/Lagos": (6.5, 3.4),
    "Africa/Johannesburg": (-26.2, 28.0),
    "Africa/Cairo": (30.0, 31.2),
    "Africa/Nairobi": (-1.3, 36.8),
    "Asia/Jerusalem": (31.8, 35.2),
    "Asia/Riyadh": (24.7, 46.7),
    "Asia/Dubai": (25.2, 55.3),
    "Asia/Karachi": (24.9, 67.0),
    "Asia/Kolkata": (22.6, 88.4),
    "Asia/Kathmandu": (27.7, 85.3),
    "Asia/Dhaka": (23.8, 90.4),
    "Asia/Bangkok": (13.8, 100.5),
    "Asia/Jakarta": (-6.2, 106.8),
    "Asia/Singapore": (1.3, 103.8),
    "Asia/Hong_Kong": (22.3, 114.2),
    "Asia/Shanghai": (31.2, 121.5),
    "Asia/Taipei": (25.0, 121.5),
    "Asia/Manila": (14.6, 121.0),
    "Asia/Seoul": (37.6, 127.0),
    "Asia/Tokyo": (35.7, 139.7),
    "Australia/Perth": (-31.9, 115.9),
    "Australia/Adelaide": (-34.9, 138.6),
    "Australia/Brisbane": (-27.5, 153.0),
    "Australia/Sydney": (-33.9, 151.2),
    "Australia/Melbourne": (-37.8, 145.0),
    "Pacific/Auckland": (-36.8, 174.8),
}

# Simplified clean continent polygons in (lon, lat) degrees for the Cairo vector world map.
WORLD_POLYGONS: tuple[tuple[tuple[float, float], ...], ...] = (
    # North America
    (
        (-168, 66), (-160, 71), (-135, 70), (-110, 72), (-82, 68), (-64, 60),
        (-55, 52), (-66, 44), (-76, 35), (-81, 25), (-88, 21), (-83, 10),
        (-78, 8), (-85, 11), (-94, 16), (-105, 20), (-115, 32), (-124, 42),
        (-130, 54), (-148, 61), (-162, 58),
    ),
    # Greenland
    ((-52, 60), (-42, 61), (-22, 70), (-20, 81), (-46, 83), (-62, 76), (-55, 67)),
    # South America
    (
        (-79, 10), (-68, 11), (-50, 2), (-35, -6), (-39, -18), (-48, -28),
        (-58, -38), (-67, -54), (-74, -52), (-73, -36), (-71, -18), (-81, -5),
    ),
    # Europe
    (
        (-9, 37), (-9, 43), (-2, 43), (-5, 48), (2, 51), (8, 54), (10, 58),
        (5, 61), (14, 68), (28, 71), (42, 67), (56, 62), (48, 50), (38, 46),
        (28, 41), (22, 37), (15, 38), (12, 44), (5, 43), (0, 39),
    ),
    # UK & Ireland
    ((-6, 50), (2, 51), (-1, 58), (-6, 58), (-9, 53)),
    # Africa
    (
        (-17, 15), (-12, 28), (-6, 36), (10, 37), (25, 32), (33, 31),
        (43, 12), (51, 12), (41, -3), (40, -16), (33, -26), (20, -35),
        (14, -22), (11, -6), (9, 4), (-8, 5),
    ),
    # Madagascar
    ((44, -25), (47, -25), (50, -13), (47, -14)),
    # Asia
    (
        (28, 41), (42, 42), (48, 50), (56, 62), (72, 73), (105, 76), (140, 72),
        (172, 66), (160, 55), (142, 52), (134, 43), (129, 35), (121, 31),
        (120, 23), (108, 20), (104, 10), (100, 14), (96, 17), (89, 22),
        (80, 8), (72, 21), (66, 25), (56, 26), (59, 22), (44, 13), (35, 29),
        (36, 36),
    ),
    # Japan
    ((130, 31), (136, 34), (141, 39), (145, 44), (140, 42), (136, 37), (131, 34)),
    # Indonesia / Maritime SE Asia
    ((96, 5), (106, -6), (118, -8), (114, -3), (104, 1)),
    ((110, 1), (118, 5), (118, -3), (111, -3)),
    # Australia
    (
        (114, -22), (123, -16), (136, -12), (143, -11), (153, -25),
        (150, -37), (140, -38), (130, -32), (115, -34),
    ),
    # New Zealand
    ((167, -46), (173, -41), (178, -37), (174, -35), (171, -43)),
)

# Visual keyboard keycap rows by layout family.
KEYBOARD_MAPS: dict[str, tuple[list[str], list[str], list[str], list[str]]] = {
    "qwerty": (
        list("`1234567890-="),
        list("QWERTYUIOP[]\\"),
        list("ASDFGHJKL;'"),
        list("ZXCVBNM,./"),
    ),
    "azerty": (
        list("²&é\"'(-è_çà)="),
        list("AZERTYUIOP^$*"),
        list("QSDFGHJKLMù"),
        list("WXCVBN,;:!"),
    ),
    "qwertz": (
        list("^1234567890ß´"),
        list("QWERTZUIOPÜ+#"),
        list("ASDFGHJKLÖÄ"),
        list("YXCVBNM,.-"),
    ),
    "dvorak": (
        list("`1234567890[]"),
        list("',.PYFGCRL/=\\"),
        list("AOEUIDHTNS-"),
        list(";QJKXBMWVZ"),
    ),
    "colemak": (
        list("`1234567890-="),
        list("QWFPGJLUY;[]\\"),
        list("ARSTDHNEIO'"),
        list("ZXCVBKM,./"),
    ),
    "workman": (
        list("`1234567890-="),
        list("QDRWBJFUP;[]\\"),
        list("ASHTGYNEOI'"),
        list("ZXMCVKL,./"),
    ),
    "bepo": (
        list("$ \"«»()@+-/*="),
        list("BÉPOÈ^VDLJZWç"),
        list("AUIE,CTSRNM"),
        list("ÊÀYX.K'QGHF"),
    ),
    "ru": (
        list("Ё1234567890-="),
        list("ЙЦУКЕНГШЩЗХЪ\\"),
        list("ФЫВАПРОЛДЖЭ"),
        list("ЯЧСМИТЬБЮ."),
    ),
    "tr_f": (
        list("+1234567890/-"),
        list("FGĞIODRNHPQWX"),
        list("UİEAÜTKMLYŞ"),
        list("JÖVCÇZSB.,"),
    ),
}


def resolve_keyboard_map_key(layout: str, variant: str) -> str:
    v = (variant or "").lower()
    l = (layout or "us").lower()
    if "dvorak" in v:
        return "dvorak"
    if "colemak" in v:
        return "colemak"
    if "workman" in v:
        return "workman"
    if "bepo" in v:
        return "bepo"
    if "qwertz" in v:
        return "qwertz"
    if "qwerty" in v:
        return "qwerty"
    if l == "tr" and v == "f":
        return "tr_f"
    if l == "fr":
        return "azerty"
    if l in ("de", "ch", "cz"):
        return "qwertz"
    if l in ("ru", "ua") and "phonetic" not in v:
        return "ru"
    return "qwerty"


def _animations_enabled() -> bool:
    try:
        settings = Gtk.Settings.get_default()
        if settings is not None:
            return bool(settings.get_property("gtk-enable-animations"))
    except Exception:
        pass
    return True


def _rounded_rect(cr, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


@dataclass
class BarSegment:
    """Single proportional partition bar slice."""

    label: str
    size_bytes: int
    kind: str  # key of SEGMENT_COLORS
    detail: str = ""
    striped: bool = False


def make_portal_logo(width: int = 86, height: int = 78) -> Gtk.Widget:
    """Load the 02_OS SVG portal logo, falling back to inline SVG or crisp Cairo artwork."""
    texture = None
    try:
        if LOGO_PATH.is_file():
            texture = Gdk.Texture.new_from_filename(str(LOGO_PATH))
    except Exception:
        texture = None
    if texture is None:
        try:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(INLINE_LOGO_SVG.encode("utf-8")))
        except Exception:
            texture = None
    if texture is not None:
        pic = Gtk.Picture.new_for_paintable(texture)
        pic.set_size_request(width, height)
        pic.set_can_shrink(True)
        pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        return pic

    area = Gtk.DrawingArea()
    area.set_content_width(width)
    area.set_content_height(height)

    def _draw(_area, cr, w, h):
        cx = w * 0.32
        cy = h * 0.5
        rx = w * 0.19
        ry = h * 0.36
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


class PortalEmblemWidget(Gtk.Overlay):
    """Signature 02_OS Cairo concentric cyan portal rings behind a borderless 02 logo or check."""

    def __init__(self, logo_size: int = 104, *, check_mode: bool = False) -> None:
        super().__init__()
        self._check_mode = check_mode
        self._phase = 0.0
        self._timer_id = 0
        canvas_size = int(logo_size * 1.95)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.set_size_request(canvas_size, canvas_size)

        self._rings = Gtk.DrawingArea()
        self._rings.set_content_width(canvas_size)
        self._rings.set_content_height(canvas_size)
        self._rings.set_draw_func(self._draw_rings)
        self.set_child(self._rings)

        if not check_mode:
            logo = make_portal_logo(logo_size, int(logo_size * 0.91))
            logo.set_halign(Gtk.Align.CENTER)
            logo.set_valign(Gtk.Align.CENTER)
            self.add_overlay(logo)

        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

    def _on_map(self, *_args) -> None:
        if self._timer_id == 0 and _animations_enabled():
            self._timer_id = GLib.timeout_add(45, self._tick)

    def _on_unmap(self, *_args) -> None:
        self.stop_animation()

    def stop_animation(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0

    def _tick(self) -> bool:
        self._phase = (self._phase + 0.055) % (math.tau)
        self._rings.queue_draw()
        return True

    def _draw_rings(self, _area, cr, w: int, h: int) -> None:
        cx = w / 2.0
        cy = h / 2.0
        max_r = min(w, h) * 0.48
        pulse = math.sin(self._phase) * 0.035

        # Soft concentric radial ambient glow
        import cairo

        glow = cairo.RadialGradient(cx, cy, max_r * 0.12, cx, cy, max_r)
        glow.add_color_stop_rgba(0.0, 0.0, 0.72, 1.0, 0.16 + pulse * 0.5)
        glow.add_color_stop_rgba(0.55, 0.0, 0.60, 0.98, 0.07)
        glow.add_color_stop_rgba(1.0, 0.0, 0.60, 0.98, 0.0)
        cr.set_source(glow)
        cr.arc(cx, cy, max_r, 0, math.tau)
        cr.fill()

        # Three delicate concentric portal rings (matching 02-zero-portal boot theme)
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


class VerticalStepRail(Gtk.Box):
    """Persistent 244px left stepper rail with live per-step summaries and light/dark toggle."""

    def __init__(
        self,
        steps: list[tuple[str, str]],
        on_select_step: Callable[[str], None],
        on_toggle_theme: Callable[[], None],
        *,
        allow_all_jumps: bool = False,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add_css_class("setup-rail")
        self.set_size_request(244, -1)
        self._keys: list[str] = [k for k, _ in steps]
        self._allow_all = allow_all_jumps
        self._max_reached = 0
        self._active_idx = 0
        self._on_select_step = on_select_step

        self._btns: dict[str, Gtk.Button] = {}
        self._dots: dict[str, Gtk.Label] = {}
        self._titles: dict[str, Gtk.Label] = {}
        self._summaries: dict[str, Gtk.Label] = {}

        # Top brand row: small crisp 02 logo + 02 Setup
        brand = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        brand.set_margin_bottom(14)
        brand.set_margin_start(4)
        brand.append(make_portal_logo(34, 31))
        btxt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        btxt.set_valign(Gtk.Align.CENTER)
        bt = Gtk.Label(label="02 Setup", xalign=0)
        bt.add_css_class("rail-brand-title")
        bs = Gtk.Label(label="Guided Installer", xalign=0)
        bs.add_css_class("rail-brand-sub")
        btxt.append(bt)
        btxt.append(bs)
        brand.append(btxt)
        self.append(brand)

        # 6-step vertical timeline
        for idx, (key, title) in enumerate(steps):
            btn = Gtk.Button()
            btn.add_css_class("flat")
            btn.add_css_class("rail-step-btn")
            btn.connect("clicked", lambda _b, k=key: self._handle_click(k))

            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            row.set_valign(Gtk.Align.CENTER)

            dot = Gtk.Label(label=str(idx + 1))
            dot.add_css_class("step-dot")
            dot.set_halign(Gtk.Align.CENTER)
            dot.set_valign(Gtk.Align.CENTER)

            txt_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
            txt_col.set_hexpand(True)
            t_lbl = Gtk.Label(label=title, xalign=0)
            t_lbl.add_css_class("rail-step-title")
            s_lbl = Gtk.Label(label="", xalign=0)
            s_lbl.add_css_class("rail-step-summary")
            s_lbl.set_ellipsize(3)  # Pango.EllipsizeMode.END
            s_lbl.set_visible(False)
            txt_col.append(t_lbl)
            txt_col.append(s_lbl)

            row.append(dot)
            row.append(txt_col)
            btn.set_child(row)
            self.append(btn)

            self._btns[key] = btn
            self._dots[key] = dot
            self._titles[key] = t_lbl
            self._summaries[key] = s_lbl

        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        self.append(spacer)

        # Bottom rail footer: system badge + unobtrusive Light/Dark toggle
        bottom = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        bottom.set_margin_top(10)

        self._sys_badge = Gtk.Label(label="UEFI · Online", xalign=0.5)
        self._sys_badge.add_css_class("rail-footer-badge")
        bottom.append(self._sys_badge)

        self._theme_btn = Gtk.Button()
        self._theme_btn.add_css_class("flat")
        self._theme_btn.add_css_class("theme-toggle-btn")
        self._theme_btn.set_tooltip_text("Switch between Porcelain Light and Obsidian Dark")
        self._theme_btn.connect("clicked", lambda _b: on_toggle_theme())
        tbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        tbox.set_halign(Gtk.Align.CENTER)
        self._theme_ico = Gtk.Image.new_from_icon_name("weather-clear-night-symbolic")
        self._theme_lbl = Gtk.Label(label="Obsidian Dark")
        tbox.append(self._theme_ico)
        tbox.append(self._theme_lbl)
        self._theme_btn.set_child(tbox)
        bottom.append(self._theme_btn)
        self.append(bottom)

    def _handle_click(self, key: str) -> None:
        idx = self._keys.index(key)
        if self._allow_all or idx <= self._max_reached:
            self._on_select_step(key)

    def set_current(self, key: str) -> None:
        if key not in self._keys:
            return
        active_idx = self._keys.index(key)
        self._active_idx = active_idx
        self._max_reached = max(self._max_reached, active_idx)
        for idx, k in enumerate(self._keys):
            btn = self._btns[k]
            dot = self._dots[k]
            tlbl = self._titles[k]
            for w in (btn, dot, tlbl):
                w.remove_css_class("active")
                w.remove_css_class("done")
            if idx < active_idx:
                dot.add_css_class("done")
                dot.set_label("✓")
                tlbl.add_css_class("done")
            elif idx == active_idx:
                btn.add_css_class("active")
                dot.add_css_class("active")
                dot.set_label(str(idx + 1))
                tlbl.add_css_class("active")
            else:
                dot.set_label(str(idx + 1))
            btn.set_sensitive(self._allow_all or idx <= self._max_reached)

    def set_summary(self, key: str, summary: str) -> None:
        lbl = self._summaries.get(key)
        if lbl is None:
            return
        clean = (summary or "").strip()
        lbl.set_label(clean)
        lbl.set_visible(bool(clean))

    def set_system_status(self, text: str) -> None:
        self._sys_badge.set_label(text)

    def set_dark_mode(self, dark: bool) -> None:
        if dark:
            self._theme_ico.set_from_icon_name("weather-clear-symbolic")
            self._theme_lbl.set_label("Porcelain Light")
        else:
            self._theme_ico.set_from_icon_name("weather-clear-night-symbolic")
            self._theme_lbl.set_label("Obsidian Dark")


class StepIndicator(Gtk.Box):
    """Compact horizontal numbered progress stepper (kept for Installing page & API compatibility)."""

    def __init__(self, steps: list[tuple[str, str]]) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self._keys: list[str] = []
        self._dots: list[Gtk.Label] = []
        self._labels: list[Gtk.Label] = []
        self._lines: list[Gtk.Box] = []

        for idx, (key, title) in enumerate(steps):
            self._keys.append(key)
            item = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            item.set_valign(Gtk.Align.CENTER)
            dot = Gtk.Label(label=str(idx + 1))
            dot.add_css_class("step-dot")
            dot.set_halign(Gtk.Align.CENTER)
            dot.set_valign(Gtk.Align.CENTER)
            lbl = Gtk.Label(label=title)
            lbl.add_css_class("step-label")
            item.append(dot)
            item.append(lbl)
            self.append(item)
            self._dots.append(dot)
            self._labels.append(lbl)

            if idx < len(steps) - 1:
                line = Gtk.Box()
                line.add_css_class("step-line")
                line.set_valign(Gtk.Align.CENTER)
                self.append(line)
                self._lines.append(line)

    def set_current(self, key: str) -> None:
        try:
            active_idx = self._keys.index(key)
        except ValueError:
            active_idx = -1
        for idx, (dot, lbl) in enumerate(zip(self._dots, self._labels)):
            dot.remove_css_class("active")
            dot.remove_css_class("done")
            lbl.remove_css_class("active")
            lbl.remove_css_class("done")
            if active_idx >= 0 and idx < active_idx:
                dot.add_css_class("done")
                dot.set_label("✓")
                lbl.add_css_class("done")
            elif idx == active_idx:
                dot.add_css_class("active")
                dot.set_label(str(idx + 1))
                lbl.add_css_class("active")
            else:
                dot.set_label(str(idx + 1))
        for idx, line in enumerate(self._lines):
            line.remove_css_class("done")
            if active_idx >= 0 and idx < active_idx:
                line.add_css_class("done")


class VisualKeyboardWidget(Gtk.DrawingArea):
    """Interactive Cairo visual keyboard preview with live glowing cyan keycap highlights."""

    def __init__(self) -> None:
        super().__init__()
        self._map_key = "qwerty"
        self._dark = False
        self._lit_char = ""
        self._lit_timer = 0
        self.set_content_height(182)
        self.set_hexpand(True)
        self.set_draw_func(self._on_draw)

    def set_layout(self, layout: str, variant: str) -> None:
        self._map_key = resolve_keyboard_map_key(layout, variant)
        self.queue_draw()

    def set_dark_mode(self, dark: bool) -> None:
        self._dark = dark
        self.queue_draw()

    def highlight_char(self, ch: str) -> None:
        if not ch:
            return
        self._lit_char = ch.upper()
        if self._lit_timer:
            GLib.source_remove(self._lit_timer)
        self.queue_draw()
        self._lit_timer = GLib.timeout_add(280, self._clear_lit)

    def _clear_lit(self) -> bool:
        self._lit_char = ""
        self._lit_timer = 0
        self.queue_draw()
        return False

    def _on_draw(self, _area, cr, width: int, height: int) -> None:
        if width < 80 or height < 60:
            return
        import cairo

        # Keyboard tray
        _rounded_rect(cr, 1, 1, width - 2, height - 2, 14)
        if self._dark:
            cr.set_source_rgb(0.086, 0.102, 0.133)
        else:
            cr.set_source_rgb(0.933, 0.957, 0.984)
        cr.fill_preserve()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.08) if self._dark else cr.set_source_rgba(0.06, 0.09, 0.16, 0.08)
        cr.set_line_width(1.0)
        cr.stroke()

        rows = KEYBOARD_MAPS.get(self._map_key, KEYBOARD_MAPS["qwerty"])
        pad_x = 12.0
        pad_y = 12.0
        gap = 5.0
        usable_w = width - pad_x * 2
        usable_h = height - pad_y * 2
        row_h = (usable_h - gap * 4) / 5.0

        row_specs: list[list[tuple[str, float]]] = [
            [(k, 1.0) for k in rows[0]] + [("⌫", 1.75)],
            [("Tab", 1.45)] + [(k, 1.0) for k in rows[1]],
            [("Caps", 1.75)] + [(k, 1.0) for k in rows[2]] + [("↵", 1.95)],
            [("Shift", 2.25)] + [(k, 1.0) for k in rows[3]] + [("Shift", 2.45)],
            [("Ctrl", 1.4), ("Super", 1.3), ("Alt", 1.3), (" ", 6.2), ("AltGr", 1.35), ("Ctrl", 1.45)],
        ]

        cr.select_font_face("Inter", 0, 1)
        for r_idx, spec in enumerate(row_specs):
            y = pad_y + r_idx * (row_h + gap)
            total_units = sum(u for _, u in spec)
            unit_w = (usable_w - gap * (len(spec) - 1)) / total_units
            x = pad_x
            for label, units in spec:
                kw = units * unit_w
                is_space = label == " "
                is_lit = bool(self._lit_char) and (
                    (is_space and self._lit_char == " ")
                    or (not is_space and len(label) == 1 and label.upper() == self._lit_char)
                )
                _rounded_rect(cr, x, y, kw, row_h, 6.5)
                if is_lit:
                    grad = cairo.LinearGradient(x, y, x + kw, y + row_h)
                    grad.add_color_stop_rgb(0.0, 0.0, 0.549, 0.973)
                    grad.add_color_stop_rgb(1.0, 0.0, 0.776, 1.0)
                    cr.set_source(grad)
                    cr.fill_preserve()
                    cr.set_source_rgba(0.0, 0.78, 1.0, 0.9)
                    cr.set_line_width(1.5)
                    cr.stroke()
                    cr.set_source_rgb(1.0, 1.0, 1.0)
                else:
                    if self._dark:
                        cr.set_source_rgb(0.133, 0.161, 0.212) if len(label) == 1 or is_space else cr.set_source_rgb(0.110, 0.133, 0.176)
                    else:
                        cr.set_source_rgb(1.0, 1.0, 1.0) if len(label) == 1 or is_space else cr.set_source_rgb(0.957, 0.973, 0.988)
                    cr.fill_preserve()
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.09) if self._dark else cr.set_source_rgba(0.06, 0.09, 0.16, 0.11)
                    cr.set_line_width(1.0)
                    cr.stroke()
                    if self._dark:
                        cr.set_source_rgb(0.90, 0.94, 0.98) if len(label) == 1 else cr.set_source_rgb(0.58, 0.64, 0.72)
                    else:
                        cr.set_source_rgb(0.06, 0.09, 0.16) if len(label) == 1 else cr.set_source_rgb(0.39, 0.45, 0.55)

                disp = "Space" if is_space else label
                cr.set_font_size(11.5 if len(disp) == 1 else 9.5)
                ext = cr.text_extents(disp)
                tx = x + (kw - ext.width) / 2.0 - ext.x_bearing
                ty = y + (row_h - ext.height) / 2.0 - ext.y_bearing
                cr.move_to(tx, ty)
                cr.show_text(disp)
                x += kw + gap


class WorldTimezoneMapWidget(Gtk.DrawingArea):
    """Interactive Cairo vector world map with UTC bands and glowing cyan location pin."""

    def __init__(self, on_select_timezone: Callable[[str], None]) -> None:
        super().__init__()
        self._on_select = on_select_timezone
        self._timezone = "UTC"
        self._dark = False
        self.set_content_height(196)
        self.set_hexpand(True)
        self.set_draw_func(self._on_draw)

        click = Gtk.GestureClick()
        click.connect("pressed", self._on_clicked)
        self.add_controller(click)

    def set_timezone(self, tz: str) -> None:
        self._timezone = tz or "UTC"
        self.queue_draw()

    def set_dark_mode(self, dark: bool) -> None:
        self._dark = dark
        self.queue_draw()

    @staticmethod
    def _project(lon: float, lat: float, width: float, height: float) -> tuple[float, float]:
        x = ((lon + 180.0) / 360.0) * width
        # Clamp polar latitudes for a clean balanced viewport (-58..78 deg)
        lat_clamped = max(-58.0, min(78.0, lat))
        y = ((78.0 - lat_clamped) / 136.0) * height
        return x, y

    def _pin_coords(self) -> tuple[float, float]:
        if self._timezone in TIMEZONE_COORDS:
            return TIMEZONE_COORDS[self._timezone]
        # Approximate by UTC offset if specific city isn't in the table
        try:
            from datetime import datetime
            from zoneinfo import ZoneInfo

            off = datetime.now(ZoneInfo(self._timezone)).utcoffset()
            if off is not None:
                lon = max(-175.0, min(175.0, (off.total_seconds() / 3600.0) * 15.0))
                return (24.0, lon)
        except Exception:
            pass
        return (20.0, 0.0)

    def _on_clicked(self, _gesture, _n_press: int, x: float, y: float) -> None:
        w = max(1, self.get_width())
        h = max(1, self.get_height())
        best_tz = "UTC"
        best_dist = float("inf")
        for tz, (lat, lon) in TIMEZONE_COORDS.items():
            px, py = self._project(lon, lat, w, h)
            d = (px - x) ** 2 + (py - y) ** 2
            if d < best_dist:
                best_dist = d
                best_tz = tz
        self._timezone = best_tz
        self.queue_draw()
        self._on_select(best_tz)

    def _on_draw(self, _area, cr, width: int, height: int) -> None:
        if width < 60 or height < 40:
            return
        import cairo

        _rounded_rect(cr, 1, 1, width - 2, height - 2, 14)
        cr.save()
        cr.clip()

        # Crisp ocean background
        if self._dark:
            cr.set_source_rgb(0.082, 0.102, 0.137)
        else:
            cr.set_source_rgb(0.941, 0.965, 0.988)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        # Subtle vertical UTC zone bands
        band_w = width / 24.0
        for i in range(24):
            if i % 2 == 0:
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.025) if self._dark else cr.set_source_rgba(0.0, 0.55, 0.95, 0.028)
                cr.rectangle(i * band_w, 0, band_w, height)
                cr.fill()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.04) if self._dark else cr.set_source_rgba(0.06, 0.09, 0.16, 0.04)
            cr.set_line_width(0.8)
            cr.move_to(i * band_w, 0)
            cr.line_to(i * band_w, height)
            cr.stroke()

        # Highlight active longitude band
        pin_lat, pin_lon = self._pin_coords()
        px, py = self._project(pin_lon, pin_lat, width, height)
        active_band = int(((pin_lon + 180.0) / 360.0) * 24.0)
        cr.set_source_rgba(0.0, 0.64, 0.99, 0.14 if self._dark else 0.11)
        cr.rectangle(active_band * band_w, 0, band_w, height)
        cr.fill()

        # Draw simplified clean continents
        for poly in WORLD_POLYGONS:
            cr.new_path()
            for idx, (lon, lat) in enumerate(poly):
                vx, vy = self._project(lon, lat, width, height)
                if idx == 0:
                    cr.move_to(vx, vy)
                else:
                    cr.line_to(vx, vy)
            cr.close_path()
            if self._dark:
                cr.set_source_rgb(0.188, 0.224, 0.290)
            else:
                cr.set_source_rgb(0.796, 0.835, 0.882)
            cr.fill_preserve()
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.10) if self._dark else cr.set_source_rgba(1.0, 1.0, 1.0, 0.65)
            cr.set_line_width(0.9)
            cr.stroke()

        # Subtle clickable city dots
        for _tz, (lat, lon) in TIMEZONE_COORDS.items():
            cx, cy = self._project(lon, lat, width, height)
            cr.set_source_rgba(0.0, 0.60, 0.98, 0.32)
            cr.arc(cx, cy, 2.0, 0, math.tau)
            cr.fill()

        # Glowing cyan location pin
        glow = cairo.RadialGradient(px, py, 2.0, px, py, 18.0)
        glow.add_color_stop_rgba(0.0, 0.0, 0.72, 1.0, 0.45)
        glow.add_color_stop_rgba(1.0, 0.0, 0.60, 0.98, 0.0)
        cr.set_source(glow)
        cr.arc(px, py, 18.0, 0, math.tau)
        cr.fill()

        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.arc(px, py, 6.2, 0, math.tau)
        cr.fill()
        cr.set_source_rgb(0.0, 0.60, 0.98)
        cr.arc(px, py, 4.2, 0, math.tau)
        cr.fill()

        cr.restore()

        # Clean outer border
        _rounded_rect(cr, 1, 1, width - 2, height - 2, 14)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.10) if self._dark else cr.set_source_rgba(0.06, 0.09, 0.16, 0.09)
        cr.set_line_width(1.0)
        cr.stroke()


class PartitionBarWidget(Gtk.Box):
    """Proportional Cairo-rendered disk partition bar with tooltips and legend."""

    def __init__(self, caption: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._segments: list[BarSegment] = []
        self._hit_boxes: list[tuple[float, float, BarSegment]] = []
        self._dark = False

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._caption_lbl = Gtk.Label(label=caption, xalign=0)
        self._caption_lbl.add_css_class("dim-meta")
        self._caption_lbl.set_hexpand(True)
        self._total_lbl = Gtk.Label(label="", xalign=1)
        self._total_lbl.add_css_class("dim-meta")
        header.append(self._caption_lbl)
        header.append(self._total_lbl)
        self.append(header)

        self._area = Gtk.DrawingArea()
        self._area.set_content_height(30)
        self._area.set_hexpand(True)
        self._area.set_draw_func(self._on_draw)
        self._area.set_has_tooltip(True)
        self._area.connect("query-tooltip", self._on_query_tooltip)
        self.append(self._area)

        self._legend = Gtk.FlowBox()
        self._legend.set_selection_mode(Gtk.SelectionMode.NONE)
        self._legend.set_row_spacing(4)
        self._legend.set_column_spacing(12)
        self._legend.set_max_children_per_line(6)
        self.append(self._legend)

    def set_dark_mode(self, dark: bool) -> None:
        self._dark = dark
        self._rebuild_legend()
        self._area.queue_draw()

    def _color_for(self, kind: str) -> tuple[float, float, float]:
        if kind == "free" and self._dark:
            return SEGMENT_COLORS_DARK_FREE
        return SEGMENT_COLORS.get(kind, SEGMENT_COLORS["other"])

    def set_segments(self, segments: list[BarSegment], total_bytes: int | None = None) -> None:
        self._segments = [s for s in segments if s.size_bytes > 0]
        total = total_bytes if total_bytes else sum(s.size_bytes for s in self._segments)
        self._total_lbl.set_label(format_bytes(total) if total > 0 else "")
        self._rebuild_legend()
        self._area.queue_draw()

    def _rebuild_legend(self) -> None:
        while (child := self._legend.get_first_child()) is not None:
            self._legend.remove(child)
        for seg in self._segments:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
            row.set_valign(Gtk.Align.CENTER)
            swatch = Gtk.DrawingArea()
            swatch.set_content_width(10)
            swatch.set_content_height(10)
            rgb = self._color_for(seg.kind)
            swatch.set_draw_func(self._draw_swatch, rgb)
            text = f"{seg.label} ({format_bytes(seg.size_bytes)})"
            lbl = Gtk.Label(label=text, xalign=0)
            lbl.add_css_class("partition-legend-label")
            row.append(swatch)
            row.append(lbl)
            self._legend.append(row)

    @staticmethod
    def _draw_swatch(_area, cr, w, h, rgb):
        _rounded_rect(cr, 0, 0, w, h, 3.0)
        cr.set_source_rgb(*rgb)
        cr.fill()

    def _on_draw(self, _area, cr, width: int, height: int) -> None:
        self._hit_boxes = []
        if width <= 4 or height <= 4:
            return
        radius = 8.0
        _rounded_rect(cr, 0, 0, width, height, radius)
        cr.save()
        cr.clip()

        if self._dark:
            cr.set_source_rgb(0.10, 0.12, 0.16)
        else:
            cr.set_source_rgb(0.945, 0.961, 0.976)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        total = sum(s.size_bytes for s in self._segments)
        if total > 0:
            raw_widths = [max(10.0, (s.size_bytes / total) * width) for s in self._segments]
            scale = width / sum(raw_widths) if sum(raw_widths) > 0 else 1.0
            widths = [rw * scale for rw in raw_widths]

            x = 0.0
            for idx, (seg, seg_w) in enumerate(zip(self._segments, widths)):
                rgb = self._color_for(seg.kind)
                cr.set_source_rgb(*rgb)
                cr.rectangle(x, 0, seg_w, height)
                cr.fill()

                if seg.striped:
                    cr.save()
                    cr.rectangle(x, 0, seg_w, height)
                    cr.clip()
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.25)
                    cr.set_line_width(2.0)
                    step = 8.0
                    pos = x - height
                    while pos < x + seg_w + height:
                        cr.move_to(pos, height)
                        cr.line_to(pos + height, 0)
                        pos += step
                    cr.stroke()
                    cr.restore()

                if idx > 0:
                    cr.set_source_rgba(0.08, 0.10, 0.14, 0.8) if self._dark else cr.set_source_rgba(1.0, 1.0, 1.0, 0.92)
                    cr.set_line_width(1.5)
                    cr.move_to(x, 0)
                    cr.line_to(x, height)
                    cr.stroke()

                if seg_w >= 66:
                    cr.select_font_face("Inter", 0, 1)
                    cr.set_font_size(10.5)
                    text = seg.label if seg_w < 118 else f"{seg.label} · {format_bytes(seg.size_bytes)}"
                    ext = cr.text_extents(text)
                    if ext.width + 12 <= seg_w:
                        if seg.kind == "free" and not self._dark:
                            cr.set_source_rgb(0.28, 0.34, 0.43)
                        elif seg.kind == "esp":
                            cr.set_source_rgb(0.18, 0.10, 0.02)
                        else:
                            cr.set_source_rgba(1.0, 1.0, 1.0, 0.96)
                        tx = x + (seg_w - ext.width) / 2.0
                        ty = (height + ext.height) / 2.0 - 1.0
                        cr.move_to(tx, ty)
                        cr.show_text(text)

                self._hit_boxes.append((x, x + seg_w, seg))
                x += seg_w

        cr.restore()
        _rounded_rect(cr, 0.5, 0.5, width - 1.0, height - 1.0, radius)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.12) if self._dark else cr.set_source_rgba(0.06, 0.09, 0.16, 0.12)
        cr.set_line_width(1.0)
        cr.stroke()

    def _on_query_tooltip(self, _widget, x: int, _y: int, _kb: bool, tooltip: Gtk.Tooltip) -> bool:
        for left, right, seg in self._hit_boxes:
            if left <= x <= right:
                detail = f"{seg.label} — {format_bytes(seg.size_bytes)}"
                if seg.detail:
                    detail += f"\n{seg.detail}"
                tooltip.set_text(detail)
                return True
        return False


class StrengthMeter(Gtk.Box):
    """4-segment visual password/passphrase strength meter with semantic coloring."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.set_valign(Gtk.Align.CENTER)
        self.set_margin_top(4)
        self.set_margin_bottom(2)

        seg_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        seg_row.set_hexpand(True)
        seg_row.set_homogeneous(True)
        seg_row.set_valign(Gtk.Align.CENTER)
        self._segs: list[Gtk.Box] = []
        for _ in range(4):
            seg = Gtk.Box()
            seg.add_css_class("strength-seg")
            seg_row.append(seg)
            self._segs.append(seg)

        self._lbl = Gtk.Label(label="", xalign=1)
        self._lbl.add_css_class("dim-meta")
        self._lbl.set_size_request(56, -1)
        self.append(seg_row)
        self.append(self._lbl)

    def update(self, secret: str) -> None:
        frac, text, css = score_password_strength(secret)
        level_map = {
            "strength-empty": (0, ""),
            "strength-weak": (1, "weak"),
            "strength-fair": (2, "fair"),
            "strength-good": (3, "good"),
            "strength-strong": (4, "strong"),
        }
        lit_count, cls = level_map.get(css, (int(round(frac * 4)), "good"))
        for idx, seg in enumerate(self._segs):
            for c in ("weak", "fair", "good", "strong"):
                seg.remove_css_class(c)
            if cls and idx < lit_count:
                seg.add_css_class(cls)
        self._lbl.set_label(text)


def build_before_segments(disk: DiskInfo) -> list[BarSegment]:
    """Convert a DiskInfo's current partitions and free gaps into BarSegments."""
    if not disk.partitions:
        return [BarSegment(label="Unallocated", size_bytes=disk.size_bytes, kind="free", detail="Empty disk")]
    ordered = sorted(disk.partitions, key=lambda p: p.start_bytes)
    segs: list[BarSegment] = []
    cursor = 0
    for p in ordered:
        if p.start_bytes - cursor >= 64 * MIB:
            segs.append(
                BarSegment(
                    label="Free",
                    size_bytes=p.start_bytes - cursor,
                    kind="free",
                    detail="Unallocated space",
                )
            )
        if p.is_esp:
            kind = "esp"
            lbl = "EFI"
        elif p.detected_os:
            kind = "existing"
            lbl = p.detected_os
        elif p.fs_type in ("ntfs", "ext4", "btrfs", "xfs", "BitLocker", "crypto_luks"):
            kind = "existing"
            lbl = p.label or (p.fs_type or "Data")
        else:
            kind = "other"
            lbl = p.label or (p.fs_type or f"Part {p.partn}")
        detail = f"{p.dev_path} · {p.fs_type or 'unknown'}"
        if p.is_bitlocker:
            detail += " · BitLocker encrypted"
        segs.append(
            BarSegment(
                label=lbl,
                size_bytes=p.size_bytes,
                kind=kind,
                detail=detail,
                striped=p.is_bitlocker or p.is_luks,
            )
        )
        cursor = max(cursor, p.end_bytes)
    if disk.size_bytes - cursor >= 64 * MIB:
        segs.append(
            BarSegment(
                label="Free",
                size_bytes=disk.size_bytes - cursor,
                kind="free",
                detail="Unallocated space",
            )
        )
    return segs


class ManualPartitionDialog(Adw.Dialog):
    """Modal editor dialog for creating or editing a ManualPartitionSpec."""

    _FS_OPTIONS = ("ext4", "btrfs", "fat32", "xfs", "linux-swap", "")
    _FS_LABELS = ("ext4", "btrfs (subvolumes)", "FAT32 (EFI)", "xfs", "linux-swap", "Unformatted")
    _MOUNT_OPTIONS = ("", "/", "/boot", "/efi", "/home", "/var")
    _MOUNT_LABELS = ("(none)", "/ (root)", "/boot", "/efi", "/home", "/var")

    def __init__(
        self,
        disk: DiskInfo,
        spec: ManualPartitionSpec | None,
        existing_part: PartitionInfo | None,
        on_save: Callable[[ManualPartitionSpec], None],
    ) -> None:
        super().__init__()
        self.set_title("Edit Partition" if spec is not None else "New Partition")
        self.set_content_width(460)
        self._disk = disk
        self._is_new = existing_part is None and (spec is None or spec.action == "create")
        self._existing = existing_part
        self._on_save = on_save

        toolbar = Adw.ToolbarView()
        self.set_child(toolbar)

        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)
        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda _b: self.close())
        save_btn = Gtk.Button(label="Apply")
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", self._on_apply)
        header.pack_start(cancel_btn)
        header.pack_end(save_btn)
        toolbar.add_top_bar(header)

        page = Adw.PreferencesPage()
        toolbar.set_content(page)

        grp = make_group(
            Adw,
            title=existing_part.dev_path if existing_part else f"Create on {disk.dev_path}",
            description="Changes are only written after you confirm on the Review page.",
        )
        page.add(grp)

        if self._is_new:
            self._action_values = ("create",)
            action_labels = ("Create new partition",)
            init_action = "create"
        else:
            self._action_values = ("keep", "format", "delete")
            action_labels = ("Keep existing (do not format)", "Format partition", "Delete partition")
            init_action = spec.action if spec and spec.action in self._action_values else "keep"

        self._action_row = make_combo_row(Adw, "Action")
        self._action_row.set_model(Gtk.StringList.new(list(action_labels)))
        self._action_row.set_selected(self._action_values.index(init_action))
        self._action_row.connect("notify::selected", self._sync_sensitivity)
        grp.add(self._action_row)

        default_start = spec.start_mib if spec else (
            disk.largest_free_region.start_mib if disk.largest_free_region else 1
        )
        default_size = spec.size_mib if spec else (
            min(disk.largest_free_region.size_mib, max(1024, disk.largest_free_region.size_mib))
            if disk.largest_free_region
            else max(1024, disk.size_mib - 2)
        )
        self._start_row = Adw.SpinRow.new_with_range(1, max(1, disk.size_mib - 1), 1)
        self._start_row.set_title(esc("Start offset (MiB)"))
        self._start_row.set_value(max(1, default_start))
        self._start_row.set_sensitive(self._is_new)
        grp.add(self._start_row)

        self._size_row = Adw.SpinRow.new_with_range(1, max(1, disk.size_mib), 64)
        self._size_row.set_title(esc("Size (MiB)"))
        self._size_row.set_value(max(1, default_size))
        self._size_row.set_sensitive(self._is_new)
        grp.add(self._size_row)

        init_fs = (spec.fs_type if spec else (existing_part.fs_type if existing_part else "ext4")) or ""
        if init_fs not in self._FS_OPTIONS:
            init_fs = "ext4"
        self._fs_row = make_combo_row(Adw, "Filesystem")
        self._fs_row.set_model(Gtk.StringList.new(list(self._FS_LABELS)))
        self._fs_row.set_selected(self._FS_OPTIONS.index(init_fs))
        grp.add(self._fs_row)

        init_mp = (spec.mountpoint if spec else "") or ""
        if init_mp not in self._MOUNT_OPTIONS:
            init_mp = ""
        self._mp_row = make_combo_row(Adw, "Mount point")
        self._mp_row.set_model(Gtk.StringList.new(list(self._MOUNT_LABELS)))
        self._mp_row.set_selected(self._MOUNT_OPTIONS.index(init_mp))
        grp.add(self._mp_row)

        flags_grp = make_group(Adw, title="Flags & Options")
        page.add(flags_grp)
        cur_flags = set((spec.flags if spec else (existing_part.flags if existing_part else [])) or [])
        self._esp_flag_row = make_switch_row(
            Adw,
            "EFI System Partition (boot, esp)",
            "Required on UEFI /boot or /efi FAT32 partition",
            active=("esp" in cur_flags or "boot" in cur_flags),
        )
        self._bios_flag_row = make_switch_row(
            Adw,
            "BIOS Boot (bios_grub)",
            "2 MiB unformatted partition for GRUB on GPT BIOS disks",
            active=("bios_grub" in cur_flags),
        )
        self._enc_row = make_switch_row(
            Adw,
            "Encrypt with LUKS2",
            "Uses the passphrase configured on the Disk screen",
            active=bool(spec.encrypt if spec else False),
        )
        flags_grp.add(self._esp_flag_row)
        flags_grp.add(self._bios_flag_row)
        flags_grp.add(self._enc_row)

        if existing_part and existing_part.is_esp:
            hint = make_action_row(
                Adw,
                "Existing EFI Partition",
                "Select 'Keep existing' with mount point /boot to preserve other OS bootloaders.",
            )
            hint.set_activatable(False)
            flags_grp.add(hint)

        self._sync_sensitivity()

    def _sync_sensitivity(self, *_args) -> None:
        action = self._action_values[self._action_row.get_selected()]
        is_del = action == "delete"
        is_keep = action == "keep"
        self._fs_row.set_sensitive(not is_del and not is_keep)
        self._mp_row.set_sensitive(not is_del)
        self._esp_flag_row.set_sensitive(not is_del)
        self._bios_flag_row.set_sensitive(not is_del)
        self._enc_row.set_sensitive(action in ("create", "format"))

    def _on_apply(self, _btn) -> None:
        action = self._action_values[self._action_row.get_selected()]
        fs_val = self._FS_OPTIONS[self._fs_row.get_selected()] or None
        if action == "keep" and self._existing is not None:
            fs_val = self._existing.fs_type
        mp_val = self._MOUNT_OPTIONS[self._mp_row.get_selected()] or None
        flags: list[str] = []
        if self._esp_flag_row.get_active():
            flags.extend(["boot", "esp"])
        if self._bios_flag_row.get_active():
            flags.append("bios_grub")

        result = ManualPartitionSpec(
            action=action,
            dev_path=None if self._is_new else (self._existing.dev_path if self._existing else None),
            start_mib=int(self._start_row.get_value()) if self._is_new else (
                self._existing.start_mib if self._existing else 1
            ),
            size_mib=int(self._size_row.get_value()) if self._is_new else (
                self._existing.size_mib if self._existing else 1024
            ),
            start_bytes=self._existing.start_bytes if (not self._is_new and self._existing) else None,
            size_bytes=self._existing.size_bytes if (not self._is_new and self._existing) else None,
            fs_type=fs_val if action != "delete" else (self._existing.fs_type if self._existing else fs_val),
            mountpoint=None if action == "delete" else mp_val,
            flags=flags,
            encrypt=bool(self._enc_row.get_active()) if action in ("create", "format") else False,
        )
        self._on_save(result)
        self.close()
