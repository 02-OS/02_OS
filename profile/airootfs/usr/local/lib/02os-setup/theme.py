# SPDX-License-Identifier: GPL-3.0-only
"""Porcelain & Luminous Cyan design system (plus Obsidian Dark toggle) and Pango helpers for 02 Setup."""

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

PORCELAIN_CSS = """
.setup-window {
  background-color: #F5F8FC;
  background-image: radial-gradient(circle at 50% 0%, rgba(0, 180, 255, 0.11), transparent 55%);
  color: #0F172A;
  font-family: "Inter", sans-serif;
}

.setup-header {
  background-color: transparent;
  border-bottom: none;
  box-shadow: none;
  min-height: 40px;
}

.setup-rail {
  background-color: #EDF3FA;
  border-right: 1px solid rgba(15, 23, 42, 0.08);
  padding: 18px 14px 16px 14px;
  min-width: 244px;
}

.rail-brand-title {
  font-size: 16px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: #0B1220;
}

.rail-brand-sub {
  font-size: 11px;
  font-weight: 600;
  color: #64748B;
}

.rail-step-btn {
  padding: 9px 11px;
  border-radius: 12px;
  background-color: transparent;
  border: 1px solid transparent;
  transition: background-color 140ms ease, border-color 140ms ease;
}

.rail-step-btn:hover {
  background-color: rgba(255, 255, 255, 0.65);
}

.rail-step-btn.active {
  background-color: #FFFFFF;
  border: 1px solid rgba(0, 153, 250, 0.25);
  border-left: 3px solid #0099FA;
  box-shadow: 0 3px 12px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04);
}

.rail-step-title {
  font-size: 13px;
  font-weight: 600;
  color: #475569;
}

.rail-step-title.active {
  font-weight: 700;
  color: #0B1220;
}

.rail-step-title.done {
  color: #0F172A;
}

.rail-step-summary {
  font-size: 11px;
  color: #64748B;
}

.rail-footer-badge {
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background-color: rgba(15, 23, 42, 0.05);
  color: #475569;
  border: 1px solid rgba(15, 23, 42, 0.08);
}

.theme-toggle-btn {
  padding: 5px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background-color: #FFFFFF;
  color: #334155;
  border: 1px solid rgba(15, 23, 42, 0.10);
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
}

.theme-toggle-btn:hover {
  border-color: rgba(0, 153, 250, 0.45);
  color: #0284C7;
}

.setup-stage {
  background-color: #FFFFFF;
}

.setup-stage-welcome {
  background-color: transparent;
}

.setup-footer {
  background-color: #FFFFFF;
  border-top: 1px solid rgba(15, 23, 42, 0.08);
  padding: 13px 26px;
}

.welcome-bottom-bar {
  background-color: rgba(255, 255, 255, 0.78);
  border-top: 1px solid rgba(15, 23, 42, 0.07);
  padding: 10px 24px;
}

.hero-title {
  font-size: 32px;
  font-weight: 800;
  letter-spacing: -0.025em;
  color: #0B1220;
}

.hero-subtitle {
  font-size: 13.5px;
  color: #475569;
}

.page-title {
  font-size: 23px;
  font-weight: 700;
  letter-spacing: -0.018em;
  color: #0F172A;
}

.page-subtitle {
  font-size: 13.5px;
  color: #475569;
}

.section-kicker {
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.06em;
  color: #0284C7;
}

.status-pill {
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.02em;
  background-color: #F0F9FF;
  color: #0369A1;
  border: 1px solid #BAE6FD;
}

.status-pill-muted {
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background-color: #F1F5F9;
  color: #475569;
  border: 1px solid rgba(15, 23, 42, 0.10);
}

.status-pill-warn {
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: #FFFBEB;
  color: #B45309;
  border: 1px solid #FDE68A;
}

.status-pill-ok {
  padding: 4px 11px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: #ECFDF5;
  color: #047857;
  border: 1px solid #A7F3D0;
}

.choice-card {
  padding: 18px 20px;
  border-radius: 20px;
  background-color: #FFFFFF;
  border: 1.5px solid rgba(15, 23, 42, 0.09);
  box-shadow: 0 4px 16px rgba(15, 23, 42, 0.05), 0 1px 2px rgba(15, 23, 42, 0.04);
  transition: border-color 150ms ease, box-shadow 150ms ease, background-color 150ms ease;
}

.choice-card:hover {
  border-color: rgba(0, 153, 250, 0.55);
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.08);
}

.choice-card-primary {
  border: 2px solid #0099FA;
  background-image: linear-gradient(165deg, rgba(0, 180, 255, 0.08), #FFFFFF 48%);
  box-shadow: 0 6px 22px rgba(0, 140, 248, 0.12), 0 1px 3px rgba(15, 23, 42, 0.05);
}

.choice-card-primary:hover {
  border-color: #008CF8;
  background-image: linear-gradient(165deg, rgba(0, 180, 255, 0.13), #FFFFFF 52%);
  box-shadow: 0 10px 28px rgba(0, 140, 248, 0.18);
}

.choice-icon-circle {
  min-width: 44px;
  min-height: 44px;
  border-radius: 999px;
  background-color: #F1F5F9;
  color: #334155;
}

.choice-icon-circle-primary {
  min-width: 44px;
  min-height: 44px;
  border-radius: 999px;
  background-image: linear-gradient(135deg, #008CF8, #00C6FF);
  color: #FFFFFF;
  box-shadow: 0 4px 12px rgba(0, 140, 248, 0.28);
}

.choice-card-title {
  font-size: 18px;
  font-weight: 700;
  color: #0B1220;
}

.choice-card-body {
  font-size: 13px;
  color: #475569;
}

.choice-micro-checks {
  font-size: 11.5px;
  font-weight: 600;
  color: #0369A1;
}

.ghost-cta {
  padding: 9px 16px;
  border-radius: 10px;
  font-weight: 700;
  font-size: 13px;
  background-color: #F8FAFC;
  color: #0F172A;
  border: 1px solid rgba(15, 23, 42, 0.14);
}

.disk-card {
  padding: 13px 15px;
  border-radius: 14px;
  background-color: #FFFFFF;
  border: 1.5px solid rgba(15, 23, 42, 0.09);
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
  transition: border-color 140ms ease, background-color 140ms ease, box-shadow 140ms ease;
}

.disk-card:hover {
  border-color: rgba(0, 153, 250, 0.50);
}

.disk-card.selected {
  background-color: #F0F9FF;
  border: 2px solid #0099FA;
  box-shadow: 0 0 0 3px rgba(0, 153, 250, 0.14);
}

.mode-card {
  padding: 14px 16px;
  border-radius: 14px;
  background-color: #FFFFFF;
  border: 1.5px solid rgba(15, 23, 42, 0.09);
  box-shadow: 0 2px 8px rgba(15, 23, 42, 0.04);
  transition: border-color 140ms ease, background-color 140ms ease, box-shadow 140ms ease;
}

.mode-card:hover {
  border-color: rgba(0, 153, 250, 0.50);
}

.mode-card.selected {
  border: 2px solid #0099FA;
  background-color: #F0F9FF;
  box-shadow: 0 0 0 3px rgba(0, 153, 250, 0.14);
}

.mode-card:disabled {
  opacity: 0.48;
}

.mode-card-title {
  font-size: 14px;
  font-weight: 700;
  color: #0F172A;
}

.mode-card-sub {
  font-size: 11.5px;
  color: #475569;
}

.recommended-pill {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 800;
  background-image: linear-gradient(135deg, #008CF8, #00C6FF);
  color: #FFFFFF;
}

.setup-surface {
  padding: 16px 18px;
  border-radius: 16px;
  background-color: #FFFFFF;
  border: 1px solid rgba(15, 23, 42, 0.08);
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.04), 0 1px 2px rgba(15, 23, 42, 0.03);
}

.setup-surface-tint {
  padding: 16px 18px;
  border-radius: 16px;
  background-color: #F8FAFC;
  border: 1px solid rgba(15, 23, 42, 0.08);
}

.summary-chip {
  padding: 14px 16px;
  border-radius: 14px;
  background-color: #F8FAFC;
  border: 1px solid rgba(15, 23, 42, 0.08);
}

.summary-chip-title {
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0.05em;
  color: #0284C7;
}

.summary-chip-value {
  font-size: 13px;
  font-weight: 700;
  color: #0F172A;
}

.summary-chip-sub {
  font-size: 11.5px;
  color: #475569;
}

.segmented-box {
  padding: 3px;
  border-radius: 12px;
  background-color: #F1F5F9;
  border: 1px solid rgba(15, 23, 42, 0.08);
}

.segmented-btn {
  padding: 7px 14px;
  border-radius: 9px;
  font-size: 12.5px;
  font-weight: 600;
  color: #475569;
  background-color: transparent;
  border: none;
}

.segmented-btn.selected {
  background-color: #FFFFFF;
  color: #0284C7;
  font-weight: 700;
  box-shadow: 0 1px 4px rgba(15, 23, 42, 0.09);
}

.avatar-circle {
  min-width: 64px;
  min-height: 64px;
  border-radius: 999px;
  background-image: linear-gradient(135deg, #008CF8, #00C6FF);
  color: #FFFFFF;
  font-size: 23px;
  font-weight: 800;
  box-shadow: 0 6px 18px rgba(0, 140, 248, 0.28);
}

.step-dot {
  min-width: 24px;
  min-height: 24px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
  background-color: rgba(15, 23, 42, 0.08);
  color: #64748B;
  border: 1px solid rgba(15, 23, 42, 0.10);
}

.step-dot.active {
  background-image: linear-gradient(135deg, #008CF8, #00C6FF);
  color: #FFFFFF;
  border-color: #0099FA;
}

.step-dot.done {
  background-color: #E0F2FE;
  color: #0284C7;
  border-color: #7DD3FC;
}

.step-label {
  font-size: 11.5px;
  font-weight: 600;
  color: #64748B;
}

.step-label.active {
  color: #0F172A;
  font-weight: 700;
}

.step-label.done {
  color: #0284C7;
}

.step-line {
  min-height: 2px;
  min-width: 18px;
  background-color: rgba(15, 23, 42, 0.12);
  border-radius: 2px;
}

.step-line.done {
  background-color: #0099FA;
}

.clock-preview {
  font-size: 30px;
  font-weight: 800;
  color: #0284C7;
  font-family: "JetBrains Mono", "Inter", monospace;
}

.split-readout {
  font-size: 16px;
  font-weight: 800;
  font-family: "JetBrains Mono", "Inter", monospace;
  color: #0F172A;
}

.split-readout-accent {
  font-size: 16px;
  font-weight: 800;
  font-family: "JetBrains Mono", "Inter", monospace;
  color: #0284C7;
}

.partition-legend-label {
  font-size: 11.5px;
  color: #475569;
}

.action-badge {
  padding: 3px 9px;
  border-radius: 6px;
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0.05em;
}

.badge-destructive {
  background-color: #FEF2F2;
  color: #B91C1C;
  border: 1px solid #FECACA;
}

.badge-resize {
  background-color: #FFFBEB;
  color: #B45309;
  border: 1px solid #FDE68A;
}

.badge-keep {
  background-color: #ECFDF5;
  color: #047857;
  border: 1px solid #A7F3D0;
}

.badge-encrypt {
  background-color: #F0F9FF;
  color: #0369A1;
  border: 1px solid #BAE6FD;
}

.badge-create {
  background-color: #F0F9FF;
  color: #0369A1;
  border: 1px solid #BAE6FD;
}

.badge-boot {
  background-color: #F1F5F9;
  color: #334155;
  border: 1px solid #CBD5E1;
}

.caution-box {
  padding: 12px 14px;
  border-radius: 12px;
  background-color: #FFFBEB;
  border: 1px solid #FDE68A;
  color: #92400E;
  font-size: 12.5px;
}

.danger-box {
  padding: 12px 14px;
  border-radius: 12px;
  background-color: #FEF2F2;
  border: 1px solid #FECACA;
  color: #991B1B;
  font-size: 12.5px;
}

.info-box {
  padding: 12px 14px;
  border-radius: 12px;
  background-color: #F0F9FF;
  border: 1px solid #BAE6FD;
  color: #075985;
  font-size: 12.5px;
}

.strength-seg {
  min-height: 6px;
  border-radius: 999px;
  background-color: #E2E8F0;
}

.strength-seg.weak {
  background-color: #EF4444;
}

.strength-seg.fair {
  background-color: #F59E0B;
}

.strength-seg.good {
  background-color: #0099FA;
}

.strength-seg.strong {
  background-color: #10B981;
}

.install-progress trough {
  min-height: 10px;
  border-radius: 999px;
  background-color: #E2E8F0;
}

.install-progress progress {
  min-height: 10px;
  border-radius: 999px;
  background-image: linear-gradient(90deg, #008CF8, #00C6FF);
}

.pct-hero {
  font-size: 28px;
  font-weight: 800;
  color: #0284C7;
  font-family: "JetBrains Mono", "Inter", monospace;
}

.slide-card {
  padding: 22px 26px;
  border-radius: 18px;
  background-image: linear-gradient(155deg, rgba(0, 180, 255, 0.08), #FFFFFF 55%);
  border: 1px solid rgba(0, 153, 250, 0.22);
  box-shadow: 0 6px 20px rgba(15, 23, 42, 0.05);
}

.slide-title {
  font-size: 17px;
  font-weight: 700;
  color: #0B1220;
}

.slide-body {
  font-size: 13.5px;
  color: #475569;
}

.slide-dot {
  min-width: 8px;
  min-height: 8px;
  border-radius: 999px;
  background-color: #CBD5E1;
}

.slide-dot.active {
  min-width: 22px;
  background-color: #0099FA;
}

.log-view {
  font-family: "JetBrains Mono", monospace;
  font-size: 11px;
  background-color: #0F172A;
  color: #E2E8F0;
  padding: 12px;
}

.accent-button {
  background-image: linear-gradient(135deg, #008CF8, #00C6FF);
  color: #FFFFFF;
  font-weight: 700;
  border-radius: 10px;
  padding: 9px 20px;
  border: none;
  box-shadow: 0 4px 12px rgba(0, 140, 248, 0.28);
}

.accent-button:hover {
  background-image: linear-gradient(135deg, #007CE0, #00B8F0);
  box-shadow: 0 6px 16px rgba(0, 140, 248, 0.36);
}

.accent-button:disabled {
  opacity: 0.45;
  box-shadow: none;
}

.destructive-cta {
  background-image: linear-gradient(135deg, #DC2626, #B91C1C);
  color: #FFFFFF;
  font-weight: 700;
  border-radius: 10px;
  padding: 9px 20px;
  border: none;
  box-shadow: 0 4px 12px rgba(220, 38, 38, 0.26);
}

.search-pill {
  border-radius: 999px;
  padding: 2px 8px;
}

.dim-meta {
  font-size: 11.5px;
  color: #64748B;
}

.mono-value {
  font-family: "JetBrains Mono", monospace;
  font-size: 12px;
  color: #0F172A;
}

.mono-tag {
  font-family: "JetBrains Mono", monospace;
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 6px;
  background-color: #F1F5F9;
  color: #475569;
}

.cyan-check {
  color: #0099FA;
}
"""

OBSIDIAN_CSS = """
.setup-window.obsidian-dark {
  background-color: #101318;
  background-image: radial-gradient(circle at 50% 0%, rgba(0, 180, 255, 0.10), transparent 55%);
  color: #F1F5F9;
}

.obsidian-dark .setup-rail {
  background-color: #151921;
  border-right: 1px solid rgba(255, 255, 255, 0.07);
}

.obsidian-dark .rail-brand-title {
  color: #F8FAFC;
}

.obsidian-dark .rail-brand-sub {
  color: #94A3B8;
}

.obsidian-dark .rail-step-btn:hover {
  background-color: rgba(255, 255, 255, 0.05);
}

.obsidian-dark .rail-step-btn.active {
  background-color: #1D222C;
  border: 1px solid rgba(0, 180, 255, 0.28);
  border-left: 3px solid #00B4FF;
  box-shadow: 0 3px 12px rgba(0, 0, 0, 0.28);
}

.obsidian-dark .rail-step-title {
  color: #94A3B8;
}

.obsidian-dark .rail-step-title.active {
  color: #F8FAFC;
}

.obsidian-dark .rail-step-title.done {
  color: #E2E8F0;
}

.obsidian-dark .rail-step-summary {
  color: #94A3B8;
}

.obsidian-dark .rail-footer-badge {
  background-color: rgba(255, 255, 255, 0.06);
  color: #CBD5E1;
  border: 1px solid rgba(255, 255, 255, 0.09);
}

.obsidian-dark .theme-toggle-btn {
  background-color: #1E2430;
  color: #E2E8F0;
  border: 1px solid rgba(255, 255, 255, 0.12);
}

.obsidian-dark .setup-stage {
  background-color: #101318;
}

.obsidian-dark .setup-footer {
  background-color: #141820;
  border-top: 1px solid rgba(255, 255, 255, 0.07);
}

.obsidian-dark .welcome-bottom-bar {
  background-color: rgba(20, 24, 32, 0.86);
  border-top: 1px solid rgba(255, 255, 255, 0.07);
}

.obsidian-dark .hero-title,
.obsidian-dark .page-title,
.obsidian-dark .choice-card-title,
.obsidian-dark .mode-card-title,
.obsidian-dark .summary-chip-value,
.obsidian-dark .slide-title,
.obsidian-dark .split-readout,
.obsidian-dark .mono-value {
  color: #F8FAFC;
}

.obsidian-dark .hero-subtitle,
.obsidian-dark .page-subtitle,
.obsidian-dark .choice-card-body,
.obsidian-dark .mode-card-sub,
.obsidian-dark .summary-chip-sub,
.obsidian-dark .slide-body,
.obsidian-dark .partition-legend-label {
  color: #94A3B8;
}

.obsidian-dark .choice-card,
.obsidian-dark .mode-card,
.obsidian-dark .disk-card,
.obsidian-dark .setup-surface {
  background-color: #181C24;
  border-color: rgba(255, 255, 255, 0.09);
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.24);
}

.obsidian-dark .choice-card-primary {
  border-color: #00A8FF;
  background-image: linear-gradient(165deg, rgba(0, 180, 255, 0.14), #181C24 52%);
}

.obsidian-dark .mode-card.selected,
.obsidian-dark .disk-card.selected {
  background-color: rgba(0, 168, 255, 0.14);
  border-color: #00B4FF;
}

.obsidian-dark .setup-surface-tint,
.obsidian-dark .summary-chip {
  background-color: #181C24;
  border-color: rgba(255, 255, 255, 0.08);
}

.obsidian-dark .choice-icon-circle {
  background-color: #242A36;
  color: #CBD5E1;
}

.obsidian-dark .choice-micro-checks {
  color: #38BDF8;
}

.obsidian-dark .ghost-cta {
  background-color: #202632;
  color: #F1F5F9;
  border-color: rgba(255, 255, 255, 0.14);
}

.obsidian-dark .segmented-box {
  background-color: #141820;
  border-color: rgba(255, 255, 255, 0.09);
}

.obsidian-dark .segmented-btn {
  color: #94A3B8;
}

.obsidian-dark .segmented-btn.selected {
  background-color: #232A36;
  color: #38BDF8;
}

.obsidian-dark .status-pill {
  background-color: rgba(0, 180, 255, 0.15);
  color: #7DD3FC;
  border-color: rgba(0, 180, 255, 0.34);
}

.obsidian-dark .status-pill-muted {
  background-color: rgba(148, 163, 184, 0.14);
  color: #CBD5E1;
  border-color: rgba(148, 163, 184, 0.24);
}

.obsidian-dark .status-pill-ok,
.obsidian-dark .badge-keep {
  background-color: rgba(16, 185, 129, 0.18);
  color: #6EE7B7;
  border-color: rgba(16, 185, 129, 0.38);
}

.obsidian-dark .status-pill-warn,
.obsidian-dark .badge-resize,
.obsidian-dark .caution-box {
  background-color: rgba(245, 158, 11, 0.16);
  color: #FDE68A;
  border-color: rgba(245, 158, 11, 0.38);
}

.obsidian-dark .badge-destructive,
.obsidian-dark .danger-box {
  background-color: rgba(239, 68, 68, 0.18);
  color: #FCA5A5;
  border-color: rgba(239, 68, 68, 0.42);
}

.obsidian-dark .badge-encrypt,
.obsidian-dark .badge-create,
.obsidian-dark .info-box {
  background-color: rgba(0, 168, 255, 0.14);
  color: #BAE6FD;
  border-color: rgba(0, 180, 255, 0.34);
}

.obsidian-dark .badge-boot,
.obsidian-dark .mono-tag {
  background-color: #232A36;
  color: #CBD5E1;
  border-color: rgba(255, 255, 255, 0.10);
}

.obsidian-dark .slide-card {
  background-image: linear-gradient(155deg, rgba(0, 180, 255, 0.12), #181C24 58%);
  border-color: rgba(0, 180, 255, 0.28);
}

.obsidian-dark .step-dot {
  background-color: #242A36;
  color: #94A3B8;
  border-color: rgba(255, 255, 255, 0.10);
}

.obsidian-dark .step-dot.done {
  background-color: rgba(0, 168, 255, 0.22);
  color: #38BDF8;
  border-color: rgba(56, 189, 248, 0.48);
}

.obsidian-dark .strength-seg,
.obsidian-dark .install-progress trough {
  background-color: #262D3B;
}

.obsidian-dark .clock-preview,
.obsidian-dark .pct-hero,
.obsidian-dark .split-readout-accent {
  color: #38BDF8;
}
"""

APP_CSS = PORCELAIN_CSS + "\n" + OBSIDIAN_CSS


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
