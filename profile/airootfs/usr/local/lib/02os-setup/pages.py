# SPDX-License-Identifier: GPL-3.0-only
"""All 9 guided GTK4/Libadwaita screens for 02 Setup."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import shutil
import subprocess
import time
from typing import Callable
from zoneinfo import ZoneInfo

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from backend.disks import (
    GIB,
    MIB,
    XBOOTLDR_SIZE_MIB,
    DiskInfo,
    HostProbe,
    PartitionInfo,
    format_bytes,
)
from backend.plan import (
    BIOS_BOOT_SIZE_MIB,
    DEFAULT_ESP_SIZE_MIB,
    MIN_DUAL_BOOT_BATTERY_PCT,
    MIN_LUKS_PASSPHRASE_LEN,
    MIN_PASSWORD_LEN,
    InstallPlan,
    ManualPartitionSpec,
    describe_actions,
    dual_boot_min_required_bytes,
    dual_boot_needs_extra_boot_partition,
    plan_uses_nvidia_open,
    resolve_dual_boot_esp_strategy,
    resolve_gfx_driver,
    suggest_username,
    validate_hostname,
    validate_plan,
    validate_username,
)
from backend.resize import MIN_OS_HEADROOM_BYTES, MIN_ROOT_BYTES
from data import INSTALL_SLIDES, KEYBOARD_LAYOUTS, LOCALES, load_timezones
from theme import (
    esc,
    make_action_row,
    make_combo_row,
    make_expander_row,
    make_group,
    make_switch_row,
)
from widgets import (
    BarSegment,
    ManualPartitionDialog,
    PartitionBarWidget,
    StrengthMeter,
    build_before_segments,
    make_portal_logo,
)


def _scroll_clamp(child: Gtk.Widget, max_width: int = 760) -> Gtk.ScrolledWindow:
    clamp = Adw.Clamp(maximum_size=max_width, tightening_threshold=560)
    clamp.set_margin_top(20)
    clamp.set_margin_bottom(28)
    clamp.set_margin_start(20)
    clamp.set_margin_end(20)
    clamp.set_child(child)

    scroller = Gtk.ScrolledWindow()
    scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scroller.set_vexpand(True)
    scroller.set_hexpand(True)
    scroller.set_child(clamp)
    return scroller


def _page_heading(title: str, subtitle: str) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    box.set_margin_bottom(14)
    t = Gtk.Label(label=title, xalign=0, wrap=True)
    t.add_css_class("page-title")
    s = Gtk.Label(label=subtitle, xalign=0, wrap=True)
    s.add_css_class("page-subtitle")
    box.append(t)
    box.append(s)
    return box


def open_network_settings() -> None:
    """Launch GNOME Wi-Fi/Network settings non-blocking."""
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


# ─────────────────────────────────────────────────────────────────────────────
# 1. Welcome Page
# ─────────────────────────────────────────────────────────────────────────────
class WelcomePage(Gtk.Box):
    def __init__(
        self,
        plan: InstallPlan,
        on_try: Callable[[], None],
        on_install: Callable[[], None],
        on_locale_changed: Callable[[str], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._plan = plan
        self._on_locale_changed = on_locale_changed
        self._syncing = False

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        outer.set_halign(Gtk.Align.CENTER)
        outer.set_valign(Gtk.Align.CENTER)
        outer.set_vexpand(True)
        outer.set_margin_top(16)
        outer.set_margin_bottom(16)

        # Top pills row: Firmware, Wi-Fi quick button, Dry-run/Repo
        pills = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pills.set_halign(Gtk.Align.CENTER)

        self._fw_pill = Gtk.Label(label="UEFI")
        self._fw_pill.add_css_class("status-pill")
        pills.append(self._fw_pill)

        self._net_btn = Gtk.Button()
        self._net_btn.add_css_class("flat")
        self._net_btn.add_css_class("status-pill-muted")
        self._net_btn.set_tooltip_text("Open Wi-Fi & Network Settings")
        self._net_btn.connect("clicked", lambda _b: open_network_settings())
        net_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        net_inner.append(Gtk.Image.new_from_icon_name("network-wireless-symbolic"))
        self._net_label = Gtk.Label(label="Checking network...")
        net_inner.append(self._net_label)
        self._net_btn.set_child(net_inner)
        pills.append(self._net_btn)

        self._repo_pill = Gtk.Label(label="Signed Offline Repo")
        self._repo_pill.add_css_class("status-pill-ok")
        self._repo_pill.set_visible(False)
        pills.append(self._repo_pill)

        self._sim_pill = Gtk.Label(label="Dry-Run Simulation")
        self._sim_pill.add_css_class("status-pill-warn")
        self._sim_pill.set_visible(False)
        pills.append(self._sim_pill)

        outer.append(pills)

        # Portal emblem inside subtle halo
        halo = Gtk.Box()
        halo.set_halign(Gtk.Align.CENTER)
        halo.add_css_class("portal-halo")
        halo.append(make_portal_logo(92, 84))
        outer.append(halo)

        # Greeting copy
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        title_box.set_halign(Gtk.Align.CENTER)
        h1 = Gtk.Label(label="Welcome to 02_OS")
        h1.add_css_class("hero-title")
        sub = Gtk.Label(
            label="Explore the live desktop without changing anything, or install 02_OS to this computer.",
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
        sub.set_max_width_chars(56)
        sub.add_css_class("hero-subtitle")
        title_box.append(h1)
        title_box.append(sub)
        outer.append(title_box)

        # Side-by-side Try / Install cards
        cards = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        cards.set_homogeneous(True)
        cards.set_margin_top(6)
        cards.set_size_request(620, -1)

        try_card = self._build_choice_card(
            icon="computer-symbolic",
            title="Try 02_OS",
            body="Dismiss this window and test the desktop from live media. The Install 02_OS shortcut remains on your dock.",
            cta="Continue to Live Desktop",
            primary=False,
            on_click=on_try,
        )
        install_card = self._build_choice_card(
            icon="drive-harddisk-symbolic",
            title="Install 02_OS",
            body="Guided setup supporting full disk install, dual-boot alongside an existing OS, custom partitions, and LUKS2 encryption.",
            cta="Start Guided Setup",
            primary=True,
            on_click=on_install,
        )
        cards.append(try_card)
        cards.append(install_card)
        outer.append(cards)

        # Quick language selector pill
        lang_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        lang_row.set_halign(Gtk.Align.CENTER)
        lang_row.set_margin_top(8)
        lang_icon = Gtk.Image.new_from_icon_name("preferences-desktop-locale-symbolic")
        lang_lbl = Gtk.Label(label="Language")
        lang_lbl.add_css_class("dim-meta")
        self._lang_codes = [loc[0] for loc in LOCALES]
        self._lang_dd = Gtk.DropDown.new_from_strings([loc[1] for loc in LOCALES])
        self._lang_dd.connect("notify::selected", self._on_dd_selected)
        lang_row.append(lang_icon)
        lang_row.append(lang_lbl)
        lang_row.append(self._lang_dd)
        outer.append(lang_row)

        self.append(_scroll_clamp(outer, max_width=760))

    @staticmethod
    def _build_choice_card(
        icon: str,
        title: str,
        body: str,
        cta: str,
        primary: bool,
        on_click: Callable[[], None],
    ) -> Gtk.Button:
        btn = Gtk.Button()
        btn.add_css_class("flat")
        btn.add_css_class("choice-card")
        if primary:
            btn.add_css_class("choice-card-primary")
        btn.connect("clicked", lambda _b: on_click())

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        col.set_valign(Gtk.Align.FILL)
        ico = Gtk.Image.new_from_icon_name(icon)
        ico.set_pixel_size(30)
        ico.set_halign(Gtk.Align.START)
        col.append(ico)

        t = Gtk.Label(label=title, xalign=0)
        t.add_css_class("choice-card-title")
        col.append(t)

        b = Gtk.Label(label=body, xalign=0, wrap=True)
        b.add_css_class("choice-card-body")
        b.set_vexpand(True)
        col.append(b)

        cta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        cta_row.set_margin_top(6)
        cta_lbl = Gtk.Label(label=cta, xalign=0)
        cta_lbl.add_css_class("status-pill" if primary else "status-pill-muted")
        cta_row.append(cta_lbl)
        col.append(cta_row)

        btn.set_child(col)
        return btn

    def _on_dd_selected(self, dd: Gtk.DropDown, _pspec) -> None:
        if self._syncing:
            return
        idx = dd.get_selected()
        if 0 <= idx < len(self._lang_codes):
            self._on_locale_changed(self._lang_codes[idx])

    def sync_probe(self, probe: HostProbe) -> None:
        self._fw_pill.set_label(probe.firmware.upper())
        if probe.is_online:
            self._net_label.set_label("Network connected")
            self._net_btn.remove_css_class("status-pill-muted")
            self._net_btn.add_css_class("status-pill-ok")
        else:
            self._net_label.set_label("Offline — Open Wi-Fi")
            self._net_btn.remove_css_class("status-pill-ok")
            self._net_btn.add_css_class("status-pill-muted")
        self._repo_pill.set_visible(probe.has_signed_repo)
        self._sim_pill.set_visible(probe.is_simulated)

    def sync_locale(self, code: str) -> None:
        self._syncing = True
        try:
            if code in self._lang_codes:
                self._lang_dd.set_selected(self._lang_codes.index(code))
        finally:
            self._syncing = False


# ─────────────────────────────────────────────────────────────────────────────
# 2. Language Page
# ─────────────────────────────────────────────────────────────────────────────
class LanguagePage(Gtk.Box):
    def __init__(self, plan: InstallPlan, on_change: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._plan = plan
        self._on_change = on_change
        self._rows: list[tuple[str, str, Adw.ActionRow, Gtk.Image]] = []

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        col.append(
            _page_heading(
                "Language & Region",
                "Choose the system language and default UTF-8 locale for your installed system.",
            )
        )

        self._search = Gtk.SearchEntry(placeholder_text="Search languages or locale codes...")
        self._search.connect("search-changed", self._apply_filter)
        col.append(self._search)

        self._listbox = Gtk.ListBox()
        self._listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._listbox.add_css_class("boxed-list")
        self._listbox.connect("row-activated", self._on_row_activated)
        self._listbox.connect("row-selected", self._on_row_selected)

        for code, native_lbl, eng_lbl in LOCALES:
            row = make_action_row(Adw, native_lbl, f"{eng_lbl} · {code}")
            row.set_activatable(True)
            check = Gtk.Image.new_from_icon_name("object-select-symbolic")
            check.set_visible(code == plan.locale)
            row.add_suffix(check)
            self._listbox.append(row)
            haystack = f"{code} {native_lbl} {eng_lbl}".lower()
            self._rows.append((code, haystack, row, check))

        list_scroll = Gtk.ScrolledWindow()
        list_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        list_scroll.set_min_content_height(340)
        list_scroll.set_vexpand(True)
        list_scroll.set_child(self._listbox)
        col.append(list_scroll)

        self.append(_scroll_clamp(col, max_width=660))
        self.sync_from_plan()

    def _apply_filter(self, entry: Gtk.SearchEntry) -> None:
        q = entry.get_text().strip().lower()
        for _code, haystack, row, _check in self._rows:
            row.set_visible(not q or q in haystack)

    def _select_code(self, code: str) -> None:
        self._plan.locale = code
        for c, _h, _row, check in self._rows:
            check.set_visible(c == code)
        self._on_change()

    def _on_row_activated(self, _lb, row) -> None:
        for code, _h, r, _c in self._rows:
            if r is row:
                self._select_code(code)
                break

    def _on_row_selected(self, _lb, row) -> None:
        if row is not None:
            self._on_row_activated(_lb, row)

    def sync_from_plan(self) -> None:
        for code, _h, row, check in self._rows:
            is_sel = code == self._plan.locale
            check.set_visible(is_sel)
            if is_sel:
                self._listbox.select_row(row)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Keyboard Page
# ─────────────────────────────────────────────────────────────────────────────
class KeyboardPage(Gtk.Box):
    def __init__(self, plan: InstallPlan, on_change: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._plan = plan
        self._on_change = on_change
        self._rows: list[tuple[str, str, Adw.ActionRow, Gtk.Image]] = []
        self._variant_codes: list[str] = [""]
        self._syncing = False

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        col.append(
            _page_heading(
                "Keyboard Layout",
                "Pick the layout and variant that match your physical keyboard.",
            )
        )

        self._search = Gtk.SearchEntry(placeholder_text="Search keyboard layouts...")
        self._search.connect("search-changed", self._apply_filter)
        col.append(self._search)

        self._listbox = Gtk.ListBox()
        self._listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._listbox.add_css_class("boxed-list")
        self._listbox.connect("row-selected", self._on_layout_selected)

        for code, label, _variants in KEYBOARD_LAYOUTS:
            row = make_action_row(Adw, label, f"Layout code: {code}")
            row.set_activatable(True)
            check = Gtk.Image.new_from_icon_name("object-select-symbolic")
            check.set_visible(code == plan.keyboard_layout)
            row.add_suffix(check)
            self._listbox.append(row)
            self._rows.append((code, f"{code} {label}".lower(), row, check))

        list_scroll = Gtk.ScrolledWindow()
        list_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        list_scroll.set_min_content_height(250)
        list_scroll.set_vexpand(True)
        list_scroll.set_child(self._listbox)
        col.append(list_scroll)

        opts = make_group(Adw, title="Variant & Test")
        self._variant_row = make_combo_row(Adw, "Variant", "Optional regional or ergonomic variant")
        self._variant_row.connect("notify::selected", self._on_variant_changed)
        opts.add(self._variant_row)

        test_entry = Adw.EntryRow(title=esc("Type here to test your keyboard..."))
        opts.add(test_entry)
        col.append(opts)

        self.append(_scroll_clamp(col, max_width=660))
        self.sync_from_plan()

    def _apply_filter(self, entry: Gtk.SearchEntry) -> None:
        q = entry.get_text().strip().lower()
        for _code, haystack, row, _check in self._rows:
            row.set_visible(not q or q in haystack)

    def _populate_variants(self, layout_code: str, keep_variant: str = "") -> None:
        self._syncing = True
        try:
            variants = (("", "Default"),)
            for code, _lbl, vlist in KEYBOARD_LAYOUTS:
                if code == layout_code:
                    variants = vlist
                    break
            self._variant_codes = [v[0] for v in variants]
            self._variant_row.set_model(Gtk.StringList.new([v[1] for v in variants]))
            idx = self._variant_codes.index(keep_variant) if keep_variant in self._variant_codes else 0
            self._variant_row.set_selected(idx)
            self._plan.keyboard_variant = self._variant_codes[idx]
        finally:
            self._syncing = False

    def _on_layout_selected(self, _lb, row) -> None:
        if row is None or self._syncing:
            return
        for code, _h, r, _chk in self._rows:
            if r is row:
                self._plan.keyboard_layout = code
                for c, _hh, _rr, chk in self._rows:
                    chk.set_visible(c == code)
                self._populate_variants(code, keep_variant="")
                self._on_change()
                break

    def _on_variant_changed(self, row: Adw.ComboRow, _pspec) -> None:
        if self._syncing:
            return
        idx = row.get_selected()
        if 0 <= idx < len(self._variant_codes):
            self._plan.keyboard_variant = self._variant_codes[idx]
            self._on_change()

    def sync_from_plan(self) -> None:
        self._syncing = True
        try:
            for code, _h, row, chk in self._rows:
                sel = code == self._plan.keyboard_layout
                chk.set_visible(sel)
                if sel:
                    self._listbox.select_row(row)
        finally:
            self._syncing = False
        self._populate_variants(self._plan.keyboard_layout, keep_variant=self._plan.keyboard_variant)


# ─────────────────────────────────────────────────────────────────────────────
# 4. Timezone & Network Page
# ─────────────────────────────────────────────────────────────────────────────
class TimezoneNetworkPage(Gtk.Box):
    def __init__(
        self,
        plan: InstallPlan,
        on_change: Callable[[], None],
        on_refresh_network: Callable[[], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._plan = plan
        self._on_change = on_change
        self._zones = load_timezones()
        self._rows: list[tuple[str, Adw.ActionRow, Gtk.Image]] = []

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        col.append(
            _page_heading(
                "Timezone & Network",
                "Confirm your local clock and network connectivity. NTP time sync is enabled automatically.",
            )
        )

        # Live preview clock card
        clock_card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        clock_card.add_css_class("setup-surface")
        clock_left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        clock_left.set_hexpand(True)
        self._tz_title = Gtk.Label(label=plan.timezone, xalign=0)
        self._tz_title.add_css_class("choice-card-title")
        self._tz_date = Gtk.Label(label="", xalign=0)
        self._tz_date.add_css_class("dim-meta")
        clock_left.append(self._tz_title)
        clock_left.append(self._tz_date)
        self._clock_lbl = Gtk.Label(label="--:--:--", xalign=1)
        self._clock_lbl.add_css_class("clock-preview")
        clock_card.append(clock_left)
        clock_card.append(self._clock_lbl)
        col.append(clock_card)

        self._search = Gtk.SearchEntry(placeholder_text="Search region or city (e.g. America/New_York, Asia/Kolkata)...")
        self._search.connect("search-changed", self._apply_filter)
        col.append(self._search)

        self._listbox = Gtk.ListBox()
        self._listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._listbox.add_css_class("boxed-list")
        self._listbox.connect("row-selected", self._on_zone_selected)

        for tz in self._zones:
            friendly = tz.replace("_", " ").replace("/", " / ")
            row = make_action_row(Adw, friendly, tz)
            row.set_activatable(True)
            check = Gtk.Image.new_from_icon_name("object-select-symbolic")
            check.set_visible(tz == plan.timezone)
            row.add_suffix(check)
            self._listbox.append(row)
            self._rows.append((tz, row, check))

        list_scroll = Gtk.ScrolledWindow()
        list_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        list_scroll.set_min_content_height(210)
        list_scroll.set_vexpand(True)
        list_scroll.set_child(self._listbox)
        col.append(list_scroll)

        # Network status group
        net_grp = make_group(
            Adw,
            title="Network & Package Source",
            description="NetworkManager is installed and active by default on 02_OS.",
        )
        self._net_row = make_action_row(Adw, "Internet Connection", "Checking...")
        self._net_badge = Gtk.Label(label="Checking")
        self._net_badge.add_css_class("status-pill-muted")
        self._net_badge.set_valign(Gtk.Align.CENTER)
        self._net_row.add_suffix(self._net_badge)

        refresh_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh_btn.set_valign(Gtk.Align.CENTER)
        refresh_btn.add_css_class("flat")
        refresh_btn.set_tooltip_text("Refresh network status")
        refresh_btn.connect("clicked", lambda _b: on_refresh_network())
        self._net_row.add_suffix(refresh_btn)

        open_net_btn = Gtk.Button(label="Open Network Settings")
        open_net_btn.set_valign(Gtk.Align.CENTER)
        open_net_btn.connect("clicked", lambda _b: open_network_settings())
        self._net_row.add_suffix(open_net_btn)
        net_grp.add(self._net_row)

        self._repo_row = make_action_row(
            Adw,
            "Package Repository Mode",
            "Online Arch mirrors (requires active internet connection)",
        )
        self._repo_badge = Gtk.Label(label="Online")
        self._repo_badge.add_css_class("status-pill")
        self._repo_badge.set_valign(Gtk.Align.CENTER)
        self._repo_row.add_suffix(self._repo_badge)
        net_grp.add(self._repo_row)
        col.append(net_grp)

        self.append(_scroll_clamp(col, max_width=700))
        self.update_clock()
        self._timer_id = GLib.timeout_add_seconds(1, self._tick_clock)

    def stop_timer(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0

    def _tick_clock(self) -> bool:
        self.update_clock()
        return True

    def update_clock(self) -> None:
        tz_name = self._plan.timezone or "UTC"
        try:
            now = datetime.now(ZoneInfo(tz_name))
            tz_abbr = now.tzname() or tz_name
        except Exception:
            now = datetime.now()
            tz_abbr = "UTC"
        self._tz_title.set_label(tz_name.replace("_", " "))
        self._tz_date.set_label(now.strftime(f"%A, %B %d, %Y · {tz_abbr} (UTC%z)"))
        self._clock_lbl.set_label(now.strftime("%H:%M:%S"))

    def _apply_filter(self, entry: Gtk.SearchEntry) -> None:
        q = entry.get_text().strip().lower().replace(" ", "_")
        for tz, row, _chk in self._rows:
            row.set_visible(not q or q in tz.lower())

    def _on_zone_selected(self, _lb, row) -> None:
        if row is None:
            return
        for tz, r, _chk in self._rows:
            if r is row:
                self._plan.timezone = tz
                for t, _rr, chk in self._rows:
                    chk.set_visible(t == tz)
                self.update_clock()
                self._on_change()
                break

    def sync_probe(self, probe: HostProbe) -> None:
        if probe.is_online:
            self._net_row.set_subtitle(esc(f"Connected ({probe.network_connectivity})"))
            self._net_badge.set_label("Online")
            self._net_badge.remove_css_class("status-pill-warn")
            self._net_badge.remove_css_class("status-pill-muted")
            self._net_badge.add_css_class("status-pill-ok")
        else:
            self._net_row.set_subtitle(
                esc("Offline — connect to Wi-Fi or Ethernet unless using a signed offline image")
            )
            self._net_badge.set_label("Offline")
            self._net_badge.remove_css_class("status-pill-ok")
            self._net_badge.remove_css_class("status-pill-muted")
            self._net_badge.add_css_class("status-pill-warn")

        if probe.has_signed_repo:
            self._repo_row.set_subtitle(
                esc("Signed 02_OS package repository detected at /usr/local/share/02os/signed-repo")
            )
            self._repo_badge.set_label("Signed Offline")
            self._repo_badge.remove_css_class("status-pill")
            self._repo_badge.add_css_class("status-pill-ok")
        else:
            self._repo_row.set_subtitle(esc("Standard online installation via Arch Linux mirrors"))
            self._repo_badge.set_label("Online Mirrors")
            self._repo_badge.remove_css_class("status-pill-ok")
            self._repo_badge.add_css_class("status-pill")


# ─────────────────────────────────────────────────────────────────────────────
# 5. Disk & Encryption Page
# ─────────────────────────────────────────────────────────────────────────────
class DiskPage(Gtk.Box):
    def __init__(
        self,
        plan: InstallPlan,
        on_change: Callable[[], None],
        on_refresh_disks: Callable[[], None],
        on_preflight_resize: Callable[[str, int, Callable[[bool, str], None]], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._plan = plan
        self._on_change = on_change
        self._on_preflight_resize = on_preflight_resize
        self._probe: HostProbe | None = None
        self._syncing = False
        self._dual_candidates: list[PartitionInfo] = []
        self._replace_candidates: list[PartitionInfo] = []
        self._verified_shrink_key: tuple[str, int] | None = None

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        col.append(
            _page_heading(
                "Disk & Encryption",
                "Choose where to install 02_OS. The booted live USB medium is excluded automatically for safety.",
            )
        )

        # Offline quick-connect banner on Disk page
        self._offline_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self._offline_box.add_css_class("caution-box")
        self._offline_box.set_visible(False)
        offline_lbl = Gtk.Label(
            label="Offline: an active internet connection is required before modifying disks or installing 02_OS.",
            xalign=0,
            wrap=True,
        )
        offline_lbl.set_hexpand(True)
        wifi_btn = Gtk.Button(label="Open Wi-Fi Settings")
        wifi_btn.set_valign(Gtk.Align.CENTER)
        wifi_btn.connect("clicked", lambda _b: open_network_settings())
        self._offline_box.append(offline_lbl)
        self._offline_box.append(wifi_btn)
        col.append(self._offline_box)

        # Target disk selector
        disk_grp = make_group(Adw, title="Target Storage Device")
        self._disk_row = make_combo_row(Adw, "Install to disk", "Live USB devices are hidden")
        self._disk_row.connect("notify::selected", self._on_disk_changed)
        rescan_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        rescan_btn.set_valign(Gtk.Align.CENTER)
        rescan_btn.add_css_class("flat")
        rescan_btn.set_tooltip_text("Re-scan block devices")
        rescan_btn.connect("clicked", lambda _b: on_refresh_disks())
        self._disk_row.add_suffix(rescan_btn)
        disk_grp.add(self._disk_row)
        col.append(disk_grp)

        # Explicit Intel VMD / RST guidance card when zero eligible disks are detected
        self._no_disk_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._no_disk_box.add_css_class("danger-box")
        self._no_disk_box.set_visible(False)
        self._no_disk_title = Gtk.Label(
            label="No eligible disk (>= 16 GiB) was detected.",
            xalign=0,
            wrap=True,
        )
        self._no_disk_title.add_css_class("mode-card-title")
        self._no_disk_detail = Gtk.Label(
            label=(
                "If your laptop has an internal NVMe/SATA drive that is missing here, Intel VMD / RST "
                "(RAID mode) in BIOS/UEFI is likely hiding it from Linux.\n"
                "WARNING: Do NOT switch RAID/VMD to AHCI directly if Windows is installed — Windows will BSOD. "
                "First boot Windows, open an elevated Command Prompt and run:\n"
                "  bcdedit /set {current} safeboot minimal\n"
                "Then reboot into BIOS/UEFI, disable Intel VMD / switch Storage to AHCI, boot Windows Safe Mode once, "
                "and run:  bcdedit /deletevalue {current} safeboot"
            ),
            xalign=0,
            wrap=True,
        )
        self._no_disk_box.append(self._no_disk_title)
        self._no_disk_box.append(self._no_disk_detail)
        col.append(self._no_disk_box)

        # BitLocker / Device Encryption advisory banner
        self._bitlocker_banner = Gtk.Label(
            label=(
                "BitLocker / Device Encryption detected on this system. Back up your 48-digit recovery key "
                "(aka.ms/myrecoverykey) before making changes. BitLocker partitions cannot be shrunk from Linux — "
                "either disable Device Encryption in Windows or shrink C: inside Windows Disk Management to leave "
                "unallocated space, then choose 'Use existing unallocated space' below."
            ),
            xalign=0,
            wrap=True,
        )
        self._bitlocker_banner.add_css_class("caution-box")
        self._bitlocker_banner.set_visible(False)
        col.append(self._bitlocker_banner)

        # 4 Mode Cards (2x2 grid)
        mode_grid = Gtk.Grid(column_spacing=10, row_spacing=10)
        mode_grid.set_column_homogeneous(True)
        self._mode_buttons: dict[str, Gtk.Button] = {}
        self._mode_subtitles: dict[str, Gtk.Label] = {}
        modes = (
            ("erase", 0, 0, "edit-delete-symbolic", "Erase disk", "Wipe the selected disk and install 02_OS cleanly."),
            ("dual_boot", 1, 0, "view-dual-symbolic", "Install alongside existing OS", "Keep your existing OS and share the EFI partition."),
            ("replace", 0, 1, "object-flip-horizontal-symbolic", "Replace partition", "Format one existing partition for 02_OS."),
            ("manual", 1, 1, "emblem-system-symbolic", "Manual partitioning", "Create, format, keep, or delete partitions yourself."),
        )
        for key, gx, gy, icon, title, subtitle in modes:
            btn, sub_lbl = self._make_mode_card(key, icon, title, subtitle)
            self._mode_buttons[key] = btn
            self._mode_subtitles[key] = sub_lbl
            mode_grid.attach(btn, gx, gy, 1, 1)
        col.append(mode_grid)

        # Before / After visual partition bar surface
        bar_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        bar_box.add_css_class("setup-surface")
        self._before_bar = PartitionBarWidget("CURRENT LAYOUT (BEFORE)")
        self._after_bar = PartitionBarWidget("PLANNED LAYOUT (AFTER)")
        bar_box.append(self._before_bar)
        bar_box.append(self._after_bar)
        col.append(bar_box)

        # Dual-boot panel
        self._dual_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._dual_box.add_css_class("setup-surface")
        self._dual_box.set_visible(False)

        self._dual_grp = make_group(
            Adw,
            title="Dual-Boot Space Allocation",
            description="Existing EFI System Partition is mounted at /boot without formatting.",
        )
        self._use_free_row = make_switch_row(
            Adw,
            "Use existing unallocated space",
            "Install without resizing any partition",
            active=False,
        )
        self._use_free_row.connect("notify::active", self._on_use_free_toggled)
        self._dual_grp.add(self._use_free_row)

        self._shrink_part_row = make_combo_row(Adw, "Partition to shrink")
        self._shrink_part_row.connect("notify::selected", self._on_shrink_part_changed)
        self._dual_grp.add(self._shrink_part_row)
        self._dual_box.append(self._dual_grp)

        self._slider_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        readout = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._left_size_lbl = Gtk.Label(label="Existing OS: --", xalign=0)
        self._left_size_lbl.add_css_class("mono-value")
        self._left_size_lbl.set_hexpand(True)
        self._right_size_lbl = Gtk.Label(label="02_OS: --", xalign=1)
        self._right_size_lbl.add_css_class("mono-value")
        readout.append(self._left_size_lbl)
        readout.append(self._right_size_lbl)
        self._slider_box.append(readout)

        self._split_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 16, 100, 1)
        self._split_scale.set_draw_value(False)
        self._split_scale.connect("value-changed", self._on_split_changed)
        self._slider_box.append(self._split_scale)

        pf_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._preflight_btn = Gtk.Button(label="Verify Shrink (Read-Only)")
        self._preflight_btn.connect("clicked", self._on_verify_shrink_clicked)
        self._preflight_lbl = Gtk.Label(label="", xalign=0, wrap=True)
        self._preflight_lbl.add_css_class("dim-meta")
        self._preflight_lbl.set_hexpand(True)
        pf_row.append(self._preflight_btn)
        pf_row.append(self._preflight_lbl)
        self._slider_box.append(pf_row)
        self._dual_box.append(self._slider_box)

        self._dual_warn = Gtk.Label(label="", xalign=0, wrap=True)
        self._dual_warn.add_css_class("caution-box")
        self._dual_warn.set_visible(False)
        self._dual_box.append(self._dual_warn)
        col.append(self._dual_box)

        # Replace-partition panel
        self._replace_grp = make_group(
            Adw,
            title="Partition to Replace",
            description="Only the selected partition is formatted. Your existing EFI partition is kept intact.",
        )
        self._replace_row = make_combo_row(Adw, "Target partition")
        self._replace_row.connect("notify::selected", self._on_replace_changed)
        self._replace_grp.add(self._replace_row)
        self._replace_grp.set_visible(False)
        col.append(self._replace_grp)

        # Manual-partition panel
        self._manual_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._manual_box.set_visible(False)
        m_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        m_title = Gtk.Label(label="Manual Partition Table", xalign=0)
        m_title.add_css_class("mode-card-title")
        m_title.set_hexpand(True)
        add_part_btn = Gtk.Button(label="New Partition")
        add_part_btn.connect("clicked", self._on_manual_add)
        reset_part_btn = Gtk.Button(label="Reset")
        reset_part_btn.add_css_class("flat")
        reset_part_btn.connect("clicked", lambda _b: self._reset_manual_specs())
        m_head.append(m_title)
        m_head.append(reset_part_btn)
        m_head.append(add_part_btn)
        self._manual_box.append(m_head)

        self._manual_list = Gtk.ListBox()
        self._manual_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._manual_list.add_css_class("boxed-list")
        self._manual_box.append(self._manual_list)
        col.append(self._manual_box)

        # Filesystem, Graphics & LUKS2 Encryption group
        fs_grp = make_group(Adw, title="Filesystem, Graphics & Disk Encryption")
        self._fs_row = make_combo_row(
            Adw,
            "Root filesystem",
            "ext4 is simple and proven; btrfs adds compressed subvolumes (@, @home, @log, @pkg)",
        )
        self._fs_row.set_model(Gtk.StringList.new(["ext4 (Recommended default)", "btrfs (zstd compression)"]))
        self._fs_row.set_selected(0 if plan.filesystem == "ext4" else 1)
        self._fs_row.connect("notify::selected", self._on_fs_changed)
        fs_grp.add(self._fs_row)

        self._gfx_codes = ("auto", "open_source", "nvidia_open")
        self._gfx_row = make_combo_row(
            Adw,
            "Graphics driver",
            "Automatic selects open-source Mesa or NVIDIA open kernel module (Turing+)",
        )
        self._gfx_row.set_model(
            Gtk.StringList.new([
                "Automatic (Recommended)",
                "All open-source (Mesa / Intel / AMD)",
                "NVIDIA open kernel module (Turing+)",
            ])
        )
        gfx_idx = self._gfx_codes.index(plan.gfx_driver) if plan.gfx_driver in self._gfx_codes else 0
        self._gfx_row.set_selected(gfx_idx)
        self._gfx_row.connect("notify::selected", self._on_gfx_changed)
        fs_grp.add(self._gfx_row)

        self._luks_exp = make_expander_row(
            Adw,
            "Encrypt root partition (LUKS2)",
            "Protects your data at rest with a boot-time passphrase",
            show_enable_switch=True,
        )
        self._luks_exp.set_enable_expansion(plan.encrypt_luks)
        self._luks_exp.connect("notify::enable-expansion", self._on_luks_toggled)

        self._luks_pass = Adw.PasswordEntryRow(title=esc("Encryption passphrase (min. 8 characters)"))
        self._luks_pass.connect("changed", self._on_luks_text_changed)
        self._luks_confirm = Adw.PasswordEntryRow(title=esc("Confirm encryption passphrase"))
        self._luks_confirm.connect("changed", self._on_luks_text_changed)
        self._luks_exp.add_row(self._luks_pass)
        self._luks_exp.add_row(self._luks_confirm)

        meter_row = Adw.PreferencesRow()
        meter_row.set_activatable(False)
        meter_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        meter_wrap.set_margin_top(6)
        meter_wrap.set_margin_bottom(10)
        meter_wrap.set_margin_start(14)
        meter_wrap.set_margin_end(14)
        self._luks_meter = StrengthMeter()
        meter_wrap.append(self._luks_meter)
        caution = Gtk.Label(
            label="Important: If you lose your LUKS2 passphrase, your encrypted data cannot be recovered.",
            xalign=0,
            wrap=True,
        )
        caution.add_css_class("caution-box")
        meter_wrap.append(caution)
        self._luks_err = Gtk.Label(label="", xalign=0, wrap=True)
        self._luks_err.add_css_class("danger-box")
        self._luks_err.set_visible(False)
        meter_wrap.append(self._luks_err)
        meter_row.set_child(meter_wrap)
        self._luks_exp.add_row(meter_row)

        fs_grp.add(self._luks_exp)
        col.append(fs_grp)

        # Inline disk validation feedback
        self._disk_issue_lbl = Gtk.Label(label="", xalign=0, wrap=True)
        self._disk_issue_lbl.add_css_class("danger-box")
        self._disk_issue_lbl.set_visible(False)
        col.append(self._disk_issue_lbl)

        self.append(_scroll_clamp(col, max_width=760))

    def _make_mode_card(
        self,
        key: str,
        icon: str,
        title: str,
        subtitle: str,
    ) -> tuple[Gtk.Button, Gtk.Label]:
        btn = Gtk.Button()
        btn.add_css_class("flat")
        btn.add_css_class("mode-card")
        btn.connect("clicked", lambda _b, k=key: self._select_mode(k))
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        ico = Gtk.Image.new_from_icon_name(icon)
        ico.set_pixel_size(22)
        ico.set_valign(Gtk.Align.START)
        ico.set_margin_top(2)
        row.append(ico)

        txt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        t = Gtk.Label(label=title, xalign=0, wrap=True)
        t.add_css_class("mode-card-title")
        s = Gtk.Label(label=subtitle, xalign=0, wrap=True)
        s.add_css_class("mode-card-sub")
        txt.append(t)
        txt.append(s)
        row.append(txt)
        btn.set_child(row)
        return btn, s

    def current_disk(self) -> DiskInfo | None:
        if self._probe is None or not self._probe.disks:
            return None
        return self._probe.find_disk(self._plan.target_disk) or self._probe.disks[0]

    def sync_probe(self, probe: HostProbe) -> None:
        self._probe = probe
        self._plan.firmware = probe.firmware
        self._syncing = True
        try:
            self._offline_box.set_visible(
                not probe.is_online and not probe.has_signed_repo and not probe.is_simulated
            )
            self._bitlocker_banner.set_visible(probe.has_bitlocker)

            if probe.gpu_summary:
                resolved = resolve_gfx_driver(self._plan, probe)
                self._gfx_row.set_subtitle(esc(f"Detected: {probe.gpu_summary} · Selected: {resolved}"))
            else:
                self._gfx_row.set_subtitle(
                    esc("Automatic selects open-source Mesa or NVIDIA open kernel module (Turing+)")
                )

            labels = [
                f"{d.display_name}" + (f" ({', '.join(o.name for o in d.detected_oses)})" if d.detected_oses else "")
                for d in probe.disks
            ]
            self._disk_row.set_model(Gtk.StringList.new(labels))
            has_disks = bool(probe.disks)
            self._no_disk_box.set_visible(not has_disks)
            if not has_disks:
                if probe.vmd_or_raid_detected:
                    self._no_disk_title.set_label(
                        "No eligible disks detected — Intel VMD / RAID controller found."
                    )
                else:
                    self._no_disk_title.set_label(
                        "No eligible disk (>= 16 GiB) was detected."
                    )
            self._disk_row.set_sensitive(has_disks)
            if has_disks:
                selected_idx = 0
                for idx, d in enumerate(probe.disks):
                    if d.dev_path == self._plan.target_disk:
                        selected_idx = idx
                        break
                self._disk_row.set_selected(selected_idx)
                self._apply_selected_disk(probe.disks[selected_idx])
        finally:
            self._syncing = False
        self._refresh_ui()

    def _apply_selected_disk(self, disk: DiskInfo) -> None:
        self._plan.target_disk = disk.dev_path
        self._plan.target_disk_size_bytes = disk.size_bytes
        self._plan.sector_size = disk.sector_size
        self._plan.existing_os_detected = bool(disk.detected_oses)
        esp = disk.esp_partitions[0] if disk.esp_partitions else None
        self._plan.shared_esp_path = esp.dev_path if esp else None
        self._plan.shared_esp_start_bytes = esp.start_bytes if esp else None
        self._plan.shared_esp_size_bytes = esp.size_bytes if esp else None

        self._dual_candidates = [p for p in disk.partitions if not p.is_esp and not p.is_swap]
        self._replace_candidates = [
            p for p in disk.partitions if not p.is_esp and p.size_bytes >= MIN_ROOT_BYTES
        ]

        # Populate dual-boot shrink combo
        shrink_labels = []
        for p in self._dual_candidates:
            tag = p.detected_os or p.label or (p.fs_type or "partition")
            status = "" if p.resizable else f" [locked: {p.fs_type or 'unsupported'}]"
            shrink_labels.append(f"{p.dev_path} · {tag} · {format_bytes(p.size_bytes)}{status}")
        self._shrink_part_row.set_model(Gtk.StringList.new(shrink_labels))
        first_resizable = next((i for i, p in enumerate(self._dual_candidates) if p.resizable), 0)
        if self._dual_candidates:
            self._shrink_part_row.set_selected(first_resizable)
            self._plan.dual_boot_partition = self._dual_candidates[first_resizable].dev_path
        else:
            self._plan.dual_boot_partition = None

        min_dual_bytes = dual_boot_min_required_bytes(self._plan, self._probe)
        free_reg = disk.largest_free_region
        has_big_free = free_reg is not None and free_reg.size_bytes >= min_dual_bytes
        self._use_free_row.set_sensitive(has_big_free)
        if has_big_free and free_reg is not None:
            self._use_free_row.set_subtitle(
                esc(f"{format_bytes(free_reg.size_bytes)} unallocated space available")
            )
            self._plan.free_space_start_bytes = free_reg.start_bytes
            self._plan.free_space_size_bytes = free_reg.size_bytes
            self._plan.use_free_space = not any(p.resizable for p in self._dual_candidates)
        else:
            self._use_free_row.set_subtitle(
                esc(f"Less than {format_bytes(min_dual_bytes)} contiguous unallocated space")
            )
            self._plan.use_free_space = False
            self._plan.free_space_start_bytes = None
            self._plan.free_space_size_bytes = None
        self._use_free_row.set_active(self._plan.use_free_space)

        # Populate replace combo
        rep_labels = [
            f"{p.dev_path} · {p.detected_os or p.label or p.fs_type or 'data'} · {format_bytes(p.size_bytes)}"
            for p in self._replace_candidates
        ]
        self._replace_row.set_model(Gtk.StringList.new(rep_labels))
        if self._replace_candidates:
            self._replace_row.set_selected(0)
            p0 = self._replace_candidates[0]
            self._plan.replace_partition = p0.dev_path
            self._plan.replace_partition_start_bytes = p0.start_bytes
            self._plan.replace_partition_size_bytes = p0.size_bytes
        else:
            self._plan.replace_partition = None

        # Enable/disable dual_boot and replace cards accurately
        has_os = bool(disk.detected_oses)
        has_esp_if_uefi = self._plan.firmware != "uefi" or bool(disk.esp_partitions)
        can_dual = has_os and has_esp_if_uefi
        self._mode_buttons["dual_boot"].set_sensitive(can_dual)
        if not has_os:
            self._mode_subtitles["dual_boot"].set_label("Unavailable — no existing OS detected on this disk.")
        elif not has_esp_if_uefi:
            self._mode_subtitles["dual_boot"].set_label("Unavailable — no existing EFI partition found on disk.")
        else:
            os_names = ", ".join(o.name for o in disk.detected_oses)
            strategy = resolve_dual_boot_esp_strategy(self._plan, self._probe)
            if strategy == "xbootldr":
                esp_note = "Existing ESP mounted at /efi untouched + 1 GiB /boot XBOOTLDR."
            elif self._plan.firmware == "bios":
                esp_note = "Installs GRUB with os-prober for existing OS."
            else:
                esp_note = "Keeps shared EFI unformatted."
            self._mode_subtitles["dual_boot"].set_label(f"Detected: {os_names}. {esp_note}")

        can_replace = bool(self._replace_candidates) and has_esp_if_uefi
        self._mode_buttons["replace"].set_sensitive(can_replace)
        if not self._replace_candidates:
            self._mode_subtitles["replace"].set_label("No partition >= 16 GiB available to replace.")
        elif not has_esp_if_uefi:
            self._mode_subtitles["replace"].set_label("Needs an existing EFI partition on this disk.")
        else:
            self._mode_subtitles["replace"].set_label("Format one existing partition for 02_OS.")

        if self._plan.mode == "dual_boot" and not can_dual:
            self._plan.mode = "erase"
        elif self._plan.mode == "replace" and not can_replace:
            self._plan.mode = "erase"

        self._reset_manual_specs(notify=False)
        self._configure_split_slider()

    def _reset_manual_specs(self, notify: bool = True) -> None:
        disk = self.current_disk()
        if disk is None:
            self._plan.manual_partitions = []
            return
        specs: list[ManualPartitionSpec] = []
        for p in disk.partitions:
            specs.append(
                ManualPartitionSpec(
                    action="keep",
                    dev_path=p.dev_path,
                    start_mib=p.start_mib,
                    size_mib=p.size_mib,
                    start_bytes=p.start_bytes,
                    size_bytes=p.size_bytes,
                    fs_type=p.fs_type,
                    mountpoint="/boot" if (p.is_esp and self._plan.firmware == "uefi") else None,
                    flags=list(p.flags),
                    encrypt=False,
                )
            )
        self._plan.manual_partitions = specs
        self._rebuild_manual_list()
        if notify:
            self._refresh_ui()

    def _on_disk_changed(self, row: Adw.ComboRow, _pspec) -> None:
        if self._syncing or self._probe is None:
            return
        idx = row.get_selected()
        if 0 <= idx < len(self._probe.disks):
            self._syncing = True
            try:
                self._apply_selected_disk(self._probe.disks[idx])
            finally:
                self._syncing = False
            self._refresh_ui()

    def _select_mode(self, mode: str) -> None:
        self._plan.mode = mode
        self._verified_shrink_key = None
        self._preflight_lbl.set_label("")
        self._refresh_ui()

    def _on_use_free_toggled(self, row: Adw.SwitchRow, _pspec) -> None:
        if self._syncing:
            return
        self._plan.use_free_space = row.get_active()
        self._verified_shrink_key = None
        self._refresh_ui()

    def _on_shrink_part_changed(self, row: Adw.ComboRow, _pspec) -> None:
        if self._syncing:
            return
        idx = row.get_selected()
        if 0 <= idx < len(self._dual_candidates):
            self._plan.dual_boot_partition = self._dual_candidates[idx].dev_path
            self._verified_shrink_key = None
            self._preflight_lbl.set_label("")
            self._configure_split_slider()
            self._refresh_ui()

    def _configure_split_slider(self) -> None:
        part = self._selected_dual_partition()
        if part is None or not part.resizable:
            self._plan.shrink_to_bytes = None
            return
        min_needed = dual_boot_min_required_bytes(self._plan, self._probe)
        min_keep = (part.used_bytes or 0) + MIN_OS_HEADROOM_BYTES
        max_keep = part.size_bytes - min_needed
        min_gib = max(10.0, min_keep / GIB)
        max_gib = max(min_gib, max_keep / GIB)
        self._syncing = True
        try:
            self._split_scale.set_range(min_gib, max(min_gib + 0.5, max_gib))
            default_keep = min(max_gib, max(min_gib, (min_gib + max_gib) / 2.0))
            self._split_scale.set_value(default_keep)
            self._plan.shrink_to_bytes = int(default_keep * GIB)
        finally:
            self._syncing = False
        self._verified_shrink_key = None
        self._update_split_labels()

    def _selected_dual_partition(self) -> PartitionInfo | None:
        for p in self._dual_candidates:
            if p.dev_path == self._plan.dual_boot_partition:
                return p
        return None

    def _on_split_changed(self, scale: Gtk.Scale) -> None:
        if self._syncing:
            return
        self._plan.shrink_to_bytes = int(round(scale.get_value()) * GIB)
        part = self._selected_dual_partition()
        if part is not None:
            min_needed = dual_boot_min_required_bytes(self._plan, self._probe)
            min_keep = (part.used_bytes or 0) + MIN_OS_HEADROOM_BYTES
            max_keep = part.size_bytes - min_needed
            self._plan.shrink_to_bytes = max(min_keep, min(max_keep, self._plan.shrink_to_bytes))
        self._verified_shrink_key = None
        self._preflight_lbl.set_label("")
        self._update_split_labels()
        self._update_bars()
        self._update_validation_hint()
        self._on_change()

    def _update_split_labels(self) -> None:
        part = self._selected_dual_partition()
        if part is None or self._plan.shrink_to_bytes is None:
            self._left_size_lbl.set_label("Existing OS: --")
            self._right_size_lbl.set_label("02_OS: --")
            return
        keep = self._plan.shrink_to_bytes
        freed = max(0, part.size_bytes - keep)
        name = part.detected_os or part.label or part.dev_path
        self._left_size_lbl.set_label(f"{name}: {format_bytes(keep)}")
        if dual_boot_needs_extra_boot_partition(self._plan, self._probe):
            root_part = max(0, freed - XBOOTLDR_SIZE_MIB * MIB)
            self._right_size_lbl.set_label(f"02_OS: {format_bytes(root_part)} + 1 GiB /boot")
        else:
            self._right_size_lbl.set_label(f"02_OS: {format_bytes(freed)}")

    @property
    def verified_shrink_key(self) -> tuple[str, int] | None:
        return self._verified_shrink_key

    def _on_verify_shrink_clicked(self, _btn) -> None:
        part = self._selected_dual_partition()
        if part is None or self._plan.shrink_to_bytes is None:
            return
        target_b = int(self._plan.shrink_to_bytes)
        dev = part.dev_path
        self._preflight_btn.set_sensitive(False)
        self._preflight_lbl.set_label("Checking filesystem (read-only)...")

        def _done(ok: bool, msg: str) -> None:
            self._preflight_btn.set_sensitive(True)
            self._preflight_lbl.set_label(f"✓ {msg}" if ok else f"⚠ {msg}")
            if ok and self._plan.dual_boot_partition == dev and self._plan.shrink_to_bytes == target_b:
                self._verified_shrink_key = (dev, target_b)
            else:
                self._verified_shrink_key = None

        self._on_preflight_resize(dev, target_b, _done)

    def _on_replace_changed(self, row: Adw.ComboRow, _pspec) -> None:
        if self._syncing:
            return
        idx = row.get_selected()
        if 0 <= idx < len(self._replace_candidates):
            p = self._replace_candidates[idx]
            self._plan.replace_partition = p.dev_path
            self._plan.replace_partition_start_bytes = p.start_bytes
            self._plan.replace_partition_size_bytes = p.size_bytes
            self._refresh_ui()

    def _on_fs_changed(self, row: Adw.ComboRow, _pspec) -> None:
        self._plan.filesystem = "btrfs" if row.get_selected() == 1 else "ext4"
        self._update_bars()
        self._on_change()

    def _on_gfx_changed(self, row: Adw.ComboRow, _pspec) -> None:
        idx = row.get_selected()
        if 0 <= idx < len(self._gfx_codes):
            self._plan.gfx_driver = self._gfx_codes[idx]
            if self._probe is not None and self._probe.gpu_summary:
                resolved = resolve_gfx_driver(self._plan, self._probe)
                self._gfx_row.set_subtitle(esc(f"Detected: {self._probe.gpu_summary} · Selected: {resolved}"))
            self._on_change()

    def _on_luks_toggled(self, exp: Adw.ExpanderRow, _pspec) -> None:
        self._plan.encrypt_luks = exp.get_enable_expansion()
        self._on_luks_text_changed()
        self._update_bars()

    def _on_luks_text_changed(self, *_args) -> None:
        p1 = self._luks_pass.get_text()
        p2 = self._luks_confirm.get_text()
        self._luks_meter.update(p1)
        if self._plan.encrypt_luks:
            self._plan.luks_passphrase = p1
            if not p1:
                self._luks_err.set_label("Enter an encryption passphrase (at least 8 characters).")
                self._luks_err.set_visible(True)
            elif len(p1) < MIN_LUKS_PASSPHRASE_LEN:
                self._luks_err.set_label(f"Passphrase must be at least {MIN_LUKS_PASSPHRASE_LEN} characters.")
                self._luks_err.set_visible(True)
            elif p1 != p2:
                self._luks_err.set_label("Encryption passphrases do not match.")
                self._luks_err.set_visible(True)
            else:
                self._luks_err.set_visible(False)
        else:
            self._plan.luks_passphrase = ""
            self._luks_err.set_visible(False)
        self._on_change()

    def luks_confirmed_ok(self) -> bool:
        if not self._plan.encrypt_luks:
            return True
        p1 = self._luks_pass.get_text()
        p2 = self._luks_confirm.get_text()
        return len(p1) >= MIN_LUKS_PASSPHRASE_LEN and p1 == p2

    def _rebuild_manual_list(self) -> None:
        while (child := self._manual_list.get_first_child()) is not None:
            self._manual_list.remove(child)
        disk = self.current_disk()
        if disk is None:
            return
        existing_map = {p.dev_path: p for p in disk.partitions}
        if not self._plan.manual_partitions:
            empty = make_action_row(
                Adw,
                "No partitions defined yet",
                "Click 'New Partition' to create an EFI (/boot) and root (/) layout.",
            )
            empty.set_activatable(False)
            self._manual_list.append(empty)
            return

        for idx, spec in enumerate(self._plan.manual_partitions):
            name = spec.dev_path or f"New @ {spec.start_mib} MiB"
            sub = (
                f"{spec.action.upper()} · {spec.fs_type or 'unformatted'} · "
                f"{format_bytes(spec.size_mib * MIB)}"
                + (f" · mount {spec.mountpoint}" if spec.mountpoint else "")
                + (" · LUKS2" if spec.encrypt else "")
            )
            row = make_action_row(Adw, name, sub)
            edit_btn = Gtk.Button(label="Edit")
            edit_btn.set_valign(Gtk.Align.CENTER)
            edit_btn.connect(
                "clicked",
                lambda _b, i=idx: self._open_manual_editor(i, existing_map.get(self._plan.manual_partitions[i].dev_path or "")),
            )
            row.add_suffix(edit_btn)
            if spec.action == "create":
                rm_btn = Gtk.Button(icon_name="user-trash-symbolic")
                rm_btn.add_css_class("flat")
                rm_btn.set_valign(Gtk.Align.CENTER)
                rm_btn.connect("clicked", lambda _b, i=idx: self._remove_manual_spec(i))
                row.add_suffix(rm_btn)
            self._manual_list.append(row)

    def _on_manual_add(self, _btn) -> None:
        disk = self.current_disk()
        if disk is None:
            return

        def _saved(new_spec: ManualPartitionSpec) -> None:
            self._plan.manual_partitions.append(new_spec)
            self._plan.manual_partitions.sort(key=lambda s: s.start_mib)
            self._rebuild_manual_list()
            self._refresh_ui()

        dlg = ManualPartitionDialog(disk, None, None, _saved)
        dlg.present(self.get_root())

    def _open_manual_editor(self, idx: int, existing_part: PartitionInfo | None) -> None:
        disk = self.current_disk()
        if disk is None or not (0 <= idx < len(self._plan.manual_partitions)):
            return

        def _saved(updated: ManualPartitionSpec) -> None:
            self._plan.manual_partitions[idx] = updated
            self._rebuild_manual_list()
            self._refresh_ui()

        dlg = ManualPartitionDialog(disk, self._plan.manual_partitions[idx], existing_part, _saved)
        dlg.present(self.get_root())

    def _remove_manual_spec(self, idx: int) -> None:
        if 0 <= idx < len(self._plan.manual_partitions):
            self._plan.manual_partitions.pop(idx)
            self._rebuild_manual_list()
            self._refresh_ui()

    def _refresh_ui(self) -> None:
        for key, btn in self._mode_buttons.items():
            if key == self._plan.mode:
                btn.add_css_class("selected")
            else:
                btn.remove_css_class("selected")

        self._dual_box.set_visible(self._plan.mode == "dual_boot")
        self._replace_grp.set_visible(self._plan.mode == "replace")
        self._manual_box.set_visible(self._plan.mode == "manual")
        self._fs_row.set_visible(self._plan.mode != "manual")

        if self._plan.mode == "dual_boot":
            strategy = resolve_dual_boot_esp_strategy(self._plan, self._probe)
            if strategy == "xbootldr":
                self._dual_grp.set_description(
                    esc(
                        "Small existing ESP detected: mounted at /efi without formatting; "
                        "a new 1 GiB FAT32 /boot (XBOOTLDR) partition will hold 02_OS kernels."
                    )
                )
            elif self._plan.firmware == "bios":
                self._dual_grp.set_description(
                    esc("Legacy BIOS mode: installs GRUB with os-prober to preserve existing OS boot entries.")
                )
            else:
                self._dual_grp.set_description(
                    esc("Existing EFI System Partition is mounted at /boot without formatting.")
                )
            using_free = self._plan.use_free_space
            self._shrink_part_row.set_visible(not using_free)
            part = self._selected_dual_partition()
            show_slider = (not using_free) and (part is not None) and part.resizable
            self._slider_box.set_visible(show_slider)
            if not using_free and part is not None and not part.resizable:
                self._dual_warn.set_label(
                    part.resize_block_reason or f"{part.dev_path} cannot be resized automatically."
                )
                self._dual_warn.set_visible(True)
            else:
                self._dual_warn.set_visible(False)
            self._update_split_labels()

        self._update_bars()
        self._update_validation_hint()
        self._on_change()

    def _update_bars(self) -> None:
        disk = self.current_disk()
        if disk is None:
            self._before_bar.set_segments([])
            self._after_bar.set_segments([])
            return
        self._before_bar.set_segments(build_before_segments(disk), disk.size_bytes)

        root_kind = "o2os_luks" if self._plan.encrypt_luks else "o2os"
        root_label = "02_OS (LUKS2)" if self._plan.encrypt_luks else f"02_OS ({self._plan.filesystem})"
        after: list[BarSegment] = []

        if self._plan.mode == "erase":
            if self._plan.firmware == "uefi":
                esp_b = DEFAULT_ESP_SIZE_MIB * MIB
                after.append(BarSegment("EFI /boot", esp_b, "esp", "New FAT32 EFI System Partition"))
                after.append(BarSegment(root_label, max(MIB, disk.size_bytes - esp_b), root_kind, f"New {self._plan.filesystem} root", striped=self._plan.encrypt_luks))
            else:
                boot_b = BIOS_BOOT_SIZE_MIB * MIB
                after.append(BarSegment("/boot", boot_b, "esp", "New 1 GiB ext4 /boot for GRUB"))
                after.append(BarSegment(root_label, max(MIB, disk.size_bytes - boot_b), root_kind, f"New {self._plan.filesystem} root", striped=self._plan.encrypt_luks))

        elif self._plan.mode == "dual_boot":
            strategy = resolve_dual_boot_esp_strategy(self._plan, self._probe)
            needs_boot = dual_boot_needs_extra_boot_partition(self._plan, self._probe)
            boot_b = (XBOOTLDR_SIZE_MIB * MIB) if needs_boot else 0
            ordered = sorted(disk.partitions, key=lambda p: p.start_bytes)
            free_reg = disk.largest_free_region if self._plan.use_free_space else None
            cursor = 0
            placed = False

            def _append_new_o2os(region_bytes: int, note: str) -> None:
                if needs_boot and region_bytes > boot_b:
                    boot_lbl = "/boot (XBOOTLDR)" if strategy == "xbootldr" else "/boot"
                    after.append(BarSegment(boot_lbl, boot_b, "esp", "New 1 GiB /boot for 02_OS kernels"))
                    after.append(BarSegment(root_label, max(MIB, region_bytes - boot_b), root_kind, note, striped=self._plan.encrypt_luks))
                else:
                    after.append(BarSegment(root_label, region_bytes, root_kind, note, striped=self._plan.encrypt_luks))

            for p in ordered:
                gap = p.start_bytes - cursor
                if gap >= 64 * MIB:
                    if free_reg and not placed and abs(cursor - free_reg.start_bytes) < 4 * MIB:
                        _append_new_o2os(gap, "New partition in free space")
                        placed = True
                    else:
                        after.append(BarSegment("Free", gap, "free"))
                if p.is_esp:
                    esp_mp = "/efi" if strategy == "xbootldr" else "/boot"
                    after.append(BarSegment(f"EFI {esp_mp}", p.size_bytes, "esp", f"{p.dev_path} mounted {esp_mp} (unformatted)"))
                elif (not self._plan.use_free_space) and p.dev_path == self._plan.dual_boot_partition and p.resizable and self._plan.shrink_to_bytes:
                    keep = self._plan.shrink_to_bytes
                    freed = max(0, p.size_bytes - keep)
                    after.append(BarSegment(p.detected_os or p.label or "Existing", keep, "existing", f"{p.dev_path} shrunk"))
                    if freed > 0:
                        _append_new_o2os(freed, "New 02_OS root in freed space")
                        placed = True
                else:
                    after.append(BarSegment(p.detected_os or p.label or p.fs_type or f"Part {p.partn}", p.size_bytes, "existing" if p.detected_os else "other", f"{p.dev_path} untouched"))
                cursor = max(cursor, p.end_bytes)
            tail = disk.size_bytes - cursor
            if tail >= 64 * MIB:
                if free_reg and not placed:
                    _append_new_o2os(tail, "New partition in free space")
                else:
                    after.append(BarSegment("Free", tail, "free"))

        elif self._plan.mode == "replace":
            for p in sorted(disk.partitions, key=lambda x: x.start_bytes):
                if p.dev_path == self._plan.replace_partition:
                    after.append(BarSegment(root_label, p.size_bytes, root_kind, f"Replaces {p.dev_path}", striped=self._plan.encrypt_luks))
                elif p.is_esp:
                    after.append(BarSegment("EFI (kept)", p.size_bytes, "esp", f"{p.dev_path} kept unformatted"))
                else:
                    after.append(BarSegment(p.detected_os or p.label or p.fs_type or "Kept", p.size_bytes, "existing" if p.detected_os else "other"))

        elif self._plan.mode == "manual":
            for spec in sorted(self._plan.manual_partitions, key=lambda s: s.start_mib):
                sz = spec.size_mib * MIB
                if spec.action == "delete":
                    after.append(BarSegment("Deleted", sz, "delete", f"Delete {spec.dev_path}"))
                elif spec.mountpoint == "/":
                    after.append(BarSegment("02_OS /", sz, root_kind, f"{spec.action} {spec.fs_type}", striped=spec.encrypt or self._plan.encrypt_luks))
                elif spec.mountpoint in ("/boot", "/efi"):
                    after.append(BarSegment(spec.mountpoint, sz, "esp", f"{spec.action} {spec.fs_type}"))
                elif spec.action in ("create", "format"):
                    after.append(BarSegment(spec.mountpoint or (spec.fs_type or "New"), sz, "o2os", f"{spec.action} {spec.fs_type}"))
                else:
                    after.append(BarSegment(spec.dev_path or "Kept", sz, "existing", f"Keep {spec.fs_type or ''}"))
            used = sum(s.size_mib * MIB for s in self._plan.manual_partitions if s.action != "delete")
            if disk.size_bytes - used >= 64 * MIB:
                after.append(BarSegment("Free", disk.size_bytes - used, "free"))

        self._after_bar.set_segments(after, disk.size_bytes)

    def _update_validation_hint(self) -> None:
        if self._probe is None:
            return
        issues = validate_plan(self._plan, self._probe)
        disk_fields = {
            "mode", "filesystem", "target_disk", "shared_esp_path",
            "dual_boot_partition", "shrink_to_bytes", "replace_partition", "manual_partitions",
        }
        errs = [i.message for i in issues if i.severity == "error" and i.field in disk_fields]
        if errs:
            self._disk_issue_lbl.set_label(" • ".join(errs))
            self._disk_issue_lbl.set_visible(True)
        else:
            self._disk_issue_lbl.set_visible(False)

    def is_step_valid(self) -> bool:
        if self._probe is None or not self._probe.disks:
            return False
        if not self.luks_confirmed_ok():
            return False
        issues = validate_plan(self._plan, self._probe)
        disk_fields = {
            "mode", "filesystem", "target_disk", "shared_esp_path",
            "dual_boot_partition", "shrink_to_bytes", "replace_partition",
            "manual_partitions", "luks_passphrase",
        }
        return not any(i.severity == "error" and i.field in disk_fields for i in issues)


# ─────────────────────────────────────────────────────────────────────────────
# 6. Account & System Page
# ─────────────────────────────────────────────────────────────────────────────
class AccountPage(Gtk.Box):
    def __init__(self, plan: InstallPlan, on_change: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._plan = plan
        self._on_change = on_change
        self._username_manual = bool(plan.username)
        self._syncing = False

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        col.append(
            _page_heading(
                "Account & System",
                "Create your personal account and choose optional system extras.",
            )
        )

        acct_grp = make_group(Adw, title="Your Account")
        self._fullname_row = Adw.EntryRow(title=esc("Full name"))
        self._fullname_row.set_text(plan.full_name)
        self._fullname_row.connect("changed", self._on_fullname_changed)
        acct_grp.add(self._fullname_row)

        self._username_row = Adw.EntryRow(title=esc("Username (POSIX lowercase)"))
        self._username_row.set_text(plan.username)
        self._username_row.connect("changed", self._on_username_changed)
        acct_grp.add(self._username_row)

        self._hostname_row = Adw.EntryRow(title=esc("Computer name (hostname)"))
        self._hostname_row.set_text(plan.hostname or "02os")
        self._hostname_row.connect("changed", self._on_fields_changed)
        acct_grp.add(self._hostname_row)
        col.append(acct_grp)

        pw_grp = make_group(
            Adw,
            title="Password",
            description="Minimum 4 characters (8+ strongly recommended). Hashed with SHA-512 ($6$).",
        )
        self._pw_row = Adw.PasswordEntryRow(title=esc("Password"))
        self._pw_row.connect("changed", self._on_fields_changed)
        self._pw_confirm_row = Adw.PasswordEntryRow(title=esc("Confirm password"))
        self._pw_confirm_row.connect("changed", self._on_fields_changed)
        pw_grp.add(self._pw_row)
        pw_grp.add(self._pw_confirm_row)

        meter_row = Adw.PreferencesRow()
        meter_row.set_activatable(False)
        m_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        m_box.set_margin_top(6)
        m_box.set_margin_bottom(8)
        m_box.set_margin_start(14)
        m_box.set_margin_end(14)
        self._meter = StrengthMeter()
        m_box.append(self._meter)
        meter_row.set_child(m_box)
        pw_grp.add(meter_row)
        col.append(pw_grp)

        opt_grp = make_group(Adw, title="Privileges & Packages")
        self._admin_row = make_switch_row(
            Adw,
            "Administrator (sudo)",
            "Allow this account to install software and manage system settings",
            active=plan.is_admin,
        )
        self._admin_row.connect("notify::active", self._on_fields_changed)
        opt_grp.add(self._admin_row)

        self._dev_row = make_switch_row(
            Adw,
            "Install Developer Tools",
            "Include compilers, SDKs, and the 02_OS developer package list (O2OS_DEVELOPER=1)",
            active=plan.install_developer_tools,
        )
        self._dev_row.connect("notify::active", self._on_fields_changed)
        opt_grp.add(self._dev_row)
        col.append(opt_grp)

        self._err_lbl = Gtk.Label(label="", xalign=0, wrap=True)
        self._err_lbl.add_css_class("danger-box")
        self._err_lbl.set_visible(False)
        col.append(self._err_lbl)

        self._warn_lbl = Gtk.Label(label="", xalign=0, wrap=True)
        self._warn_lbl.add_css_class("caution-box")
        self._warn_lbl.set_visible(False)
        col.append(self._warn_lbl)

        self.append(_scroll_clamp(col, max_width=660))

    def _on_fullname_changed(self, row: Adw.EntryRow) -> None:
        self._plan.full_name = row.get_text()
        if not self._username_manual:
            suggested = suggest_username(self._plan.full_name)
            self._syncing = True
            try:
                self._username_row.set_text(suggested)
                self._plan.username = suggested
            finally:
                self._syncing = False
        self._on_fields_changed()

    def _on_username_changed(self, row: Adw.EntryRow) -> None:
        if not self._syncing:
            text = row.get_text()
            self._username_manual = bool(text)
        self._on_fields_changed()

    def _on_fields_changed(self, *_args) -> None:
        self._plan.full_name = self._fullname_row.get_text().strip()
        self._plan.username = self._username_row.get_text().strip()
        self._plan.hostname = self._hostname_row.get_text().strip()
        self._plan.password = self._pw_row.get_text()
        self._plan.is_admin = self._admin_row.get_active()
        self._plan.install_developer_tools = self._dev_row.get_active()

        self._meter.update(self._plan.password)
        errs = self._collect_errors()
        # Show validation messages once the user has started typing in any relevant field.
        touched = bool(self._plan.username or self._plan.password or self._pw_confirm_row.get_text())
        if errs and touched:
            self._err_lbl.set_label(" • ".join(errs))
            self._err_lbl.set_visible(True)
        else:
            self._err_lbl.set_visible(False)

        if not errs and MIN_PASSWORD_LEN <= len(self._plan.password) < 8:
            self._warn_lbl.set_label("Tip: Using 8 or more characters provides stronger account security.")
            self._warn_lbl.set_visible(True)
        else:
            self._warn_lbl.set_visible(False)
        self._on_change()

    def _collect_errors(self) -> list[str]:
        errs: list[str] = []
        if any(ch in self._plan.full_name for ch in (":", "\n", "\r", "\x00")):
            errs.append("Full name cannot contain ':' or line breaks.")
        u_err = validate_username(self._plan.username)
        if u_err:
            errs.append(u_err)
        h_err = validate_hostname(self._plan.hostname)
        if h_err:
            errs.append(h_err)
        pw = self._pw_row.get_text()
        pw2 = self._pw_confirm_row.get_text()
        if not pw:
            errs.append("Password is required.")
        elif len(pw) < MIN_PASSWORD_LEN:
            errs.append(f"Password must be at least {MIN_PASSWORD_LEN} characters.")
        elif pw != pw2:
            errs.append("Passwords do not match.")
        return errs

    def is_step_valid(self) -> bool:
        return not self._collect_errors()


# ─────────────────────────────────────────────────────────────────────────────
# 7. Review & Confirm Page
# ─────────────────────────────────────────────────────────────────────────────
class ReviewPage(Gtk.Box):
    def __init__(
        self,
        plan: InstallPlan,
        on_confirm_changed: Callable[[], None],
        on_preflight_resize: Callable[[str, int, Callable[[bool, str], None]], None] | None = None,
        on_refresh_network: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._plan = plan
        self._on_confirm_changed = on_confirm_changed
        self._on_preflight_resize = on_preflight_resize
        self._on_refresh_network = on_refresh_network
        self._require_typed_disk = False
        self._probe: HostProbe | None = None
        self._preflight_state: str = "na"  # "na" | "running" | "passed" | "failed"
        self._verified_shrink_key: tuple[str, int] | None = None
        self._preflight_seq = 0
        self._blocking_errors: list[str] = []

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        col.append(
            _page_heading(
                "Review & Confirm",
                "Check every detail carefully before writing changes to disk.",
            )
        )

        self._battery_banner = Adw.Banner()
        self._battery_banner.set_revealed(False)
        col.append(self._battery_banner)

        # Offline / pre-install blocker box
        self._blocker_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._blocker_box.add_css_class("danger-box")
        self._blocker_box.set_visible(False)
        self._blocker_lbl = Gtk.Label(label="", xalign=0, wrap=True)
        self._blocker_lbl.set_hexpand(True)
        self._blocker_wifi_btn = Gtk.Button(label="Open Wi-Fi Settings")
        self._blocker_wifi_btn.set_valign(Gtk.Align.CENTER)
        self._blocker_wifi_btn.connect("clicked", lambda _b: open_network_settings())
        self._blocker_recheck_btn = Gtk.Button(label="Recheck")
        self._blocker_recheck_btn.set_valign(Gtk.Align.CENTER)
        self._blocker_recheck_btn.connect("clicked", self._on_recheck_clicked)
        self._blocker_box.append(self._blocker_lbl)
        self._blocker_box.append(self._blocker_wifi_btn)
        self._blocker_box.append(self._blocker_recheck_btn)
        col.append(self._blocker_box)

        # Automatic read-only shrink preflight status box
        self._preflight_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._preflight_box.add_css_class("info-box")
        self._preflight_box.set_visible(False)
        self._preflight_status_lbl = Gtk.Label(label="", xalign=0, wrap=True)
        self._preflight_status_lbl.set_hexpand(True)
        self._preflight_retry_btn = Gtk.Button(label="Retry Check")
        self._preflight_retry_btn.set_valign(Gtk.Align.CENTER)
        self._preflight_retry_btn.set_visible(False)
        self._preflight_retry_btn.connect("clicked", lambda _b: self._start_auto_preflight())
        self._preflight_box.append(self._preflight_status_lbl)
        self._preflight_box.append(self._preflight_retry_btn)
        col.append(self._preflight_box)

        self._sim_note = Gtk.Label(
            label="Dry-Run Mode active: clicking Install runs a safe simulation and will NOT modify any disk.",
            xalign=0,
            wrap=True,
        )
        self._sim_note.add_css_class("info-box")
        self._sim_note.set_visible(False)
        col.append(self._sim_note)

        # Summary card
        self._summary_grp = make_group(Adw, title="System Summary")
        col.append(self._summary_grp)
        self._summary_rows: list[Adw.ActionRow] = []

        # Disk changes table
        self._actions_grp = make_group(
            Adw,
            title="Planned Disk Changes",
            description="All operations run only after you click Install 02_OS.",
        )
        col.append(self._actions_grp)
        self._action_rows: list[Adw.ActionRow] = []

        # Safety confirmation box
        confirm_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        confirm_box.add_css_class("setup-surface")

        self._typed_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._typed_prompt = Gtk.Label(label="", xalign=0, wrap=True)
        self._typed_prompt.add_css_class("danger-box")
        self._typed_entry = Gtk.Entry(placeholder_text="/dev/...")
        self._typed_entry.connect("changed", lambda _e: self._on_confirm_changed())
        self._typed_wrap.append(self._typed_prompt)
        self._typed_wrap.append(self._typed_entry)
        self._typed_wrap.set_visible(False)
        confirm_box.append(self._typed_wrap)

        self._confirm_check = Gtk.CheckButton(
            label="I confirm these changes and understand erased data cannot be recovered."
        )
        self._confirm_check.connect("toggled", lambda _c: self._on_confirm_changed())
        confirm_box.append(self._confirm_check)
        col.append(confirm_box)

        self.append(_scroll_clamp(col, max_width=720))

    def _on_recheck_clicked(self, _btn) -> None:
        if self._on_refresh_network is not None:
            self._on_refresh_network()
        if self._probe is not None:
            self.refresh(self._probe, verified_shrink=self._verified_shrink_key)

    def _start_auto_preflight(self) -> None:
        if self._on_preflight_resize is None:
            self._preflight_state = "passed"
            self._preflight_box.set_visible(False)
            self._on_confirm_changed()
            return
        dev = self._plan.dual_boot_partition
        target_b = self._plan.shrink_to_bytes
        if not dev or target_b is None:
            self._preflight_state = "failed"
            self._preflight_box.set_visible(True)
            self._preflight_box.remove_css_class("info-box")
            self._preflight_box.add_css_class("danger-box")
            self._preflight_status_lbl.set_label("Dual-boot shrink partition or target size is missing.")
            self._preflight_retry_btn.set_visible(False)
            self._on_confirm_changed()
            return

        self._preflight_seq += 1
        seq = self._preflight_seq
        self._preflight_state = "running"
        self._preflight_box.set_visible(True)
        self._preflight_box.remove_css_class("danger-box")
        self._preflight_box.add_css_class("info-box")
        self._preflight_retry_btn.set_visible(False)
        self._preflight_status_lbl.set_label(
            f"Running automatic read-only filesystem safety check on {dev} before enabling Install..."
        )
        self._on_confirm_changed()

        def _done(ok: bool, msg: str) -> None:
            if seq != self._preflight_seq:
                return
            if ok:
                self._preflight_state = "passed"
                self._verified_shrink_key = (dev, int(target_b))
                self._preflight_box.remove_css_class("danger-box")
                self._preflight_box.add_css_class("info-box")
                self._preflight_status_lbl.set_label(f"✓ Read-only shrink preflight passed: {msg}")
                self._preflight_retry_btn.set_visible(False)
            else:
                self._preflight_state = "failed"
                self._verified_shrink_key = None
                self._preflight_box.remove_css_class("info-box")
                self._preflight_box.add_css_class("danger-box")
                self._preflight_status_lbl.set_label(f"⚠ Shrink preflight blocked installation: {msg}")
                self._preflight_retry_btn.set_visible(True)
            self._on_confirm_changed()

        self._on_preflight_resize(dev, int(target_b), _done)

    def refresh(
        self,
        probe: HostProbe,
        *,
        verified_shrink: tuple[str, int] | None = None,
    ) -> None:
        # Reset confirmation whenever returning to Review so stale clicks never bypass safety.
        self._probe = probe
        self._confirm_check.set_active(False)
        self._typed_entry.set_text("")
        self._sim_note.set_visible(probe.is_simulated)

        if verified_shrink is not None:
            self._verified_shrink_key = verified_shrink

        issues = validate_plan(self._plan, probe, require_network=not probe.is_simulated)
        self._blocking_errors = [i.message for i in issues if i.severity == "error" and i.field in ("network", "power")]
        if self._blocking_errors:
            self._blocker_lbl.set_label(" • ".join(self._blocking_errors))
            self._blocker_wifi_btn.set_visible(any(i.field == "network" and i.severity == "error" for i in issues))
            self._blocker_box.set_visible(True)
        else:
            self._blocker_box.set_visible(False)

        if probe.on_ac is False and probe.battery_percent is not None and probe.battery_percent < 30:
            if (
                self._plan.mode == "dual_boot"
                and not self._plan.use_free_space
                and probe.battery_percent < MIN_DUAL_BOOT_BATTERY_PCT
            ):
                self._battery_banner.set_title(
                    f"Battery is at {probe.battery_percent}%. Connect AC power before resizing an existing OS partition."
                )
            else:
                self._battery_banner.set_title(
                    f"Battery is low ({probe.battery_percent}%). Connect AC power before installing."
                )
            self._battery_banner.set_revealed(True)
        else:
            self._battery_banner.set_revealed(False)

        for r in self._summary_rows:
            self._summary_grp.remove(r)
        self._summary_rows.clear()

        kb_val = self._plan.keyboard_layout + (
            f" ({self._plan.keyboard_variant})" if self._plan.keyboard_variant else ""
        )
        timeout = self._plan.resolved_bootloader_timeout()
        boot_val = (
            f"{'systemd-boot' if self._plan.firmware == 'uefi' else 'GRUB'} · "
            f"{timeout}s boot menu" + (" (hold Space anytime)" if timeout == 0 else " (dual-boot)")
        )
        acct_val = f"{self._plan.username}" + (
            f" ({self._plan.full_name})" if self._plan.full_name else ""
        ) + (" · Administrator" if self._plan.is_admin else " · Standard user")
        gfx_val = resolve_gfx_driver(self._plan, probe)
        sys_val = (
            f"Hostname: {self._plan.hostname} · GNOME Desktop · PipeWire · NetworkManager · ufw · zram"
            + (" · Developer Tools" if self._plan.install_developer_tools else "")
        )
        items = [
            ("Language & Locale", self._plan.locale),
            ("Keyboard", kb_val),
            ("Timezone", f"{self._plan.timezone} (NTP enabled)"),
            ("Account", acct_val),
            ("Graphics Driver", gfx_val),
            ("System", sys_val),
            ("Bootloader", boot_val),
        ]
        for title, value in items:
            row = make_action_row(Adw, title, value)
            row.set_activatable(False)
            self._summary_grp.add(row)
            self._summary_rows.append(row)

        for r in self._action_rows:
            self._actions_grp.remove(r)
        self._action_rows.clear()

        badge_css = {
            "DESTRUCTIVE": "badge-destructive",
            "RESIZE": "badge-resize",
            "KEEP": "badge-keep",
            "ENCRYPT": "badge-encrypt",
            "CREATE": "badge-create",
            "BOOT": "badge-boot",
            "INFO": "badge-keep",
        }
        for act in describe_actions(self._plan, host_probe=probe):
            row = make_action_row(Adw, act.target, act.description)
            row.set_activatable(False)
            badge = Gtk.Label(label=act.badge)
            badge.add_css_class("action-badge")
            badge.add_css_class(badge_css.get(act.badge, "badge-boot"))
            badge.set_valign(Gtk.Align.CENTER)
            row.add_prefix(badge)
            self._actions_grp.add(row)
            self._action_rows.append(row)

        disk = probe.find_disk(self._plan.target_disk)
        self._require_typed_disk = bool(
            self._plan.mode == "erase" and disk is not None and disk.detected_oses
        )
        if self._require_typed_disk and disk is not None:
            names = ", ".join(o.name for o in disk.detected_oses)
            self._typed_prompt.set_label(
                f"Existing OS detected ({names}) on {disk.dev_path}. "
                f"Type {disk.dev_path} below to confirm erasing the entire disk."
            )
            self._typed_entry.set_placeholder_text(disk.dev_path)
            self._typed_wrap.set_visible(True)
        else:
            self._typed_wrap.set_visible(False)

        # Automatic read-only shrink preflight before enabling Install on dual-boot shrink!
        needs_shrink = self._plan.mode == "dual_boot" and not self._plan.use_free_space
        if needs_shrink:
            cur_key = (
                (self._plan.dual_boot_partition, int(self._plan.shrink_to_bytes))
                if self._plan.dual_boot_partition and self._plan.shrink_to_bytes is not None
                else None
            )
            if cur_key is not None and cur_key == self._verified_shrink_key:
                self._preflight_state = "passed"
                self._preflight_box.set_visible(True)
                self._preflight_box.remove_css_class("danger-box")
                self._preflight_box.add_css_class("info-box")
                self._preflight_status_lbl.set_label(
                    f"✓ Partition {cur_key[0]} verified clean and safe to shrink (read-only)."
                )
                self._preflight_retry_btn.set_visible(False)
            else:
                self._start_auto_preflight()
                return
        else:
            self._preflight_state = "na"
            self._preflight_box.set_visible(False)

        self._on_confirm_changed()

    def is_confirmed(self) -> bool:
        if self._blocking_errors:
            return False
        if self._preflight_state in ("running", "failed"):
            return False
        if not self._confirm_check.get_active():
            return False
        if self._require_typed_disk:
            return self._typed_entry.get_text().strip() == self._plan.target_disk
        return True

    def blocking_hint(self) -> str:
        if self._blocking_errors:
            return self._blocking_errors[0]
        if self._preflight_state == "running":
            return "Waiting for automatic read-only shrink preflight check..."
        if self._preflight_state == "failed":
            return "Shrink preflight failed — resolve the issue or return to Disk step."
        return "Confirm the changes above to enable installation."


# ─────────────────────────────────────────────────────────────────────────────
# 8. Installing Page
# ─────────────────────────────────────────────────────────────────────────────
class InstallingPage(Gtk.Box):
    _STAGES: tuple[tuple[str, str], ...] = (
        ("prepare", "Prepare disks"),
        ("base", "Base system"),
        ("desktop", "Desktop & apps"),
        ("bootloader", "Bootloader & splash"),
        ("verify", "Verify"),
    )

    def __init__(
        self,
        on_back_to_review: Callable[[], None],
        on_retry: Callable[[], None],
        on_toast: Callable[[str], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_toast = on_toast
        self._start_ts = 0.0
        self._timer_id = 0
        self._slide_timer_id = 0
        self._slide_idx = 0
        self._log_lines: list[str] = []
        self._stage_dots: dict[str, Gtk.Label] = {}
        self._stage_labels: dict[str, Gtk.Label] = {}
        self._stage_lines: list[Gtk.Box] = []

        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        col.append(
            _page_heading(
                "Installing 02_OS",
                "Sit back while 02_OS sets up your system. Keep power connected until installation finishes.",
            )
        )

        # 5-stage visual stepper
        stepper = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        stepper.set_halign(Gtk.Align.CENTER)
        stepper.add_css_class("setup-surface")
        for idx, (key, title) in enumerate(self._STAGES):
            item = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            item.set_valign(Gtk.Align.CENTER)
            dot = Gtk.Label(label=str(idx + 1))
            dot.add_css_class("step-dot")
            lbl = Gtk.Label(label=title)
            lbl.add_css_class("step-label")
            item.append(dot)
            item.append(lbl)
            stepper.append(item)
            self._stage_dots[key] = dot
            self._stage_labels[key] = lbl
            if idx < len(self._STAGES) - 1:
                ln = Gtk.Box()
                ln.add_css_class("step-line")
                ln.set_valign(Gtk.Align.CENTER)
                stepper.append(ln)
                self._stage_lines.append(ln)
        col.append(stepper)

        # Progress bar + status + elapsed timer
        prog_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        prog_box.add_css_class("setup-surface")
        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._status_lbl = Gtk.Label(label="Preparing installation...", xalign=0, wrap=True)
        self._status_lbl.add_css_class("mode-card-title")
        self._status_lbl.set_hexpand(True)
        self._pct_lbl = Gtk.Label(label="0%", xalign=1)
        self._pct_lbl.add_css_class("mono-value")
        top_row.append(self._status_lbl)
        top_row.append(self._pct_lbl)
        prog_box.append(top_row)

        self._bar = Gtk.ProgressBar()
        self._bar.add_css_class("install-progress")
        prog_box.append(self._bar)

        self._elapsed_lbl = Gtk.Label(label="Elapsed: 00:00", xalign=1)
        self._elapsed_lbl.add_css_class("dim-meta")
        prog_box.append(self._elapsed_lbl)
        col.append(prog_box)

        # Rotating feature highlight card
        self._slide_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._slide_card.add_css_class("slide-card")
        s_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._slide_icon = Gtk.Image.new_from_icon_name("weather-clear-night-symbolic")
        self._slide_icon.set_pixel_size(22)
        self._slide_eyebrow = Gtk.Label(label="DESIGN", xalign=0)
        self._slide_eyebrow.add_css_class("status-pill")
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        prev_btn = Gtk.Button(icon_name="go-previous-symbolic")
        prev_btn.add_css_class("flat")
        prev_btn.connect("clicked", lambda _b: self._step_slide(-1))
        next_btn = Gtk.Button(icon_name="go-next-symbolic")
        next_btn.add_css_class("flat")
        next_btn.connect("clicked", lambda _b: self._step_slide(1))
        s_head.append(self._slide_icon)
        s_head.append(self._slide_eyebrow)
        s_head.append(spacer)
        s_head.append(prev_btn)
        s_head.append(next_btn)
        self._slide_card.append(s_head)

        self._slide_title = Gtk.Label(label="", xalign=0, wrap=True)
        self._slide_title.add_css_class("slide-title")
        self._slide_body = Gtk.Label(label="", xalign=0, wrap=True)
        self._slide_body.add_css_class("slide-body")
        self._slide_card.append(self._slide_title)
        self._slide_card.append(self._slide_body)
        col.append(self._slide_card)
        self._render_slide()

        # Error state box (hidden unless failure occurs)
        self._error_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._error_box.add_css_class("danger-box")
        self._error_box.set_visible(False)
        err_title = Gtk.Label(label="Installation could not complete", xalign=0)
        err_title.add_css_class("mode-card-title")
        self._error_detail = Gtk.Label(label="", xalign=0, wrap=True)
        err_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        back_btn = Gtk.Button(label="Back to Review")
        back_btn.connect("clicked", lambda _b: on_back_to_review())
        retry_btn = Gtk.Button(label="Retry")
        retry_btn.add_css_class("accent-button")
        retry_btn.connect("clicked", lambda _b: on_retry())
        save_diag_btn = Gtk.Button(label="Save Diagnostic Log")
        save_diag_btn.connect("clicked", lambda _b: self._on_save_log())
        err_btns.append(back_btn)
        err_btns.append(save_diag_btn)
        err_btns.append(retry_btn)
        self._error_box.append(err_title)
        self._error_box.append(self._error_detail)
        self._error_box.append(err_btns)
        col.append(self._error_box)

        # Expandable live redacted log drawer
        self._log_expander = Gtk.Expander(label="View live installation log (redacted)")
        log_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        log_wrap.set_margin_top(8)

        log_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        log_actions.set_halign(Gtk.Align.END)
        copy_btn = Gtk.Button(label="Copy Log")
        copy_btn.connect("clicked", lambda _b: self._on_copy_log())
        save_btn = Gtk.Button(label="Save Log")
        save_btn.connect("clicked", lambda _b: self._on_save_log())
        log_actions.append(copy_btn)
        log_actions.append(save_btn)
        log_wrap.append(log_actions)

        self._log_buf = Gtk.TextBuffer()
        self._log_view = Gtk.TextView(buffer=self._log_buf, editable=False, cursor_visible=False)
        self._log_view.set_monospace(True)
        self._log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._log_view.add_css_class("log-view")

        self._log_scroll = Gtk.ScrolledWindow()
        self._log_scroll.set_min_content_height(210)
        self._log_scroll.set_child(self._log_view)
        log_wrap.append(self._log_scroll)

        self._log_expander.set_child(log_wrap)
        col.append(self._log_expander)

        self.append(_scroll_clamp(col, max_width=760))

    def begin(self) -> None:
        self.stop_timers()
        self._log_lines.clear()
        self._log_buf.set_text("")
        self._error_box.set_visible(False)
        self._slide_card.set_visible(True)
        self._log_expander.set_expanded(False)
        self._start_ts = time.monotonic()
        self._elapsed_lbl.set_label("Elapsed: 00:00")
        self.set_stage("prepare", 2, "Preparing installation...")
        self._timer_id = GLib.timeout_add_seconds(1, self._tick_elapsed)
        self._slide_timer_id = GLib.timeout_add_seconds(9, self._auto_advance_slide)

    def stop_timers(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        if self._slide_timer_id:
            GLib.source_remove(self._slide_timer_id)
            self._slide_timer_id = 0

    def _tick_elapsed(self) -> bool:
        secs = max(0, int(time.monotonic() - self._start_ts))
        self._elapsed_lbl.set_label(f"Elapsed: {secs // 60:02d}:{secs % 60:02d}")
        return True

    def _auto_advance_slide(self) -> bool:
        self._step_slide(1)
        return True

    def _step_slide(self, delta: int) -> None:
        self._slide_idx = (self._slide_idx + delta) % len(INSTALL_SLIDES)
        self._render_slide()

    def _render_slide(self) -> None:
        slide = INSTALL_SLIDES[self._slide_idx]
        self._slide_icon.set_from_icon_name(slide["icon"])
        self._slide_eyebrow.set_label(
            f"{slide['eyebrow']}  ·  {self._slide_idx + 1}/{len(INSTALL_SLIDES)}"
        )
        self._slide_title.set_label(slide["title"])
        self._slide_body.set_label(slide["body"])

    def set_stage(self, stage: str, percent: int, message: str) -> None:
        keys = [k for k, _ in self._STAGES]
        active_idx = len(keys) if stage == "complete" else (keys.index(stage) if stage in keys else 0)
        for idx, key in enumerate(keys):
            dot = self._stage_dots[key]
            lbl = self._stage_labels[key]
            dot.remove_css_class("active")
            dot.remove_css_class("done")
            lbl.remove_css_class("active")
            lbl.remove_css_class("done")
            if idx < active_idx:
                dot.add_css_class("done")
                dot.set_label("✓")
                lbl.add_css_class("done")
            elif idx == active_idx:
                dot.add_css_class("active")
                dot.set_label(str(idx + 1))
                lbl.add_css_class("active")
            else:
                dot.set_label(str(idx + 1))
        for idx, line in enumerate(self._stage_lines):
            line.remove_css_class("done")
            if idx < active_idx:
                line.add_css_class("done")

        clamped = max(0, min(100, int(percent)))
        self._bar.set_fraction(clamped / 100.0)
        self._pct_lbl.set_label(f"{clamped}%")
        if message:
            self._status_lbl.set_label(message)

    def append_log(self, line: str) -> None:
        self._log_lines.append(line)
        end_it = self._log_buf.get_end_iter()
        self._log_buf.insert(end_it, line + "\n")
        vadj = self._log_scroll.get_vadjustment()
        vadj.set_value(max(0.0, vadj.get_upper() - vadj.get_page_size()))

    def show_error(self, message: str) -> None:
        self.stop_timers()
        self._slide_card.set_visible(False)
        self._error_detail.set_label(message or "An unexpected error occurred during installation.")
        self._error_box.set_visible(True)
        self._log_expander.set_expanded(True)

    def _on_copy_log(self) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set("\n".join(self._log_lines) + "\n")
            self._on_toast("Redacted log copied to clipboard.")

    def _on_save_log(self) -> None:
        dialog = Gtk.FileDialog(title="Save Redacted Installation Log")
        dialog.set_initial_name("02os-setup-log.txt")
        root = self.get_root()

        def _finish(dlg, result):
            try:
                gfile = dlg.save_finish(result)
            except GLib.Error:
                return
            if gfile is None:
                return
            path = gfile.get_path()
            if path:
                try:
                    Path(path).write_text("\n".join(self._log_lines) + "\n", encoding="utf-8")
                    self._on_toast(f"Saved log to {Path(path).name}.")
                except OSError as exc:
                    self._on_toast(f"Could not save log: {exc}")

        dialog.save(root if isinstance(root, Gtk.Window) else None, None, _finish)


# ─────────────────────────────────────────────────────────────────────────────
# 9. Complete Page
# ─────────────────────────────────────────────────────────────────────────────
class CompletePage(Gtk.Box):
    def __init__(self, on_continue_testing: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        outer.set_halign(Gtk.Align.CENTER)
        outer.set_valign(Gtk.Align.CENTER)
        outer.set_vexpand(True)

        badge = Gtk.Box()
        badge.set_halign(Gtk.Align.CENTER)
        badge.set_valign(Gtk.Align.CENTER)
        badge.add_css_class("complete-badge")
        check = Gtk.Image.new_from_icon_name("emblem-ok-symbolic")
        check.set_pixel_size(40)
        check.set_halign(Gtk.Align.CENTER)
        check.set_valign(Gtk.Align.CENTER)
        check.set_hexpand(True)
        check.set_vexpand(True)
        badge.append(check)
        outer.append(badge)

        self._title = Gtk.Label(label="02_OS is Ready")
        self._title.add_css_class("hero-title")
        self._summary = Gtk.Label(
            label="Installation completed cleanly. Restart your computer and remove the live USB installation medium when prompted.",
            wrap=True,
            justify=Gtk.Justification.CENTER,
        )
        self._summary.set_max_width_chars(56)
        self._summary.add_css_class("hero-subtitle")
        outer.append(self._title)
        outer.append(self._summary)

        tip = Gtk.Label(
            label="Tip: Remove your live USB drive during reboot so firmware starts directly into your new 02_OS installation. First-boot setup will guide you through themes 01, 02, and 03.",
            xalign=0,
            wrap=True,
        )
        tip.add_css_class("info-box")
        tip.set_max_width_chars(62)
        outer.append(tip)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        btn_row.set_halign(Gtk.Align.CENTER)
        btn_row.set_margin_top(8)

        cont_btn = Gtk.Button(label="Continue Testing")
        cont_btn.connect("clicked", lambda _b: on_continue_testing())

        self._reboot_btn = Gtk.Button(label="Restart Now")
        self._reboot_btn.add_css_class("accent-button")
        self._reboot_btn.connect("clicked", self._on_reboot)

        btn_row.append(cont_btn)
        btn_row.append(self._reboot_btn)
        outer.append(btn_row)

        self.append(_scroll_clamp(outer, max_width=640))

    def set_result(self, plan: InstallPlan, dry_run: bool) -> None:
        if dry_run:
            self._title.set_label("Dry-Run Succeeded")
            self._summary.set_label(
                f"Validated configuration for {plan.target_disk} ({plan.mode}, {plan.filesystem}) "
                "without modifying any disks."
            )
            self._reboot_btn.set_sensitive(False)
            self._reboot_btn.set_tooltip_text("Disabled in dry-run simulation mode")
        else:
            self._title.set_label("02_OS is Installed")
            self._summary.set_label(
                f"Installed cleanly onto {plan.target_disk} for account '{plan.username}'. "
                "Restart now and remove your live USB drive."
            )
            self._reboot_btn.set_sensitive(True)
            self._reboot_btn.set_tooltip_text("Restart into your newly installed 02_OS")

    @staticmethod
    def _on_reboot(_btn) -> None:
        if shutil.which("systemctl"):
            subprocess.Popen(
                ["systemctl", "reboot"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
