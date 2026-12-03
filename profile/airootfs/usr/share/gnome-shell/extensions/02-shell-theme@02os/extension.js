import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

export default class ZeroTwoShellThemeExtension extends Extension {
    enable() {
        this._userCssFile = Gio.File.new_for_path(
            GLib.build_filenamev([GLib.get_user_config_dir(), 'gnome-shell', 'gnome-shell.css'])
        );
        this._loadedFile = null;
        this._monitor = null;
        this._monitorId = 0;

        this._applyUserStylesheet();
        try {
            const parent = this._userCssFile.get_parent();
            if (parent && parent.query_exists(null)) {
                this._monitor = this._userCssFile.monitor_file(Gio.FileMonitorFlags.NONE, null);
                this._monitorId = this._monitor.connect('changed', (_mon, _f, _o, eventType) => {
                    if (
                        eventType === Gio.FileMonitorEvent.CHANGES_DONE_HINT ||
                        eventType === Gio.FileMonitorEvent.CREATED ||
                        eventType === Gio.FileMonitorEvent.DELETED ||
                        eventType === Gio.FileMonitorEvent.MOVED_IN
                    ) {
                        this._applyUserStylesheet();
                    }
                });
            }
        } catch (error) {
            console.warn(`02-shell-theme: could not watch user stylesheet: ${error.message}`);
        }
    }

    _applyUserStylesheet() {
        const theme = St.ThemeContext.get_for_stage(global.stage)?.get_theme();
        if (!theme)
            return;
        if (this._loadedFile) {
            try {
                theme.unload_stylesheet(this._loadedFile);
            } catch (_error) {
                // Ignore if already unloaded during theme reload.
            }
            this._loadedFile = null;
        }
        if (this._userCssFile && this._userCssFile.query_exists(null)) {
            try {
                theme.load_stylesheet(this._userCssFile);
                this._loadedFile = this._userCssFile;
            } catch (error) {
                console.warn(`02-shell-theme: failed to load user stylesheet: ${error.message}`);
            }
        }
    }

    disable() {
        if (this._monitor) {
            if (this._monitorId) {
                this._monitor.disconnect(this._monitorId);
                this._monitorId = 0;
            }
            this._monitor.cancel();
            this._monitor = null;
        }
        if (this._loadedFile) {
            const theme = St.ThemeContext.get_for_stage(global.stage)?.get_theme();
            if (theme) {
                try {
                    theme.unload_stylesheet(this._loadedFile);
                } catch (_error) {
                    // Ignore teardown mismatch.
                }
            }
            this._loadedFile = null;
        }
        this._userCssFile = null;
    }
}
