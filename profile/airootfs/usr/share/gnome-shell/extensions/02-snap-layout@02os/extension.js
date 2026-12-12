import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {SNAP_LAYOUTS, computeZoneRect, isInTopTrigger} from './layouts.js';

const POLL_INTERVAL_MS = 33;
const CARD_WIDTH = 72;
const CARD_HEIGHT = 44;
const CARD_GAP = 3;
const BAR_HYSTERESIS_X = 48;
const BAR_HYSTERESIS_BOTTOM = 44;
const POP_SHELL_SCHEMA = 'org.gnome.shell.extensions.pop-shell';

function findPopShellSwitchItem() {
    try {
        const btn = Main.panel?.statusArea?.['pop-shell'];
        const items = btn?.menu?._getMenuItems?.() ?? [];
        return items.find(
            item => item && typeof item.toggle === 'function' && typeof item.state === 'boolean',
        ) ?? null;
    } catch (_error) {
        return null;
    }
}

function isPopAutoTilingActive() {
    const pop = globalThis.popShellExtension;
    if (pop && 'auto_tiler' in pop)
        return Boolean(pop.auto_tiler);
    const toggleItem = findPopShellSwitchItem();
    if (toggleItem)
        return Boolean(toggleItem.state);
    try {
        const source = Gio.SettingsSchemaSource?.get_default?.();
        const schema = source?.lookup?.(POP_SHELL_SCHEMA, true);
        if (schema)
            return Gio.Settings.new_full(schema, null, null).get_boolean('tile-by-default');
    } catch (_error) {}
    return false;
}

function setPopAutoTiling(enabled) {
    const target = Boolean(enabled);
    const pop = globalThis.popShellExtension;
    if (pop && typeof pop.auto_tile_on === 'function' && typeof pop.auto_tile_off === 'function') {
        if (target)
            pop.auto_tile_on();
        else
            pop.auto_tile_off();
        return true;
    }
    const toggleItem = findPopShellSwitchItem();
    if (toggleItem) {
        if (Boolean(toggleItem.state) !== target)
            toggleItem.toggle();
        return true;
    }
    return false;
}

function floatWindowInPopShell(metaWindow) {
    try {
        return Boolean(globalThis.popShellExtension?.floatWindowForSnap?.(metaWindow));
    } catch (error) {
        console.warn(`02-snap-layout: could not float window: ${error.message}`);
        return false;
    }
}

function isWindowMaximized(win) {
    try {
        if (typeof win.is_maximized === 'function')
            return win.is_maximized();
        if (typeof win.get_maximized === 'function')
            return win.get_maximized() !== 0;
        return Boolean(win.maximized_horizontally || win.maximized_vertically);
    } catch (_error) {
        return false;
    }
}

function safeUnmaximize(win) {
    if (!isWindowMaximized(win))
        return false;
    try {
        if (win.unmaximize.length === 0)
            win.unmaximize();
        else
            win.unmaximize(Meta.MaximizeFlags.BOTH);
        return true;
    } catch (_firstError) {
        try {
            win.unmaximize(Meta.MaximizeFlags.BOTH);
            return true;
        } catch (_secondError) {
            try {
                win.unmaximize();
                return true;
            } catch (_thirdError) {
                return false;
            }
        }
    }
}

function isSnappableWindow(win) {
    if (!win)
        return false;
    if (win.window_type !== Meta.WindowType.NORMAL)
        return false;
    if (win.fullscreen)
        return false;
    if (typeof win.allows_move === 'function' && !win.allows_move())
        return false;
    if (typeof win.allows_resize === 'function' && !win.allows_resize())
        return false;
    return true;
}

function animationsEnabled() {
    try {
        const stSettings = St.Settings.get();
        if (!stSettings.enable_animations)
            return false;
        if (St.ReducedMotion && stSettings.reduced_motion === St.ReducedMotion.REDUCE)
            return false;
        return true;
    } catch (_error) {
        return true;
    }
}

export default class SnapLayoutExtension extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._settingsIds = [];
        this._displayIds = [];
        this._timers = new Set();
        this._closingActors = new Set();

        this._dragWindow = null;
        this._pollId = 0;
        this._barVisible = false;
        this._barMode = null; // 'drag' | 'picker'
        this._activeMonitor = 0;
        this._hoveredEntry = null;
        this._zoneEntries = [];

        this._backdrop = null;
        this._stageKeyId = 0;
        this._barActor = null;
        this._hintLabel = null;
        this._previewActor = null;
        this._panelButton = null;
        this._panelTileSwitch = null;

        this._displayIds.push(
            global.display.connect('grab-op-begin', (_display, win, op) => this._onGrabBegin(win, op)),
            global.display.connect('grab-op-end', (_display, win, op) => this._onGrabEnd(win, op)),
        );

        this._settingsIds.push(
            this._settings.connect('changed::enabled', () => this._syncAvailability()),
            this._settings.connect('changed::tiling-handoff', () => this._syncAvailability()),
            this._settings.connect('changed::show-panel-button', () => this._syncPanelButton()),
        );
        const schema = Gio.SettingsSchemaSource.get_default()?.lookup(POP_SHELL_SCHEMA, true);
        if (schema) {
            this._popSettings = Gio.Settings.new_full(schema, null, null);
            this._popChangedId = this._popSettings.connect('changed::tile-by-default',
                () => this._syncAvailability());
            // GSettings tracks changes only for keys read after connecting.
            this._popSettings.get_boolean('tile-by-default');
        }

        Main.wm.addKeybinding(
            'open-snap-picker',
            this._settings,
            Meta.KeyBindingFlags.NONE,
            Shell.ActionMode.NORMAL,
            () => this._togglePicker(),
        );

        this._syncPanelButton();
    }

    disable() {
        if (this._popSettings) {
            this._popSettings.disconnect(this._popChangedId);
            this._popSettings = null;
        }
        this._stopPolling();
        this._hideOverlay(true);
        this._destroyPanelButton();

        try {
            Main.wm.removeKeybinding('open-snap-picker');
        } catch (_error) {}

        for (const id of this._displayIds) {
            try { global.display.disconnect(id); } catch (_e) {}
        }
        this._displayIds = [];

        for (const id of this._settingsIds) {
            try { this._settings?.disconnect(id); } catch (_e) {}
        }
        this._settingsIds = [];

        for (const id of this._timers) {
            try { GLib.source_remove(id); } catch (_e) {}
        }
        this._timers.clear();

        for (const actor of this._closingActors) {
            try { actor.destroy(); } catch (_e) {}
        }
        this._closingActors.clear();

        this._dragWindow = null;
        this._settings = null;
    }

    _addTimer(sourceId) {
        this._timers.add(sourceId);
        return sourceId;
    }

    _removeTimer(sourceId) {
        this._timers.delete(sourceId);
    }

    _monitorForPoint(px, py) {
        const monitors = Main.layoutManager.monitors ?? [];
        for (let idx = 0; idx < monitors.length; idx += 1) {
            const m = monitors[idx];
            if (px >= m.x && px < m.x + m.width && py >= m.y && py < m.y + m.height)
                return idx;
        }
        return Main.layoutManager.primaryIndex ?? 0;
    }

    _topPanelInsetForMonitor(monitorIdx) {
        const monitor = Main.layoutManager.monitors?.[monitorIdx];
        const panelBox = Main.layoutManager.panelBox;
        if (!monitor || !panelBox || !panelBox.visible)
            return 0;
        const onThisMonitor = panelBox.x >= monitor.x - 2 &&
            panelBox.x < monitor.x + monitor.width &&
            Math.abs(panelBox.y - monitor.y) <= 4;
        if (!onThisMonitor)
            return 0;
        return Math.max(0, Math.round(panelBox.height));
    }

    _canSnap() {
        return Boolean(this._settings?.get_boolean('enabled')) &&
            (this._settings.get_string('tiling-handoff') !== 'hide-while-tiling' ||
             !isPopAutoTilingActive());
    }

    _syncAvailability() {
        if (!this._canSnap()) {
            this._stopPolling();
            this._dragWindow = null;
            this._hideOverlay(true);
        }
        this._syncPanelButton();
    }

    _onGrabBegin(win, op) {
        if (op !== Meta.GrabOp.MOVING)
            return;
        if (!this._canSnap() || !isSnappableWindow(win))
            return;

        if (this._barMode === 'picker')
            this._hideOverlay(true);

        this._dragWindow = win;
        this._startPolling();
    }

    _onGrabEnd(win, _op) {
        const targetWin = this._dragWindow ?? win;
        const chosen = this._barMode === 'drag' ? this._hoveredEntry : null;
        const monitorIdx = this._activeMonitor;

        this._stopPolling();
        this._dragWindow = null;
        if (this._barMode === 'drag')
            this._hideOverlay(false);

        if (chosen && isSnappableWindow(targetWin))
            this._snapWindowToZone(targetWin, monitorIdx, chosen.zone);
    }

    _startPolling() {
        this._stopPolling();
        this._pollId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, POLL_INTERVAL_MS, () => {
            if (!this._dragWindow || !this._settings?.get_boolean('enabled')) {
                this._pollId = 0;
                this._hideOverlay(true);
                return GLib.SOURCE_REMOVE;
            }
            this._tickDragPointer();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _stopPolling() {
        if (this._pollId) {
            GLib.source_remove(this._pollId);
            this._pollId = 0;
        }
    }

    _tickDragPointer() {
        const [px, py] = global.get_pointer();
        const monitorIdx = this._monitorForPoint(px, py);
        const monitor = Main.layoutManager.monitors?.[monitorIdx];
        if (!monitor)
            return;

        const topInset = this._topPanelInsetForMonitor(monitorIdx);
        const triggerHeight = this._settings.get_int('trigger-height');
        const inTrigger = isInTopTrigger(px, py, monitor, topInset, triggerHeight);

        if (!this._barVisible) {
            if (inTrigger)
                this._showOverlay('drag', monitorIdx, this._dragWindow);
            return;
        }

        if (monitorIdx !== this._activeMonitor && inTrigger) {
            this._showOverlay('drag', monitorIdx, this._dragWindow);
            return;
        }

        const inBarBand = this._pointNearBar(px, py, monitor);
        if (!inTrigger && !inBarBand) {
            this._hideOverlay(false);
            return;
        }

        const hit = this._hitTestZone(px, py);
        this._setHoveredEntry(hit);
    }

    _pointNearBar(px, py, monitor) {
        if (!this._barActor)
            return false;
        const [bx, by] = this._barActor.get_transformed_position();
        const [bw, bh] = this._barActor.get_transformed_size();
        return px >= bx - BAR_HYSTERESIS_X &&
            px <= bx + bw + BAR_HYSTERESIS_X &&
            py >= monitor.y &&
            py <= by + bh + BAR_HYSTERESIS_BOTTOM;
    }

    _hitTestZone(px, py) {
        for (const entry of this._zoneEntries) {
            const [zx, zy] = entry.actor.get_transformed_position();
            const [zw, zh] = entry.actor.get_transformed_size();
            if (px >= zx && px <= zx + zw && py >= zy && py <= zy + zh)
                return entry;
        }
        return null;
    }

    _setHoveredEntry(entry) {
        if (this._hoveredEntry === entry)
            return;
        if (this._hoveredEntry?.actor)
            this._hoveredEntry.actor.remove_style_class_name('o2os-snap-zone-active');
        this._hoveredEntry = entry ?? null;

        if (!this._hoveredEntry) {
            this._hidePreview();
            if (this._hintLabel) {
                this._hintLabel.set_text(
                    this._barMode === 'picker'
                        ? 'Click a zone to snap · Esc to dismiss'
                        : 'Drop on a zone to snap',
                );
            }
            return;
        }

        this._hoveredEntry.actor.add_style_class_name('o2os-snap-zone-active');
        if (this._hintLabel)
            this._hintLabel.set_text(`${this._hoveredEntry.layout.label} — ${this._hoveredEntry.zone.label}`);
        this._showPreview(this._activeMonitor, this._hoveredEntry.zone);
    }

    _buildLayoutCard(layout, interactive, onActivate) {
        const card = new St.Widget({
            style_class: 'o2os-snap-card',
            width: CARD_WIDTH + 8,
            height: CARD_HEIGHT + 8,
            reactive: interactive,
        });
        const innerArea = { x: 4, y: 4, width: CARD_WIDTH, height: CARD_HEIGHT };

        for (const zone of layout.zones) {
            const rect = computeZoneRect(innerArea, zone, CARD_GAP);
            const zoneActor = new St.Button({
                style_class: 'o2os-snap-zone',
                reactive: interactive,
                can_focus: interactive,
                track_hover: interactive,
                accessible_name: `${layout.label}: ${zone.label}`,
                x: rect.x,
                y: rect.y,
                width: Math.max(4, rect.width),
                height: Math.max(4, rect.height),
            });
            const entry = { layout, zone, actor: zoneActor };
            if (interactive) {
                zoneActor.connect('notify::hover', () => {
                    if (zoneActor.hover)
                        this._setHoveredEntry(entry);
                    else if (this._hoveredEntry === entry)
                        this._setHoveredEntry(null);
                });
                zoneActor.connect('clicked', () => onActivate(zone));
            }
            card.add_child(zoneActor);
            this._zoneEntries.push(entry);
        }
        return card;
    }

    _showOverlay(mode, monitorIdx, targetWindow) {
        this._hideOverlay(true);
        const monitor = Main.layoutManager.monitors?.[monitorIdx];
        if (!monitor)
            return;

        this._barMode = mode;
        this._barVisible = true;
        this._activeMonitor = monitorIdx;
        this._zoneEntries = [];
        this._hoveredEntry = null;

        this._previewActor = new St.Widget({
            style_class: 'o2os-snap-preview',
            reactive: false,
            visible: false,
            opacity: 0,
        });
        Main.layoutManager.uiGroup.add_child(this._previewActor);

        const interactive = mode === 'picker';
        if (interactive) {
            this._backdrop = new St.Widget({
                style_class: 'o2os-snap-backdrop',
                reactive: true,
                x: 0,
                y: 0,
                width: global.stage.width,
                height: global.stage.height,
            });
            this._backdrop.connect('button-press-event', () => {
                this._hideOverlay(false);
                return Clutter.EVENT_STOP;
            });
            Main.layoutManager.uiGroup.add_child(this._backdrop);
            try {
                if (typeof Main.pushModal === 'function')
                    this._modalGrab = Main.pushModal(this._backdrop, { actionMode: Shell.ActionMode.POPUP });
            } catch (_e) {
                this._modalGrab = null;
            }

            this._stageKeyId = global.stage.connect('captured-event', (_actor, event) => {
                if (event.type() === Clutter.EventType.KEY_PRESS &&
                    event.get_key_symbol() === Clutter.KEY_Escape) {
                    this._hideOverlay(false);
                    return Clutter.EVENT_STOP;
                }
                return Clutter.EVENT_PROPAGATE;
            });
            try {
                this._workareasId = global.display.connect('workareas-changed', () => {
                    if (this._barVisible && this._barMode === 'picker')
                        this._hideOverlay(true);
                });
            } catch (_e) {
                this._workareasId = 0;
            }
        }

        const wrapper = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: 'o2os-snap-bar o2os-snap-bar-wrapper',
            reactive: interactive,
        });
        const row = new St.BoxLayout({
            style_class: 'o2os-snap-row',
            reactive: interactive,
        });
        for (const layout of SNAP_LAYOUTS) {
            const card = this._buildLayoutCard(layout, interactive, zone => {
                this._hideOverlay(true);
                if (isSnappableWindow(targetWindow))
                    this._snapWindowToZone(targetWindow, monitorIdx, zone);
            });
            row.add_child(card);
        }
        wrapper.add_child(row);

        this._hintLabel = new St.Label({
            style_class: 'o2os-snap-bar-hint',
            text: interactive
                ? 'Click a zone to snap · Esc to dismiss'
                : 'Drop on a zone to snap',
            x_align: Clutter.ActorAlign.CENTER,
        });
        wrapper.add_child(this._hintLabel);

        this._barActor = wrapper;
        Main.layoutManager.uiGroup.add_child(this._barActor);

        const [, barW] = this._barActor.get_preferred_width(-1);
        const topInset = this._topPanelInsetForMonitor(monitorIdx);
        const targetX = Math.round(monitor.x + (monitor.width - barW) / 2);
        const targetY = topInset > 0 ? monitor.y + topInset + 8 : monitor.y + 12;

        this._barActor.set_position(targetX, targetY);
        Main.layoutManager.uiGroup.set_child_above_sibling(this._barActor, null);

        if (animationsEnabled()) {
            this._barActor.opacity = 0;
            this._barActor.translation_y = -14;
            this._barActor.ease({
                opacity: 255,
                translation_y: 0,
                duration: 150,
                mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            });
        }
    }

    _hideOverlay(immediate) {
        this._barVisible = false;
        this._barMode = null;
        this._hoveredEntry = null;
        this._zoneEntries = [];
        this._hintLabel = null;

        if (this._workareasId) {
            try { global.display.disconnect(this._workareasId); } catch (_e) {}
            this._workareasId = 0;
        }
        if (this._stageKeyId) {
            try { global.stage.disconnect(this._stageKeyId); } catch (_e) {}
            this._stageKeyId = 0;
        }
        if (this._modalGrab) {
            try { Main.popModal(this._modalGrab); } catch (_e) {}
            this._modalGrab = null;
        }
        if (this._backdrop) {
            this._backdrop.destroy();
            this._backdrop = null;
        }
        if (this._previewActor) {
            this._previewActor.destroy();
            this._previewActor = null;
        }
        if (this._barActor) {
            const actor = this._barActor;
            this._barActor = null;
            if (!immediate && animationsEnabled()) {
                actor.reactive = false;
                this._closingActors.add(actor);
                actor.ease({
                    opacity: 0,
                    translation_y: -10,
                    duration: 110,
                    mode: Clutter.AnimationMode.EASE_IN_QUAD,
                    onComplete: () => {
                        this._closingActors.delete(actor);
                        try { actor.destroy(); } catch (_e) {}
                    },
                });
            } else {
                actor.destroy();
            }
        }
    }

    _showPreview(monitorIdx, zone) {
        if (!this._previewActor)
            return;
        const workArea = Main.layoutManager.getWorkAreaForMonitor(monitorIdx);
        const gap = this._settings?.get_int('snap-gap') ?? 6;
        const rect = computeZoneRect(workArea, zone, gap);
        if (rect.width <= 0 || rect.height <= 0) {
            this._hidePreview();
            return;
        }
        const wasVisible = this._previewActor.visible;
        this._previewActor.show();
        if (this._barActor)
            Main.layoutManager.uiGroup.set_child_below_sibling(this._previewActor, this._barActor);

        if (animationsEnabled()) {
            if (!wasVisible) {
                this._previewActor.set_position(rect.x, rect.y);
                this._previewActor.set_size(rect.width, rect.height);
                this._previewActor.opacity = 0;
                this._previewActor.ease({
                    opacity: 255,
                    duration: 110,
                    mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                });
            } else {
                this._previewActor.ease({
                    x: rect.x,
                    y: rect.y,
                    width: rect.width,
                    height: rect.height,
                    opacity: 255,
                    duration: 120,
                    mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                });
            }
        } else {
            this._previewActor.set_position(rect.x, rect.y);
            this._previewActor.set_size(rect.width, rect.height);
            this._previewActor.opacity = 255;
        }
    }

    _hidePreview() {
        if (!this._previewActor)
            return;
        this._previewActor.remove_all_transitions?.();
        this._previewActor.hide();
        this._previewActor.opacity = 0;
    }

    _applyTilingHandoff(win) {
        if (!isPopAutoTilingActive())
            return true;
        const handoff = this._settings?.get_string('tiling-handoff') ?? 'disable-tiling';
        if (handoff === 'hide-while-tiling') {
            Main.notify('02 Snap Layouts', 'Disable Auto-Tiling (Super+Y) to snap windows');
            return false;
        }
        if (handoff === 'float-window') {
            if (floatWindowInPopShell(win))
                return true;
            Main.notify('02 Snap Layouts', 'Could not float this window. Auto-Tiling is still on.');
            return false;
        }
        return setPopAutoTiling(false);
    }

    _snapWindowToZone(win, monitorIdx, zone) {
        if (!this._settings?.get_boolean('enabled') || !isSnappableWindow(win))
            return;
        if (!this._applyTilingHandoff(win))
            return;

        const workArea = Main.layoutManager.getWorkAreaForMonitor(monitorIdx);
        const gap = this._settings?.get_int('snap-gap') ?? 6;
        const rect = computeZoneRect(workArea, zone, gap);
        if (rect.width <= 0 || rect.height <= 0)
            return;

        const wasMaximized = safeUnmaximize(win);
        try {
            if (win.minimized)
                win.unminimize();
            win.move_resize_frame(true, rect.x, rect.y, rect.width, rect.height);
            win.activate(global.get_current_time());
        } catch (error) {
            console.warn(`02-snap-layout: move_resize_frame failed: ${error.message}`);
            return;
        }

        const idleId = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._removeTimer(idleId);
            try {
                if (win.get_compositor_private?.())
                    win.move_resize_frame(true, rect.x, rect.y, rect.width, rect.height);
            } catch (_error) {}
            return GLib.SOURCE_REMOVE;
        });
        this._addTimer(idleId);

        if (wasMaximized) {
            const delayId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 60, () => {
                this._removeTimer(delayId);
                try {
                    if (win.get_compositor_private?.())
                        win.move_resize_frame(true, rect.x, rect.y, rect.width, rect.height);
                } catch (_error) {}
                return GLib.SOURCE_REMOVE;
            });
            this._addTimer(delayId);
        }
    }

    _togglePicker() {
        if (this._barMode === 'picker' && this._barVisible) {
            this._hideOverlay(false);
            return;
        }
        if (!this._canSnap())
            return;
        const win = global.display.focus_window;
        if (!isSnappableWindow(win))
            return;
        const monitorIdx = typeof win.get_monitor === 'function'
            ? win.get_monitor()
            : (Main.layoutManager.primaryIndex ?? 0);
        this._showOverlay('picker', monitorIdx, win);
    }

    _syncPanelButton() {
        const shouldShow = this._canSnap() && this._settings.get_boolean('show-panel-button');
        if (shouldShow && !this._panelButton)
            this._createPanelButton();
        else if (!shouldShow && this._panelButton)
            this._destroyPanelButton();
    }

    _createPanelButton() {
        const btn = new PanelMenu.Button(0.5, '02 Snap Layouts', false);
        const icon = new St.Icon({
            icon_name: 'view-grid-symbolic',
            style_class: 'system-status-icon',
        });
        btn.add_child(icon);

        const gridItem = new PopupMenu.PopupBaseMenuItem({ reactive: false, can_focus: false });
        const gridCol = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: 'o2os-snap-menu-grid',
        });
        for (let i = 0; i < SNAP_LAYOUTS.length; i += 2) {
            const pairRow = new St.BoxLayout({ style_class: 'o2os-snap-menu-row' });
            for (const layout of SNAP_LAYOUTS.slice(i, i + 2)) {
                const card = new St.Widget({
                    style_class: 'o2os-snap-card',
                    width: CARD_WIDTH + 8,
                    height: CARD_HEIGHT + 8,
                    reactive: true,
                });
                const area = { x: 4, y: 4, width: CARD_WIDTH, height: CARD_HEIGHT };
                for (const zone of layout.zones) {
                    const rect = computeZoneRect(area, zone, CARD_GAP);
                    const zBtn = new St.Button({
                        style_class: 'o2os-snap-zone',
                        reactive: true,
                        can_focus: true,
                        track_hover: true,
                        accessible_name: `${layout.label}: ${zone.label}`,
                        x: rect.x,
                        y: rect.y,
                        width: Math.max(4, rect.width),
                        height: Math.max(4, rect.height),
                    });
                    zBtn.connect('clicked', () => {
                        btn.menu.close();
                        const win = global.display.focus_window;
                        if (isSnappableWindow(win)) {
                            const monIdx = typeof win.get_monitor === 'function'
                                ? win.get_monitor()
                                : (Main.layoutManager.primaryIndex ?? 0);
                            this._snapWindowToZone(win, monIdx, zone);
                        }
                    });
                    card.add_child(zBtn);
                }
                pairRow.add_child(card);
            }
            gridCol.add_child(pairRow);
        }
        gridItem.add_child(gridCol);
        btn.menu.addMenuItem(gridItem);

        btn.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        const tileSwitch = new PopupMenu.PopupSwitchMenuItem('Auto-Tiling (Super+Y)', isPopAutoTilingActive());
        tileSwitch.connect('toggled', (_item, state) => {
            setPopAutoTiling(state);
        });
        btn.menu.addMenuItem(tileSwitch);
        this._panelTileSwitch = tileSwitch;

        btn.menu.connect('open-state-changed', (_m, open) => {
            if (open && this._panelTileSwitch)
                this._panelTileSwitch.setToggleState(isPopAutoTilingActive());
        });

        Main.panel.addToStatusArea('02-snap-layout', btn);
        this._panelButton = btn;
    }

    _destroyPanelButton() {
        this._panelTileSwitch = null;
        if (this._panelButton) {
            this._panelButton.destroy();
            this._panelButton = null;
        }
    }
}
