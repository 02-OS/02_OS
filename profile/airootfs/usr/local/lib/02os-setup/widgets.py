# SPDX-License-Identifier: GPL-3.0-only
"""Custom GTK4/Libadwaita widgets for 02 Setup."""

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
    "o2os": (0.055, 0.647, 0.914),       # cyan #0ea5e9
    "o2os_luks": (0.220, 0.741, 0.973),  # bright sky #38bdf8
    "delete": (0.957, 0.247, 0.369),     # coral #f43f5e
    "other": (0.392, 0.455, 0.545),      # slate #64748b
    "free": (0.118, 0.161, 0.231),       # dark slate #1e293b
}

SEGMENT_HEX: dict[str, str] = {
    "esp": "#f59e0b",
    "existing": "#6366f1",
    "o2os": "#0ea5e9",
    "o2os_luks": "#38bdf8",
    "delete": "#f43f5e",
    "other": "#64748b",
    "free": "#1e293b",
}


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

    # Fallback pure-Cairo vector drawing (works even if SVG loader is unavailable).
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


class StepIndicator(Gtk.Box):
    """Compact horizontal numbered progress stepper for guided wizard pages."""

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


class PartitionBarWidget(Gtk.Box):
    """Proportional Cairo-rendered disk partition bar with tooltips and legend."""

    def __init__(self, caption: str) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._segments: list[BarSegment] = []
        self._hit_boxes: list[tuple[float, float, BarSegment]] = []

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
        self._area.set_content_height(34)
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
            rgb = SEGMENT_COLORS.get(seg.kind, SEGMENT_COLORS["other"])
            swatch.set_draw_func(self._draw_swatch, rgb)
            text = f"{seg.label} ({format_bytes(seg.size_bytes)})"
            lbl = Gtk.Label(label=text, xalign=0)
            lbl.add_css_class("partition-legend-label")
            row.append(swatch)
            row.append(lbl)
            self._legend.append(row)

    @staticmethod
    def _draw_swatch(_area, cr, w, h, rgb):
        cr.set_source_rgb(*rgb)
        cr.rectangle(0, 0, w, h)
        cr.fill()

    def _on_draw(self, _area, cr, width: int, height: int) -> None:
        self._hit_boxes = []
        if width <= 4 or height <= 4:
            return
        radius = 8.0
        # Rounded clip frame
        cr.new_sub_path()
        cr.arc(width - radius, radius, radius, -math.pi / 2, 0)
        cr.arc(width - radius, height - radius, radius, 0, math.pi / 2)
        cr.arc(radius, height - radius, radius, math.pi / 2, math.pi)
        cr.arc(radius, radius, radius, math.pi, 3 * math.pi / 2)
        cr.close_path()
        cr.save()
        cr.clip()

        # Background fill
        cr.set_source_rgb(0.09, 0.12, 0.18)
        cr.rectangle(0, 0, width, height)
        cr.fill()

        total = sum(s.size_bytes for s in self._segments)
        if total > 0:
            # Give tiny segments (e.g. 512 MiB ESP on 1 TiB disk) at least 10 px visibility.
            raw_widths = [max(10.0, (s.size_bytes / total) * width) for s in self._segments]
            scale = width / sum(raw_widths) if sum(raw_widths) > 0 else 1.0
            widths = [rw * scale for rw in raw_widths]

            x = 0.0
            for idx, (seg, seg_w) in enumerate(zip(self._segments, widths)):
                rgb = SEGMENT_COLORS.get(seg.kind, SEGMENT_COLORS["other"])
                cr.set_source_rgb(*rgb)
                cr.rectangle(x, 0, seg_w, height)
                cr.fill()

                if seg.striped:
                    cr.save()
                    cr.rectangle(x, 0, seg_w, height)
                    cr.clip()
                    cr.set_source_rgba(1.0, 1.0, 1.0, 0.22)
                    cr.set_line_width(2.0)
                    step = 8.0
                    pos = x - height
                    while pos < x + seg_w + height:
                        cr.move_to(pos, height)
                        cr.line_to(pos + height, 0)
                        pos += step
                    cr.stroke()
                    cr.restore()

                # Subtle divider line between segments
                if idx > 0:
                    cr.set_source_rgba(0.04, 0.06, 0.09, 0.9)
                    cr.set_line_width(1.5)
                    cr.move_to(x, 0)
                    cr.line_to(x, height)
                    cr.stroke()

                # Inline label when segment is wide enough
                if seg_w >= 68:
                    cr.select_font_face("Inter", 0, 1)
                    cr.set_font_size(10.5)
                    text = seg.label if seg_w < 116 else f"{seg.label} · {format_bytes(seg.size_bytes)}"
                    ext = cr.text_extents(text)
                    if ext.width + 12 <= seg_w:
                        if seg.kind in ("o2os", "o2os_luks", "esp"):
                            cr.set_source_rgb(0.03, 0.07, 0.12)
                        else:
                            cr.set_source_rgba(0.95, 0.97, 1.0, 0.92)
                        tx = x + (seg_w - ext.width) / 2.0
                        ty = (height + ext.height) / 2.0 - 1.0
                        cr.move_to(tx, ty)
                        cr.show_text(text)

                self._hit_boxes.append((x, x + seg_w, seg))
                x += seg_w

        cr.restore()
        # Crisp outer border
        cr.new_sub_path()
        cr.arc(width - radius, radius, radius, -math.pi / 2, 0)
        cr.arc(width - radius, height - radius, radius, 0, math.pi / 2)
        cr.arc(radius, height - radius, radius, math.pi / 2, math.pi)
        cr.arc(radius, radius, radius, math.pi, 3 * math.pi / 2)
        cr.close_path()
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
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
    """Live password/passphrase strength bar with semantic coloring."""

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.set_valign(Gtk.Align.CENTER)
        self.set_margin_top(4)
        self.set_margin_bottom(2)

        self._bar = Gtk.ProgressBar()
        self._bar.set_hexpand(True)
        self._bar.set_valign(Gtk.Align.CENTER)
        self._bar.add_css_class("strength-bar")
        self._lbl = Gtk.Label(label="", xalign=1)
        self._lbl.add_css_class("dim-meta")
        self._lbl.set_size_request(56, -1)
        self.append(self._bar)
        self.append(self._lbl)

    def update(self, secret: str) -> None:
        frac, text, css = score_password_strength(secret)
        self._bar.set_fraction(frac)
        self._lbl.set_label(text)
        for cls in ("strength-empty", "strength-weak", "strength-fair", "strength-good", "strength-strong"):
            self._bar.remove_css_class(cls)
        self._bar.add_css_class(css)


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

        # Action row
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

        # Start / Size MiB rows (editable only when creating)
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

        # Filesystem
        init_fs = (spec.fs_type if spec else (existing_part.fs_type if existing_part else "ext4")) or ""
        if init_fs not in self._FS_OPTIONS:
            init_fs = "ext4"
        self._fs_row = make_combo_row(Adw, "Filesystem")
        self._fs_row.set_model(Gtk.StringList.new(list(self._FS_LABELS)))
        self._fs_row.set_selected(self._FS_OPTIONS.index(init_fs))
        grp.add(self._fs_row)

        # Mountpoint
        init_mp = (spec.mountpoint if spec else "") or ""
        if init_mp not in self._MOUNT_OPTIONS:
            init_mp = ""
        self._mp_row = make_combo_row(Adw, "Mount point")
        self._mp_row.set_model(Gtk.StringList.new(list(self._MOUNT_LABELS)))
        self._mp_row.set_selected(self._MOUNT_OPTIONS.index(init_mp))
        grp.add(self._mp_row)

        # Flags & encryption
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
