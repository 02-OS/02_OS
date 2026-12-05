# SPDX-License-Identifier: GPL-3.0-only
"""Styling, SVG emblem fallback, and Pango-safe markup helpers for 02 Setup."""

from __future__ import annotations

import html
from pathlib import Path

LOGO_PATH = Path("/usr/share/pixmaps/02os-logo.svg")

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

APP_CSS = """
.setup-window {
  background-color: #0b0f17;
  background-image: radial-gradient(circle at 50% 0%, alpha(#0ea5e9, 0.14), transparent 58%);
  color: #e2e8f0;
  font-family: "Inter", sans-serif;
}

.setup-header {
  background-color: alpha(#0b0f17, 0.85);
  border-bottom: 1px solid alpha(#ffffff, 0.06);
  box-shadow: none;
}

.setup-footer {
  background-color: alpha(#0f1520, 0.94);
  border-top: 1px solid alpha(#ffffff, 0.08);
  padding: 12px 24px;
}

.portal-halo {
  padding: 20px 26px;
  border-radius: 28px;
  background-image: radial-gradient(circle at 50% 50%, alpha(#38bdf8, 0.22), alpha(#0ea5e9, 0.04) 68%, transparent 100%);
  border: 1px solid alpha(#38bdf8, 0.22);
}

.hero-title {
  font-size: 30px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: #f8fafc;
}

.hero-subtitle {
  font-size: 14px;
  color: alpha(#cbd5e1, 0.84);
}

.page-title {
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.015em;
  color: #f8fafc;
}

.page-subtitle {
  font-size: 13px;
  color: alpha(#cbd5e1, 0.78);
}

.status-pill {
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.03em;
  background-color: alpha(#38bdf8, 0.14);
  color: #38bdf8;
  border: 1px solid alpha(#38bdf8, 0.30);
}

.status-pill-muted {
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background-color: alpha(#94a3b8, 0.14);
  color: #cbd5e1;
  border: 1px solid alpha(#94a3b8, 0.24);
}

.status-pill-warn {
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: alpha(#f59e0b, 0.16);
  color: #fbbf24;
  border: 1px solid alpha(#f59e0b, 0.36);
}

.status-pill-ok {
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: alpha(#10b981, 0.16);
  color: #34d399;
  border: 1px solid alpha(#10b981, 0.36);
}

.choice-card {
  padding: 22px;
  border-radius: 18px;
  background-color: alpha(#141c2b, 0.92);
  border: 1.5px solid alpha(#94a3b8, 0.20);
  transition: border-color 150ms ease, background-color 150ms ease;
}

.choice-card:hover {
  border-color: alpha(#38bdf8, 0.65);
  background-color: alpha(#182336, 0.96);
}

.choice-card-primary {
  border-color: alpha(#0ea5e9, 0.55);
  background-image: linear-gradient(160deg, alpha(#0ea5e9, 0.16), alpha(#141c2b, 0.95));
}

.choice-card-primary:hover {
  border-color: #38bdf8;
  background-image: linear-gradient(160deg, alpha(#38bdf8, 0.22), alpha(#172438, 0.98));
}

.choice-card-title {
  font-size: 17px;
  font-weight: 700;
  color: #f8fafc;
}

.choice-card-body {
  font-size: 12px;
  color: alpha(#cbd5e1, 0.78);
}

.mode-card {
  padding: 14px 16px;
  border-radius: 14px;
  background-color: alpha(#141c2b, 0.88);
  border: 1.5px solid alpha(#94a3b8, 0.18);
  transition: border-color 140ms ease, background-color 140ms ease;
}

.mode-card:hover {
  border-color: alpha(#38bdf8, 0.55);
}

.mode-card.selected {
  border-color: #0ea5e9;
  background-color: alpha(#0ea5e9, 0.14);
}

.mode-card:disabled {
  opacity: 0.48;
}

.mode-card-title {
  font-size: 14px;
  font-weight: 700;
  color: #f8fafc;
}

.mode-card-sub {
  font-size: 11px;
  color: alpha(#cbd5e1, 0.76);
}

.setup-surface {
  padding: 16px 18px;
  border-radius: 14px;
  background-color: alpha(#131b29, 0.92);
  border: 1px solid alpha(#ffffff, 0.08);
}

.step-dot {
  min-width: 24px;
  min-height: 24px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: alpha(#334155, 0.65);
  color: #94a3b8;
  border: 1px solid alpha(#94a3b8, 0.22);
}

.step-dot.active {
  background-color: #0ea5e9;
  color: #04121d;
  border-color: #38bdf8;
}

.step-dot.done {
  background-color: alpha(#0ea5e9, 0.22);
  color: #38bdf8;
  border-color: alpha(#38bdf8, 0.55);
}

.step-label {
  font-size: 11px;
  font-weight: 600;
  color: #94a3b8;
}

.step-label.active {
  color: #f8fafc;
}

.step-label.done {
  color: #38bdf8;
}

.step-line {
  min-height: 2px;
  min-width: 18px;
  background-color: alpha(#475569, 0.55);
  border-radius: 2px;
}

.step-line.done {
  background-color: alpha(#38bdf8, 0.65);
}

.clock-preview {
  font-size: 28px;
  font-weight: 700;
  color: #38bdf8;
  font-family: "JetBrains Mono", "Inter", monospace;
}

.partition-legend-dot {
  min-width: 10px;
  min-height: 10px;
  border-radius: 3px;
}

.partition-legend-label {
  font-size: 11px;
  color: alpha(#cbd5e1, 0.85);
}

.action-badge {
  padding: 3px 9px;
  border-radius: 6px;
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.05em;
}

.badge-destructive {
  background-color: alpha(#f43f5e, 0.22);
  color: #fda4af;
  border: 1px solid alpha(#f43f5e, 0.48);
}

.badge-resize {
  background-color: alpha(#f59e0b, 0.20);
  color: #fcd34d;
  border: 1px solid alpha(#f59e0b, 0.45);
}

.badge-keep {
  background-color: alpha(#10b981, 0.18);
  color: #6ee7b7;
  border: 1px solid alpha(#10b981, 0.40);
}

.badge-encrypt {
  background-color: alpha(#8b5cf6, 0.22);
  color: #c4b5fd;
  border: 1px solid alpha(#8b5cf6, 0.46);
}

.badge-create {
  background-color: alpha(#0ea5e9, 0.20);
  color: #7dd3fc;
  border: 1px solid alpha(#0ea5e9, 0.44);
}

.badge-boot {
  background-color: alpha(#64748b, 0.22);
  color: #cbd5e1;
  border: 1px solid alpha(#64748b, 0.42);
}

.caution-box {
  padding: 12px 14px;
  border-radius: 12px;
  background-color: alpha(#f59e0b, 0.12);
  border: 1px solid alpha(#f59e0b, 0.36);
  color: #fde68a;
  font-size: 12px;
}

.danger-box {
  padding: 12px 14px;
  border-radius: 12px;
  background-color: alpha(#f43f5e, 0.14);
  border: 1px solid alpha(#f43f5e, 0.42);
  color: #fecdd3;
  font-size: 12px;
}

.info-box {
  padding: 12px 14px;
  border-radius: 12px;
  background-color: alpha(#0ea5e9, 0.12);
  border: 1px solid alpha(#38bdf8, 0.32);
  color: #bae6fd;
  font-size: 12px;
}

.strength-bar progress {
  min-height: 6px;
  border-radius: 999px;
}

.strength-bar trough {
  min-height: 6px;
  border-radius: 999px;
  background-color: alpha(#475569, 0.45);
}

.strength-weak progress {
  background-color: #f43f5e;
}

.strength-fair progress {
  background-color: #f59e0b;
}

.strength-good progress {
  background-color: #38bdf8;
}

.strength-strong progress {
  background-color: #10b981;
}

.install-progress trough {
  min-height: 10px;
  border-radius: 999px;
  background-color: alpha(#334155, 0.65);
}

.install-progress progress {
  min-height: 10px;
  border-radius: 999px;
  background-image: linear-gradient(90deg, #0284c7, #38bdf8);
}

.slide-card {
  padding: 20px 24px;
  border-radius: 16px;
  background-image: linear-gradient(155deg, alpha(#0ea5e9, 0.12), alpha(#131b29, 0.96));
  border: 1px solid alpha(#38bdf8, 0.25);
}

.slide-title {
  font-size: 16px;
  font-weight: 700;
  color: #f8fafc;
}

.slide-body {
  font-size: 13px;
  color: alpha(#cbd5e1, 0.85);
}

.log-view {
  font-family: "JetBrains Mono", monospace;
  font-size: 11px;
  background-color: #070a10;
  color: #cbd5e1;
  padding: 10px;
}

.complete-badge {
  min-width: 84px;
  min-height: 84px;
  border-radius: 999px;
  background-image: linear-gradient(145deg, alpha(#0ea5e9, 0.28), alpha(#38bdf8, 0.12));
  border: 2px solid #38bdf8;
  color: #38bdf8;
}

.accent-button {
  background-image: linear-gradient(180deg, #0ea5e9, #0284c7);
  color: #ffffff;
  font-weight: 700;
  border-radius: 10px;
  padding: 8px 18px;
}

.accent-button:hover {
  background-image: linear-gradient(180deg, #38bdf8, #0ea5e9);
}

.accent-button:disabled {
  opacity: 0.45;
}

.destructive-cta {
  background-image: linear-gradient(180deg, #e11d48, #be123c);
  color: #ffffff;
  font-weight: 700;
  border-radius: 10px;
  padding: 8px 18px;
}

.search-list {
  border-radius: 12px;
  background-color: alpha(#131b29, 0.92);
  border: 1px solid alpha(#ffffff, 0.08);
}

.dim-meta {
  font-size: 11px;
  color: alpha(#94a3b8, 0.88);
}

.mono-value {
  font-family: "JetBrains Mono", monospace;
  font-size: 12px;
}
"""


def esc(text: str | None) -> str:
    """Escape text for Pango markup using GLib.markup_escape_text (with html fallback)."""
    raw = "" if text is None else str(text)
    try:
        from gi.repository import GLib

        return GLib.markup_escape_text(raw, -1)
    except Exception:
        return html.escape(raw, quote=True)


def apply_escaped_group(group, title: str = "", description: str = ""):
    """Set escaped title and description on an Adw.PreferencesGroup."""
    if title:
        group.set_title(esc(title))
    if description:
        group.set_description(esc(description))
    return group


def make_group(Adw, title: str = "", description: str = ""):
    grp = Adw.PreferencesGroup()
    return apply_escaped_group(grp, title=title, description=description)


def make_action_row(Adw, title: str, subtitle: str = ""):
    row = Adw.ActionRow(title=esc(title))
    if subtitle:
        row.set_subtitle(esc(subtitle))
    return row


def make_switch_row(Adw, title: str, subtitle: str = "", active: bool = False):
    row = Adw.SwitchRow(title=esc(title), active=active)
    if subtitle:
        row.set_subtitle(esc(subtitle))
    return row


def make_expander_row(Adw, title: str, subtitle: str = "", show_enable_switch: bool = False):
    row = Adw.ExpanderRow(title=esc(title), show_enable_switch=show_enable_switch)
    if subtitle:
        row.set_subtitle(esc(subtitle))
    return row


def make_combo_row(Adw, title: str, subtitle: str = ""):
    row = Adw.ComboRow(title=esc(title))
    if subtitle:
        row.set_subtitle(esc(subtitle))
    return row
