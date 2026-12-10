import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const INTERFACE_SCHEMA = 'org.gnome.desktop.interface';
const LAYOUT_SCHEMA = 'org.gnome.shell.extensions.o2os-layout';
const DEBOUNCE_MS = 120;
const BAR_STYLE_CLASSES = ['o2os-bar-glass', 'o2os-bar-frosted', 'o2os-bar-solid'];
const VALID_BAR_STYLES = new Set(['glass', 'frosted', 'solid']);
const WATCHED_CSS_FILES = new Set(['gnome-shell.css', '02os-appearance.css']);
const IMPORT_LINE_RE = /^[ \t]*@import\s+(?:url\(\s*(?:"([^"]+)"|'([^']+)'|([^)\s]+))\s*\)|"([^"]+)"|'([^']+)')\s*;/gm;
const MAX_IMPORT_DEPTH = 8;
const WATCH_EVENTS = new Set([
    Gio.FileMonitorEvent.CHANGES_DONE_HINT,
    Gio.FileMonitorEvent.CREATED,
    Gio.FileMonitorEvent.MOVED_IN,
    Gio.FileMonitorEvent.DELETED,
    Gio.FileMonitorEvent.CHANGED,
]);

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

export default class ZeroTwoShellThemeExtension extends Extension {
    enable() {
        const configDir = GLib.build_filenamev([GLib.get_user_config_dir(), 'gnome-shell']);
        try {
            GLib.mkdir_with_parents(configDir, 0o755);
        } catch (error) {
            console.warn(`02-shell-theme: could not create ${configDir}: ${error.message}`);
        }

        this._configDirFile = Gio.File.new_for_path(configDir);
        this._userCssFile = Gio.File.new_for_path(
            GLib.build_filenamev([configDir, 'gnome-shell.css']),
        );
        this._bundledCssPath = this.dir
            ? GLib.build_filenamev([this.dir.get_path(), 'stylesheet.css'])
            : null;
        this._loadedFile = null;
        this._tempCssPath = null;
        this._generation = 0;
        this._debounceId = 0;
        this._fileMonitor = null;
        this._fileMonitorId = 0;
        this._dirMonitor = null;
        this._dirMonitorId = 0;
        this._ifaceSettings = null;
        this._ifaceChangedId = 0;
        this._layoutSettings = null;
        this._layoutChangedId = 0;

        this._attachMonitors();
        this._attachSettings();
        this._syncStyleClasses();
        this._applyUserStylesheet();

        globalThis.o2osShellThemeReload = () => {
            this._syncStyleClasses();
            this._applyUserStylesheet();
            return true;
        };
    }

    _attachMonitors() {
        try {
            this._fileMonitor = this._userCssFile.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, null);
            this._fileMonitorId = this._fileMonitor.connect('changed', (_mon, _file, _other, eventType) => {
                if (WATCH_EVENTS.has(eventType))
                    this._scheduleReload(DEBOUNCE_MS);
            });
        } catch (error) {
            console.warn(`02-shell-theme: could not watch user stylesheet file: ${error.message}`);
        }

        try {
            this._dirMonitor = this._configDirFile.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, null);
            this._dirMonitorId = this._dirMonitor.connect('changed', (_mon, file, otherFile, eventType) => {
                const name = file?.get_basename?.() ?? '';
                const otherName = otherFile?.get_basename?.() ?? '';
                const touchesWatched = WATCHED_CSS_FILES.has(name) || WATCHED_CSS_FILES.has(otherName);
                const renamedIn = eventType === Gio.FileMonitorEvent.RENAMED && touchesWatched;
                if (renamedIn || (WATCH_EVENTS.has(eventType) && touchesWatched))
                    this._scheduleReload(DEBOUNCE_MS);
            });
        } catch (error) {
            console.warn(`02-shell-theme: could not watch user stylesheet directory: ${error.message}`);
        }
    }

    _attachSettings() {
        this._ifaceSettings = openOptionalSchema(INTERFACE_SCHEMA);
        if (this._ifaceSettings) {
            this._ifaceChangedId = this._ifaceSettings.connect(
                'changed::color-scheme',
                () => this._syncStyleClasses(),
            );
        }

        this._layoutSettings = openOptionalSchema(LAYOUT_SCHEMA);
        if (this._layoutSettings) {
            this._layoutChangedId = this._layoutSettings.connect(
                'changed::bar-style',
                () => this._syncStyleClasses(),
            );
        }
    }

    _scheduleReload(delayMs) {
        if (this._debounceId) {
            GLib.source_remove(this._debounceId);
            this._debounceId = 0;
        }
        if (delayMs <= 0) {
            this._applyUserStylesheet();
            return;
        }
        this._debounceId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, delayMs, () => {
            this._debounceId = 0;
            this._applyUserStylesheet();
            return GLib.SOURCE_REMOVE;
        });
    }

    _classTargets() {
        const targets = [];
        if (Main.panel)
            targets.push(Main.panel);
        if (Main.layoutManager?.uiGroup)
            targets.push(Main.layoutManager.uiGroup);
        return targets;
    }

    _syncStyleClasses() {
        const isLight = this._ifaceSettings?.get_string('color-scheme') === 'prefer-light';
        let barStyle = 'glass';
        if (this._layoutSettings) {
            try {
                const raw = this._layoutSettings.get_string('bar-style');
                if (VALID_BAR_STYLES.has(raw))
                    barStyle = raw;
            } catch (_error) {
                barStyle = 'glass';
            }
        }
        const activeBarClass = `o2os-bar-${barStyle}`;

        for (const actor of this._classTargets()) {
            if (isLight)
                actor.add_style_class_name?.('o2os-light');
            else
                actor.remove_style_class_name?.('o2os-light');

            for (const cls of BAR_STYLE_CLASSES) {
                if (cls === activeBarClass)
                    actor.add_style_class_name?.(cls);
                else
                    actor.remove_style_class_name?.(cls);
            }
        }
    }

    _clearStyleClasses() {
        for (const actor of this._classTargets()) {
            actor.remove_style_class_name?.('o2os-light');
            for (const cls of BAR_STYLE_CLASSES)
                actor.remove_style_class_name?.(cls);
        }
    }

    _removeTempCss(path) {
        if (!path)
            return;
        try {
            GLib.unlink(path);
        } catch (_error) {
            // Ignore already-deleted temp file.
        }
    }

    _expandLocalImports(cssText, baseDir, seen = new Set(), depth = 0) {
        if (depth >= MAX_IMPORT_DEPTH || !cssText)
            return cssText;
        return cssText.replace(IMPORT_LINE_RE, (fullMatch, g1, g2, g3, g4, g5) => {
            const href = (g1 || g2 || g3 || g4 || g5 || '').trim();
            if (!href)
                return fullMatch;
            if (/^(?:https?|resource|data):/i.test(href))
                return fullMatch;
            let resolvedPath = href;
            if (/^file:\/\//i.test(resolvedPath)) {
                try {
                    resolvedPath = Gio.File.new_for_uri(resolvedPath).get_path() || '';
                } catch (_error) {
                    return fullMatch;
                }
            } else if (!GLib.path_is_absolute(resolvedPath)) {
                resolvedPath = GLib.build_filenamev([baseDir, resolvedPath]);
            }
            if (!resolvedPath || seen.has(resolvedPath))
                return '';
            try {
                const targetFile = Gio.File.new_for_path(resolvedPath);
                if (!targetFile.query_exists(null))
                    return fullMatch;
                const [ok, rawBytes] = targetFile.load_contents(null);
                if (!ok)
                    return fullMatch;
                const nextSeen = new Set(seen);
                nextSeen.add(resolvedPath);
                const importedText = new TextDecoder('utf-8').decode(rawBytes);
                const nextDir = GLib.path_get_dirname(resolvedPath);
                return this._expandLocalImports(importedText, nextDir, nextSeen, depth + 1);
            } catch (error) {
                console.warn(`02-shell-theme: failed to inline @import ${href}: ${error.message}`);
                return fullMatch;
            }
        });
    }

    _materializeVersionedCss() {
        if (!this._userCssFile || !this._userCssFile.query_exists(null))
            return null;
        try {
            const [ok, bytes] = this._userCssFile.load_contents(null);
            if (!ok)
                return null;
            const userPath = this._userCssFile.get_path();
            const baseDir = this._configDirFile?.get_path?.() || GLib.path_get_dirname(userPath);
            const rawText = new TextDecoder('utf-8').decode(bytes);
            const expandedText = this._expandLocalImports(rawText, baseDir, new Set([userPath]), 0);
            const outBytes = new TextEncoder().encode(expandedText);
            const runtimeDir = GLib.get_user_runtime_dir?.() || GLib.get_tmp_dir();
            GLib.mkdir_with_parents(runtimeDir, 0o700);
            this._generation += 1;
            const tempPath = GLib.build_filenamev([
                runtimeDir,
                `02os-shell-theme-${GLib.get_monotonic_time()}-${this._generation}.css`,
            ]);
            const tempFile = Gio.File.new_for_path(tempPath);
            tempFile.replace_contents(
                outBytes,
                null,
                false,
                Gio.FileCreateFlags.PRIVATE | Gio.FileCreateFlags.REPLACE_DESTINATION,
                null,
            );
            return { file: tempFile, path: tempPath };
        } catch (error) {
            console.warn(`02-shell-theme: failed to stage versioned stylesheet: ${error.message}`);
            return null;
        }
    }

    _applyUserStylesheet() {
        const themeContext = St.ThemeContext.get_for_stage(global.stage);
        const currentTheme = themeContext?.get_theme();
        if (!themeContext || !currentTheme)
            return;

        const prevLoadedPath = this._loadedFile?.get_path?.() ?? null;
        const prevTempPath = this._tempCssPath;
        const staged = this._materializeVersionedCss();
        const hasUserCss = staged !== null;

        let reloaded = false;
        try {
            const existingCustom = typeof currentTheme.get_custom_stylesheets === 'function'
                ? currentTheme.get_custom_stylesheets()
                : [];
            const freshTheme = new St.Theme({
                application_stylesheet: currentTheme.application_stylesheet ?? null,
                default_stylesheet: currentTheme.default_stylesheet ?? null,
                theme_stylesheet: currentTheme.theme_stylesheet ?? null,
            });
            for (const sheet of existingCustom) {
                const sheetPath = sheet?.get_path?.();
                if (!sheetPath)
                    continue;
                if (prevLoadedPath && sheetPath === prevLoadedPath)
                    continue;
                if (hasUserCss && this._bundledCssPath && sheetPath === this._bundledCssPath)
                    continue;
                try {
                    freshTheme.load_stylesheet(sheet);
                } catch (_error) {
                    // Preserve surviving stylesheets even if one fails.
                }
            }
            if (staged) {
                freshTheme.load_stylesheet(staged.file);
            } else if (this._bundledCssPath && GLib.file_test(this._bundledCssPath, GLib.FileTest.IS_REGULAR)) {
                freshTheme.load_stylesheet(Gio.File.new_for_path(this._bundledCssPath));
            }
            themeContext.set_theme(freshTheme);
            this._loadedFile = staged ? staged.file : null;
            this._tempCssPath = staged ? staged.path : null;
            reloaded = true;
        } catch (error) {
            console.warn(`02-shell-theme: full St.Theme rebuild failed, using incremental reload: ${error.message}`);
        }

        if (!reloaded) {
            if (this._loadedFile) {
                try {
                    currentTheme.unload_stylesheet(this._loadedFile);
                } catch (_error) {}
                this._loadedFile = null;
            }
            if (staged) {
                try {
                    currentTheme.load_stylesheet(staged.file);
                    this._loadedFile = staged.file;
                    this._tempCssPath = staged.path;
                } catch (error) {
                    console.warn(`02-shell-theme: failed to load stylesheet: ${error.message}`);
                    this._removeTempCss(staged.path);
                    this._tempCssPath = null;
                }
            } else {
                this._tempCssPath = null;
            }
            try {
                themeContext.set_theme(currentTheme);
            } catch (_error) {}
        }

        if (prevTempPath && prevTempPath !== this._tempCssPath)
            this._removeTempCss(prevTempPath);
    }

    disable() {
        if (globalThis.o2osShellThemeReload)
            delete globalThis.o2osShellThemeReload;

        if (this._debounceId) {
            GLib.source_remove(this._debounceId);
            this._debounceId = 0;
        }
        if (this._fileMonitor) {
            if (this._fileMonitorId) {
                this._fileMonitor.disconnect(this._fileMonitorId);
                this._fileMonitorId = 0;
            }
            this._fileMonitor.cancel();
            this._fileMonitor = null;
        }
        if (this._dirMonitor) {
            if (this._dirMonitorId) {
                this._dirMonitor.disconnect(this._dirMonitorId);
                this._dirMonitorId = 0;
            }
            this._dirMonitor.cancel();
            this._dirMonitor = null;
        }
        if (this._ifaceSettings) {
            if (this._ifaceChangedId) {
                this._ifaceSettings.disconnect(this._ifaceChangedId);
                this._ifaceChangedId = 0;
            }
            this._ifaceSettings = null;
        }
        if (this._layoutSettings) {
            if (this._layoutChangedId) {
                this._layoutSettings.disconnect(this._layoutChangedId);
                this._layoutChangedId = 0;
            }
            this._layoutSettings = null;
        }

        this._clearStyleClasses();

        const themeContext = St.ThemeContext.get_for_stage(global.stage);
        const theme = themeContext?.get_theme();
        if (theme && this._loadedFile) {
            try {
                theme.unload_stylesheet(this._loadedFile);
                themeContext.set_theme(theme);
            } catch (_error) {}
        }
        this._loadedFile = null;
        this._removeTempCss(this._tempCssPath);
        this._tempCssPath = null;
        this._userCssFile = null;
        this._configDirFile = null;
        this._bundledCssPath = null;
    }
}
