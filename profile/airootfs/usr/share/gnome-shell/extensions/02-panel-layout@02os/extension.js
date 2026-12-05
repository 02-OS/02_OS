import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as AppFavorites from 'resource:///org/gnome/shell/ui/appFavorites.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const INTERFACE_SCHEMA = 'org.gnome.desktop.interface';
const POP_SHELL_SCHEMA = 'org.gnome.shell.extensions.pop-shell';
const DBUS_BUS_NAME = 'xyz.o2os.DesktopControl';
const DBUS_OBJECT_PATH = '/xyz/o2os/DesktopControl';
const DBUS_IFACE_XML = `
<node>
  <interface name="xyz.o2os.DesktopControl">
    <method name="SetAutoTiling">
      <arg type="b" direction="in" name="enabled"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <method name="GetAutoTiling">
      <arg type="b" direction="out" name="enabled"/>
    </method>
    <method name="ReloadShellTheme">
      <arg type="b" direction="out" name="ok"/>
    </method>
  </interface>
</node>
`;

const MIN_TASKBAR_HEIGHT = 38;
const MAX_TASKBAR_HEIGHT = 64;

function openOptionalSchema(schemaId) {
    try {
        const source = Gio.SettingsSchemaSource?.get_default?.();
        const schema = source?.lookup?.(schemaId, true);
        if (!schema)
            return null;
        return Gio.Settings.new_full(schema, null, null);
    } catch (_error) {
        return null;
    }
}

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

function readPopAutoTiling() {
    const pop = globalThis.popShellExtension;
    if (pop && 'auto_tiler' in pop)
        return Boolean(pop.auto_tiler);
    const toggleItem = findPopShellSwitchItem();
    if (toggleItem)
        return Boolean(toggleItem.state);
    const settings = openOptionalSchema(POP_SHELL_SCHEMA);
    if (settings) {
        try {
            return settings.get_boolean('tile-by-default');
        } catch (_error) {}
    }
    return false;
}

function writePopAutoTiling(enabled) {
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
    const settings = openOptionalSchema(POP_SHELL_SCHEMA);
    if (settings) {
        try {
            return settings.set_boolean('tile-by-default', target);
        } catch (_error) {
            return false;
        }
    }
    return false;
}

export default class PanelLayoutExtension extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._ifaceSettings = openOptionalSchema(INTERFACE_SCHEMA);
        this._syncingClock = false;
        this._unifiedActive = false;
        this._positioning = false;
        this._repositionIdleId = 0;
        this._rebuildIdleId = 0;

        this._settingsIds = [];
        this._ifaceIds = [];
        this._unifiedSignals = [];
        this._panelBoxSignals = [];
        this._boxChildSignals = [];
        this._appSignals = [];
        this._suspendedDocks = new Map();
        this._savedMenus = new Map();
        this._savedDateMenu = null;
        this._savedPanelHeight = -1;

        this._taskbarBox = null;
        this._iconsBox = null;
        this._tooltip = null;
        this._contextMenu = null;
        this._contextMenuManager = null;
        this._contextCloseIdleId = 0;

        this._dbusExported = null;
        this._dbusNameId = 0;

        this._syncInitialClockSeconds();
        this._connectSettings();
        this._exportDbus();
        this._applyLayout();
    }

    disable() {
        this._unexportDbus();
        this._exitUnifiedBottom();
        this._disconnectSettings();
        this._settings = null;
        this._ifaceSettings = null;
    }

    _syncInitialClockSeconds() {
        if (!this._ifaceSettings)
            return;
        this._syncingClock = true;
        try {
            const ifaceVal = this._ifaceSettings.get_boolean('clock-show-seconds');
            if (this._settings.get_boolean('clock-show-seconds') !== ifaceVal)
                this._settings.set_boolean('clock-show-seconds', ifaceVal);
        } catch (_error) {
            // Ignore missing clock-show-seconds in stubbed schemas.
        } finally {
            this._syncingClock = false;
        }
    }

    _connectSettings() {
        this._settingsIds.push(
            this._settings.connect('changed::layout-mode', () => this._applyLayout()),
            this._settings.connect('changed::taskbar-height', () => {
                if (this._unifiedActive) {
                    this._positionBottomPanel();
                    this._scheduleRebuildApps();
                }
            }),
            this._settings.connect('changed::center-taskbar-apps', () => {
                if (this._unifiedActive)
                    this._placeTaskbarBox();
            }),
            this._settings.connect('changed::clock-show-seconds', () => {
                if (this._syncingClock || !this._ifaceSettings)
                    return;
                this._syncingClock = true;
                try {
                    this._ifaceSettings.set_boolean(
                        'clock-show-seconds',
                        this._settings.get_boolean('clock-show-seconds'),
                    );
                } catch (_error) {} finally {
                    this._syncingClock = false;
                }
            }),
        );

        if (this._ifaceSettings) {
            this._ifaceIds.push(
                this._ifaceSettings.connect('changed::clock-show-seconds', () => {
                    if (this._syncingClock)
                        return;
                    this._syncingClock = true;
                    try {
                        this._settings.set_boolean(
                            'clock-show-seconds',
                            this._ifaceSettings.get_boolean('clock-show-seconds'),
                        );
                    } catch (_error) {} finally {
                        this._syncingClock = false;
                    }
                }),
            );
        }
    }

    _disconnectSettings() {
        for (const id of this._settingsIds) {
            try { this._settings?.disconnect(id); } catch (_e) {}
        }
        this._settingsIds = [];
        for (const id of this._ifaceIds) {
            try { this._ifaceSettings?.disconnect(id); } catch (_e) {}
        }
        this._ifaceIds = [];
    }

    _exportDbus() {
        const impl = {
            SetAutoTiling(enabled) {
                try {
                    return writePopAutoTiling(Boolean(enabled));
                } catch (error) {
                    console.warn(`02-panel-layout: SetAutoTiling failed: ${error.message}`);
                    return false;
                }
            },
            GetAutoTiling() {
                try {
                    return readPopAutoTiling();
                } catch (_error) {
                    return false;
                }
            },
            ReloadShellTheme() {
                try {
                    if (typeof globalThis.o2osShellThemeReload === 'function')
                        return Boolean(globalThis.o2osShellThemeReload());
                    return false;
                } catch (error) {
                    console.warn(`02-panel-layout: ReloadShellTheme failed: ${error.message}`);
                    return false;
                }
            },
        };
        try {
            this._dbusExported = Gio.DBusExportedObject.wrapJSObject(DBUS_IFACE_XML, impl);
            this._dbusExported.export(Gio.DBus.session, DBUS_OBJECT_PATH);
            this._dbusNameId = Gio.bus_own_name(
                Gio.BusType.SESSION,
                DBUS_BUS_NAME,
                Gio.BusNameOwnerFlags.REPLACE,
                null,
                null,
                null,
            );
        } catch (error) {
            console.warn(`02-panel-layout: failed to export D-Bus helper: ${error.message}`);
        }
    }

    _unexportDbus() {
        if (this._dbusNameId) {
            try { Gio.bus_unown_name(this._dbusNameId); } catch (_e) {}
            this._dbusNameId = 0;
        }
        if (this._dbusExported) {
            try { this._dbusExported.unexport(); } catch (_e) {}
            this._dbusExported = null;
        }
    }

    _taskbarHeight() {
        const raw = this._settings?.get_int('taskbar-height') ?? 48;
        return Math.max(MIN_TASKBAR_HEIGHT, Math.min(MAX_TASKBAR_HEIGHT, raw));
    }

    _applyLayout() {
        const mode = this._settings?.get_string('layout-mode') ?? 'floating-dock';
        if (mode === 'unified-bottom')
            this._enterUnifiedBottom();
        else
            this._exitUnifiedBottom();
    }

    _enterUnifiedBottom() {
        if (this._unifiedActive) {
            this._positionBottomPanel();
            this._placeTaskbarBox();
            this._scheduleRebuildApps();
            return;
        }
        this._unifiedActive = true;
        this._savedPanelHeight = Main.panel.height;

        Main.panel.add_style_class_name('o2os-unified-panel');
        Main.layoutManager.panelBox.add_style_class_name('o2os-unified-panel');
        Main.layoutManager.uiGroup.add_style_class_name('o2os-unified-panel');

        this._moveDateMenuRight();
        this._buildTaskbarBox();
        this._placeTaskbarBox();
        this._rebuildApps();
        this._applyMenuArrowSide(St.Side.BOTTOM);
        this._suspendDashToDock();
        this._positionBottomPanel();
        this._scheduleReposition();

        this._unifiedSignals.push(
            [Main.layoutManager, Main.layoutManager.connect('monitors-changed', () => {
                this._suspendDashToDock();
                this._positionBottomPanel();
                this._scheduleReposition();
            })],
            [Main.layoutManager.uiGroup, Main.layoutManager.uiGroup.connect('child-added', (_parent, actor) => {
                if (actor?.name === 'dashtodockContainer')
                    this._suspendSingleDock(actor);
            })],
            [Main.overview, Main.overview.connect('showing', () => {
                this._hideTooltip();
                this._closeContextMenu();
            })],
        );

        const panelBox = Main.layoutManager.panelBox;
        this._panelBoxSignals.push(
            [panelBox, panelBox.connect('notify::y', () => {
                if (this._unifiedActive && !this._positioning)
                    this._scheduleReposition();
            })],
            [panelBox, panelBox.connect('notify::height', () => {
                if (this._unifiedActive && !this._positioning)
                    this._scheduleReposition();
            })],
        );

        for (const box of [Main.panel._leftBox, Main.panel._centerBox, Main.panel._rightBox]) {
            if (!box)
                continue;
            this._boxChildSignals.push([
                box,
                box.connect('child-added', () => {
                    if (this._unifiedActive)
                        this._applyMenuArrowSide(St.Side.BOTTOM);
                }),
            ]);
        }

        const favorites = AppFavorites.getAppFavorites();
        const appSystem = Shell.AppSystem.get_default();
        const tracker = Shell.WindowTracker.get_default();
        this._appSignals.push(
            [favorites, favorites.connect('changed', () => this._scheduleRebuildApps())],
            [appSystem, appSystem.connect('app-state-changed', () => this._scheduleRebuildApps())],
            [tracker, tracker.connect('notify::focus-app', () => this._scheduleRebuildApps())],
            [global.display, global.display.connect('window-created', () => this._scheduleRebuildApps())],
            [global.workspace_manager, global.workspace_manager.connect('active-workspace-changed', () => this._scheduleRebuildApps())],
        );
    }

    _exitUnifiedBottom() {
        if (this._repositionIdleId) {
            GLib.source_remove(this._repositionIdleId);
            this._repositionIdleId = 0;
        }
        if (this._rebuildIdleId) {
            GLib.source_remove(this._rebuildIdleId);
            this._rebuildIdleId = 0;
        }
        if (!this._unifiedActive)
            return;
        this._unifiedActive = false;

        for (const list of [this._unifiedSignals, this._panelBoxSignals, this._boxChildSignals, this._appSignals]) {
            for (const [obj, id] of list) {
                try { obj.disconnect(id); } catch (_e) {}
            }
            list.length = 0;
        }

        this._hideTooltip();
        this._closeContextMenu();
        this._destroyTaskbarBox();
        this._restoreDateMenu();
        this._restoreMenuArrowSide();
        this._restoreDashToDock();

        Main.panel.remove_style_class_name('o2os-unified-panel');
        Main.layoutManager.panelBox.remove_style_class_name('o2os-unified-panel');
        Main.layoutManager.uiGroup.remove_style_class_name('o2os-unified-panel');

        this._restoreTopPanel();
    }

    _scheduleReposition() {
        if (this._repositionIdleId)
            return;
        this._repositionIdleId = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._repositionIdleId = 0;
            if (this._unifiedActive)
                this._positionBottomPanel();
            return GLib.SOURCE_REMOVE;
        });
    }

    _positionBottomPanel() {
        const monitor = Main.layoutManager.primaryMonitor;
        const panelBox = Main.layoutManager.panelBox;
        if (!monitor || !panelBox)
            return;
        const height = this._taskbarHeight();
        const targetX = monitor.x;
        const targetY = monitor.y + monitor.height - height;
        this._positioning = true;
        try {
            Main.panel.set_height(height);
            panelBox.set_position(targetX, targetY);
            panelBox.set_size(monitor.width, height);
        } finally {
            this._positioning = false;
        }
        try {
            Main.layoutManager._queueUpdateRegions?.();
        } catch (_error) {}
    }

    _restoreTopPanel() {
        const monitor = Main.layoutManager.primaryMonitor;
        const panelBox = Main.layoutManager.panelBox;
        if (!panelBox)
            return;
        this._positioning = true;
        try {
            Main.panel.set_height(this._savedPanelHeight > 0 ? this._savedPanelHeight : -1);
            if (monitor) {
                panelBox.set_position(monitor.x, monitor.y);
                panelBox.set_size(monitor.width, -1);
            }
            Main.layoutManager._updateBoxes?.();
        } finally {
            this._positioning = false;
        }
        try {
            Main.layoutManager._queueUpdateRegions?.();
        } catch (_error) {}
    }

    _findChromeEntry(actor) {
        const tracked = Main.layoutManager._chrome?._trackedActors;
        if (!Array.isArray(tracked))
            return null;
        return tracked.find(entry => entry && entry.actor === actor) ?? null;
    }

    _suspendSingleDock(actor) {
        if (!actor || this._suspendedDocks.has(actor))
            return;
        const chromeEntry = this._findChromeEntry(actor);
        const record = {
            origVisible: actor.visible,
            origAffectsStruts: chromeEntry ? Boolean(chromeEntry.affectsStruts) : null,
            chromeEntry,
            visibleId: 0,
            destroyId: 0,
            guarding: false,
        };
        this._suspendedDocks.set(actor, record);

        if (chromeEntry)
            chromeEntry.affectsStruts = false;
        record.guarding = true;
        actor.visible = false;
        record.guarding = false;

        record.visibleId = actor.connect('notify::visible', () => {
            if (!this._unifiedActive || record.guarding)
                return;
            const entry = this._findChromeEntry(actor);
            if (entry && entry.affectsStruts) {
                record.chromeEntry = entry;
                entry.affectsStruts = false;
            }
            if (actor.visible) {
                record.guarding = true;
                actor.visible = false;
                record.guarding = false;
                Main.layoutManager._queueUpdateRegions?.();
            }
        });
        record.destroyId = actor.connect('destroy', () => {
            this._suspendedDocks.delete(actor);
        });
        Main.layoutManager._queueUpdateRegions?.();
    }

    _suspendDashToDock() {
        const uiChildren = Main.layoutManager.uiGroup?.get_children?.() ?? [];
        for (const child of uiChildren) {
            if (child?.name === 'dashtodockContainer')
                this._suspendSingleDock(child);
        }
        const tracked = Main.layoutManager._chrome?._trackedActors ?? [];
        for (const entry of tracked) {
            if (entry?.actor?.name === 'dashtodockContainer')
                this._suspendSingleDock(entry.actor);
        }
    }

    _restoreDashToDock() {
        for (const [actor, record] of this._suspendedDocks.entries()) {
            try {
                if (record.visibleId)
                    actor.disconnect(record.visibleId);
                if (record.destroyId)
                    actor.disconnect(record.destroyId);
            } catch (_error) {}
            try {
                const entry = this._findChromeEntry(actor) ?? record.chromeEntry;
                if (entry && record.origAffectsStruts !== null)
                    entry.affectsStruts = record.origAffectsStruts;
                actor.visible = record.origVisible;
            } catch (_error) {}
        }
        this._suspendedDocks.clear();
        try {
            Main.layoutManager._queueUpdateRegions?.();
        } catch (_error) {}
    }

    _moveDateMenuRight() {
        const dateMenu = Main.panel.statusArea?.dateMenu;
        const container = dateMenu?.container;
        const rightBox = Main.panel._rightBox;
        if (!container || !rightBox || this._savedDateMenu)
            return;
        const origParent = container.get_parent();
        if (!origParent)
            return;
        const siblings = origParent.get_children();
        const origIndex = siblings.indexOf(container);
        this._savedDateMenu = { container, dateMenu, origParent, origIndex };

        origParent.remove_child(container);
        rightBox.add_child(container);
        dateMenu.add_style_class_name?.('o2os-clock-right');
    }

    _restoreDateMenu() {
        if (!this._savedDateMenu)
            return;
        const { container, dateMenu, origParent, origIndex } = this._savedDateMenu;
        this._savedDateMenu = null;
        try {
            dateMenu.remove_style_class_name?.('o2os-clock-right');
            const currentParent = container.get_parent();
            if (currentParent)
                currentParent.remove_child(container);
            const targetIdx = Math.max(0, Math.min(origIndex, origParent.get_n_children()));
            origParent.insert_child_at_index(container, targetIdx);
        } catch (_error) {}
    }

    _applyMenuArrowSide(side) {
        const area = Main.panel.statusArea ?? {};
        for (const indicator of Object.values(area)) {
            const menu = indicator?.menu;
            if (!menu)
                continue;
            if (!this._savedMenus.has(menu)) {
                this._savedMenus.set(menu, {
                    arrowSide: menu._arrowSide,
                    userArrowSide: menu._boxPointer?._userArrowSide,
                    boxArrowSide: menu._boxPointer?._arrowSide,
                });
            }
            try {
                menu._arrowSide = side;
                if (menu._boxPointer) {
                    menu._boxPointer._userArrowSide = side;
                    menu._boxPointer._arrowSide = side;
                }
            } catch (_error) {}
        }
    }

    _restoreMenuArrowSide() {
        for (const [menu, saved] of this._savedMenus.entries()) {
            try {
                if (saved.arrowSide !== undefined)
                    menu._arrowSide = saved.arrowSide;
                if (menu._boxPointer) {
                    if (saved.userArrowSide !== undefined)
                        menu._boxPointer._userArrowSide = saved.userArrowSide;
                    if (saved.boxArrowSide !== undefined)
                        menu._boxPointer._arrowSide = saved.boxArrowSide;
                }
            } catch (_error) {}
        }
        this._savedMenus.clear();
    }

    _buildTaskbarBox() {
        if (this._taskbarBox)
            return;
        this._taskbarBox = new St.BoxLayout({
            style_class: 'o2os-taskbar-apps',
            y_align: Clutter.ActorAlign.CENTER,
        });

        const launcher = new St.Button({
            style_class: 'o2os-taskbar-launcher',
            reactive: true,
            can_focus: true,
            track_hover: true,
            accessible_name: 'Show Applications',
            y_align: Clutter.ActorAlign.CENTER,
            child: new St.Icon({
                icon_name: 'view-app-grid-symbolic',
                icon_size: 18,
            }),
        });
        launcher.connect('clicked', () => {
            this._hideTooltip();
            this._closeContextMenu();
            if (Main.overview.visible)
                Main.overview.hide();
            else
                Main.overview.showApps();
        });
        launcher.connect('notify::hover', () => {
            if (launcher.hover)
                this._showTooltip(launcher, 'Applications');
            else
                this._hideTooltip();
        });
        this._taskbarBox.add_child(launcher);

        const sep = new St.Widget({
            style_class: 'o2os-taskbar-sep',
            y_expand: true,
        });
        this._taskbarBox.add_child(sep);

        this._iconsBox = new St.BoxLayout({
            style_class: 'o2os-taskbar-icons',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._taskbarBox.add_child(this._iconsBox);
    }

    _placeTaskbarBox() {
        if (!this._taskbarBox)
            return;
        const currentParent = this._taskbarBox.get_parent();
        if (currentParent)
            currentParent.remove_child(this._taskbarBox);

        const centered = this._settings?.get_boolean('center-taskbar-apps') ?? true;
        if (centered && Main.panel._centerBox) {
            Main.panel._centerBox.add_child(this._taskbarBox);
        } else if (Main.panel._leftBox) {
            const count = Main.panel._leftBox.get_n_children();
            const insertAt = Math.min(1, count);
            Main.panel._leftBox.insert_child_at_index(this._taskbarBox, insertAt);
        }
    }

    _destroyTaskbarBox() {
        if (this._taskbarBox) {
            const parent = this._taskbarBox.get_parent();
            if (parent)
                parent.remove_child(this._taskbarBox);
            this._taskbarBox.destroy();
            this._taskbarBox = null;
        }
        this._iconsBox = null;
    }

    _scheduleRebuildApps() {
        if (!this._unifiedActive || this._rebuildIdleId)
            return;
        this._rebuildIdleId = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._rebuildIdleId = 0;
            if (this._unifiedActive)
                this._rebuildApps();
            return GLib.SOURCE_REMOVE;
        });
    }

    _collectApps() {
        const seen = new Set();
        const ordered = [];
        const favorites = AppFavorites.getAppFavorites().getFavorites();
        for (const app of favorites) {
            const id = app?.get_id?.();
            if (!id || seen.has(id))
                continue;
            seen.add(id);
            ordered.push(app);
        }
        const running = Shell.AppSystem.get_default().get_running();
        for (const app of running) {
            const id = app?.get_id?.();
            if (!id || seen.has(id))
                continue;
            seen.add(id);
            ordered.push(app);
        }
        return ordered;
    }

    _rebuildApps() {
        if (!this._iconsBox)
            return;
        this._hideTooltip();
        this._iconsBox.destroy_all_children();

        const height = this._taskbarHeight();
        const iconSize = Math.max(20, Math.min(34, height - 16));
        const focusApp = Shell.WindowTracker.get_default().focus_app;
        const apps = this._collectApps();

        for (const app of apps) {
            const windows = app.get_windows().filter(w => !w.is_skip_taskbar());
            const isRunning = app.state === Shell.AppState.RUNNING || windows.length > 0;
            const isFocused = Boolean(focusApp && focusApp.get_id() === app.get_id() && isRunning);

            const content = new St.BoxLayout({
                orientation: Clutter.Orientation.VERTICAL,
                style_class: 'o2os-taskbar-app-box',
                x_align: Clutter.ActorAlign.CENTER,
                y_align: Clutter.ActorAlign.CENTER,
            });
            const icon = app.create_icon_texture(iconSize);
            icon.set_x_align(Clutter.ActorAlign.CENTER);
            content.add_child(icon);

            const dotClass = isFocused
                ? 'o2os-task-dot o2os-task-dot-focused'
                : isRunning
                    ? 'o2os-task-dot'
                    : 'o2os-task-dot-hidden';
            const dot = new St.Widget({
                style_class: dotClass,
                x_align: Clutter.ActorAlign.CENTER,
            });
            content.add_child(dot);

            let btnClass = 'o2os-taskbar-app';
            if (isRunning)
                btnClass += ' o2os-taskbar-app-running';
            if (isFocused)
                btnClass += ' o2os-taskbar-app-focused';

            const btn = new St.Button({
                style_class: btnClass,
                reactive: true,
                can_focus: true,
                track_hover: true,
                accessible_name: app.get_name(),
                y_align: Clutter.ActorAlign.CENTER,
                child: content,
            });

            btn.connect('button-press-event', (_actor, event) => {
                const mouseBtn = event.get_button();
                this._hideTooltip();
                if (mouseBtn === 2) {
                    this._closeContextMenu();
                    app.open_new_window(-1);
                    return Clutter.EVENT_STOP;
                }
                if (mouseBtn === 3) {
                    this._openAppContextMenu(btn, app, isRunning);
                    return Clutter.EVENT_STOP;
                }
                return Clutter.EVENT_PROPAGATE;
            });
            btn.connect('clicked', () => {
                this._hideTooltip();
                this._closeContextMenu();
                this._activateOrCycleApp(app);
            });
            btn.connect('notify::hover', () => {
                if (btn.hover)
                    this._showTooltip(btn, app.get_name());
                else
                    this._hideTooltip();
            });
            this._iconsBox.add_child(btn);
        }
    }

    _activateOrCycleApp(app) {
        const wins = app.get_windows().filter(w => !w.is_skip_taskbar());
        if (wins.length === 0) {
            app.open_new_window(-1);
            return;
        }
        const focusedWin = global.display.focus_window;
        const focusIdx = focusedWin ? wins.indexOf(focusedWin) : -1;
        if (focusIdx >= 0) {
            if (wins.length === 1) {
                wins[0].minimize();
            } else {
                const nextWin = wins[(focusIdx + 1) % wins.length];
                Main.activateWindow(nextWin);
            }
            return;
        }
        const visibleWin = wins.find(w => !w.minimized) ?? wins[0];
        Main.activateWindow(visibleWin);
    }

    _openAppContextMenu(sourceActor, app, isRunning) {
        this._closeContextMenu();
        const menu = new PopupMenu.PopupMenu(sourceActor, 0.5, St.Side.BOTTOM);
        menu.actor.add_style_class_name('o2os-taskbar-context');
        menu.addAction('New Window', () => app.open_new_window(-1));

        const favorites = AppFavorites.getAppFavorites();
        const appId = app.get_id();
        if (favorites.isFavorite(appId))
            menu.addAction('Unpin from Taskbar', () => favorites.removeFavorite(appId));
        else if (app.can_open_new_window?.() || !app.is_window_backed?.())
            menu.addAction('Pin to Taskbar', () => favorites.addFavorite(appId));

        if (isRunning) {
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            menu.addAction('Quit', () => app.request_quit());
        }

        Main.layoutManager.uiGroup.add_child(menu.actor);
        this._contextMenuManager = new PopupMenu.PopupMenuManager(sourceActor);
        this._contextMenuManager.addMenu(menu);
        this._contextMenu = menu;
        menu.connect('open-state-changed', (_m, open) => {
            if (!open && !this._contextCloseIdleId) {
                this._contextCloseIdleId = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                    this._contextCloseIdleId = 0;
                    if (this._contextMenu === menu)
                        this._closeContextMenu();
                    return GLib.SOURCE_REMOVE;
                });
            }
        });
        menu.open(true);
    }

    _closeContextMenu() {
        if (this._contextCloseIdleId) {
            GLib.source_remove(this._contextCloseIdleId);
            this._contextCloseIdleId = 0;
        }
        if (this._contextMenu) {
            const menu = this._contextMenu;
            this._contextMenu = null;
            try {
                this._contextMenuManager?.removeMenu(menu);
            } catch (_e) {}
            try {
                menu.destroy();
            } catch (_e) {}
        }
        this._contextMenuManager = null;
    }

    _showTooltip(anchor, text) {
        if (!text || !anchor)
            return;
        if (!this._tooltip) {
            this._tooltip = new St.Label({
                style_class: 'o2os-taskbar-tooltip',
                reactive: false,
            });
            Main.layoutManager.uiGroup.add_child(this._tooltip);
        }
        this._tooltip.set_text(text);
        this._tooltip.show();
        const [ax, ay] = anchor.get_transformed_position();
        const [aw] = anchor.get_transformed_size();
        const [, tw] = this._tooltip.get_preferred_width(-1);
        const [, th] = this._tooltip.get_preferred_height(-1);
        const monitor = Main.layoutManager.primaryMonitor;
        let tx = Math.round(ax + (aw - tw) / 2);
        if (monitor)
            tx = Math.max(monitor.x + 8, Math.min(monitor.x + monitor.width - tw - 8, tx));
        const ty = Math.round(ay - th - 10);
        this._tooltip.set_position(tx, ty);
        Main.layoutManager.uiGroup.set_child_above_sibling(this._tooltip, null);
    }

    _hideTooltip() {
        if (this._tooltip) {
            this._tooltip.destroy();
            this._tooltip = null;
        }
    }
}
