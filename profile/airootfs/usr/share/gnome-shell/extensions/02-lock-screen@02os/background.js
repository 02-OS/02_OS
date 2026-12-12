import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

// GNOME 51 normally blurs the desktop on the unlock dialog. Insert a
// non-interactive layer immediately above that background, below the clock,
// notices and prompt. Nothing here owns focus, input or authentication.
export class LockBackground {
    constructor(shell, stage, settings) {
        this._shell = shell;
        this._stage = stage;
        this._settings = settings;
        this._generation = 0;
        this._signals = [];
        this._modeId = this._shell.sessionMode.connect('updated', () => this._sync());
        this._sync();
    }

    _sync() {
        const shield = this._shell.screenShield;
        const dialog = shield?._dialog;
        if (this._shell.sessionMode.currentMode !== 'unlock-dialog' ||
            this._shell.sessionMode.isGreeter || !dialog?._backgroundGroup) {
            // The dialog remains visible during its exit animation. Leave
            // its black backing in place until GNOME destroys the dialog.
            this._detach(false);
            return;
        }
        if (this._dialog === dialog)
            return;
        this._detach(true);
        this._dialog = dialog;
        this._layer = new Clutter.Actor({reactive: false});
        dialog.insert_child_above(this._layer, dialog._backgroundGroup);
        const watch = (object, signal, callback) => {
            if (object)
                this._signals.push([object, object.connect(signal, callback)]);
        };
        watch(dialog, 'destroy', () => this._detach(false));
        watch(this._shell.layoutManager, 'monitors-changed', () => this._render());
        watch(this._settings, 'changed::media', () => this._render());
        watch(dialog, 'notify::mapped', () => this._syncPlayback());
        for (const box of [shield._shortLightbox, shield._longLightbox])
            watch(box, 'notify::active', () => this._syncPlayback());
        this._render();
    }

    _render() {
        this._stop();
        this._layer.destroy_all_children();
        this._layer.set_size(this._stage.width, this._stage.height);
        this._screens = this._shell.layoutManager.monitors.map(({x, y, width, height}) => {
            const screen = new St.Widget({
                x, y, width, height, clip_to_allocation: true, reactive: false,
                style: 'background-color: #000000;',
            });
            this._layer.add_child(screen);
            return screen;
        });

        this._video = null;
        const name = this._settings?.get_string('media') ?? '';
        if (!/^[0-9a-f]{32}\.(png|webm)$/.test(name))
            return;
        const path = GLib.build_filenamev([GLib.get_user_data_dir(), '02os', 'lock-screen', name]);
        if (!GLib.file_test(path, GLib.FileTest.IS_REGULAR) ||
            GLib.file_test(path, GLib.FileTest.IS_SYMLINK))
            return;

        if (name.endsWith('.png')) {
            const uri = Gio.File.new_for_path(path).get_uri();
            for (const screen of this._screens) {
                screen.add_child(new St.Widget({
                    width: screen.width, height: screen.height, opacity: 188,
                    reactive: false,
                    style: `background-image: url("${uri}"); background-size: cover;`,
                }));
            }
        } else {
            this._video = path;
            this._syncPlayback();
        }
    }

    async _syncPlayback() {
        if (!this._video)
            return;
        const shield = this._shell.screenShield;
        if (!this._dialog?.mapped || shield?._longLightbox?.active ||
            shield?._shortLightbox?.active || !this._screens.length) {
            this._stop();
            return;
        }
        if (this._player)
            return;
        const generation = ++this._generation;
        try {
            const {LockVideo} = await import('./player.js');
            if (generation !== this._generation)
                return;
            this._player = new LockVideo(this._video,
                (pixels, width, height) => this._paint(pixels, width, height),
                error => this._failed(error));
        } catch (error) {
            if (generation === this._generation)
                this._failed(error);
        }
    }

    _paint(pixels, width, height) {
        if (!this._content) {
            this._content = St.ImageContent.new_with_preferred_size(width, height);
            for (const screen of this._screens) {
                const scale = Math.max(screen.width / width, screen.height / height);
                const w = Math.ceil(width * scale);
                const h = Math.ceil(height * scale);
                screen.add_child(new Clutter.Actor({
                    x: Math.floor((screen.width - w) / 2),
                    y: Math.floor((screen.height - h) / 2),
                    width: w, height: h, opacity: 188, reactive: false,
                    content: this._content,
                }));
            }
        }
        const context = this._stage.context.get_backend().get_cogl_context();
        this._content.set_data(context, pixels, Cogl.PixelFormat.RGBA_8888_PRE,
            width, height, width * 4);
    }

    _failed(error) {
        console.warn(`02 Lock Screen: ${error.message}`);
        this._video = null;
        this._stop();
        for (const screen of this._screens)
            screen.destroy_all_children();
    }

    _stop() {
        this._generation++;
        this._player?.stop();
        this._player = null;
        if (this._content) {
            for (const screen of this._screens)
                screen.destroy_all_children();
            this._content = null;
        }
    }

    _detach(removeLayer) {
        for (const [object, id] of this._signals)
            object.disconnect(id);
        this._signals = [];
        this._stop();
        if (removeLayer)
            this._layer?.destroy();
        this._layer = null;
        this._dialog = null;
        this._screens = [];
        this._video = null;
    }

    destroy() {
        this._shell.sessionMode.disconnect(this._modeId);
        this._detach(true);
        this._settings = null;
    }
}
