import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

const DEFAULT_LOGIN_DIR = '/var/lib/02os/login-screen';
const MEDIA_NAME_RE = /^[0-9a-f]{32}\.(png|webm)$/;

function publishedFile(path, type, limit) {
    try {
        const info = Gio.File.new_for_path(path).query_info(
            'standard::type,standard::size,unix::uid,unix::mode',
            Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, null);
        if (info.get_file_type() !== type)
            return false;
        if (path === DEFAULT_LOGIN_DIR || path.startsWith(`${DEFAULT_LOGIN_DIR}/`)) {
            if (info.get_attribute_uint32('unix::uid') !== 0 ||
                (info.get_attribute_uint32('unix::mode') & 0o022))
                return false;
        }
        return !limit || (info.get_size() > 0 && info.get_size() <= limit);
    } catch {
        return false;
    }
}

// GNOME 51 normally blurs the desktop on the unlock dialog and shows a solid
// black #lockDialogGroup on the GDM login screen. Insert a non-interactive
// layer behind the prompt without owning focus, input or authentication.
//
// Privacy boundary:
// - Unlock dialog (!isGreeter): reads only the signed-in user's private
//   GSettings key and ~/.local/share/02os/lock-screen/ copy.
// - GDM login screen (gdm && isGreeter): never reads user GSettings or home
//   directories; reads only admin-published media under /var/lib/02os/login-screen/.
export class LockBackground {
    constructor(shell, stage, settings, loginDir = DEFAULT_LOGIN_DIR) {
        this._shell = shell;
        this._stage = stage;
        this._settings = settings;
        this._loginDir = loginDir;
        this._generation = 0;
        this._signals = [];
        this._mode = null;
        this._host = null;
        this._dialog = null;
        this._layer = null;
        this._screens = [];
        this._video = null;
        this._player = null;
        this._content = null;
        this._modeId = this._shell.sessionMode.connect('updated', () => this._sync());
        this._sync();
    }

    _resolveLoginMediaPath() {
        if (!this._loginDir || !publishedFile(this._loginDir, Gio.FileType.DIRECTORY))
            return null;
        const activePath = GLib.build_filenamev([this._loginDir, 'active']);
        if (!publishedFile(activePath, Gio.FileType.REGULAR, 64))
            return null;
        let name = '';
        try {
            const [, contents] = Gio.File.new_for_path(activePath).load_contents(null);
            name = new TextDecoder().decode(contents).trim();
        } catch {
            return null;
        }
        if (!MEDIA_NAME_RE.test(name))
            return null;
        const mediaPath = GLib.build_filenamev([this._loginDir, name]);
        if (!publishedFile(mediaPath, Gio.FileType.REGULAR, 32 * 1024 * 1024))
            return null;
        return mediaPath;
    }

    _resolveUnlockMediaPath() {
        const name = this._settings?.get_string('media') ?? '';
        if (!MEDIA_NAME_RE.test(name))
            return null;
        const path = GLib.build_filenamev([GLib.get_user_data_dir(), '02os', 'lock-screen', name]);
        if (!GLib.file_test(path, GLib.FileTest.IS_REGULAR) ||
            GLib.file_test(path, GLib.FileTest.IS_SYMLINK))
            return null;
        return path;
    }

    _sync() {
        const shield = this._shell.screenShield;
        const mode = this._shell.sessionMode.currentMode;
        const isGreeter = Boolean(this._shell.sessionMode.isGreeter);

        if (mode === 'unlock-dialog' && !isGreeter && shield?._dialog?._backgroundGroup) {
            const dialog = shield._dialog;
            if (this._mode === 'unlock-dialog' && this._host === dialog)
                return;
            this._detach(true);
            this._mode = 'unlock-dialog';
            this._host = dialog;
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
            return;
        }

        if (mode === 'gdm' && isGreeter && shield?._lockDialogGroup) {
            const group = shield._lockDialogGroup;
            const loginPath = this._resolveLoginMediaPath();
            if (!loginPath) {
                this._detach(true);
                return;
            }
            if (this._mode === 'gdm' && this._host === group) {
                if (this._video !== loginPath)
                    this._render();
                return;
            }
            this._detach(true);
            this._mode = 'gdm';
            this._host = group;
            this._dialog = shield._dialog ?? group;
            this._layer = new Clutter.Actor({reactive: false});
            group.insert_child_at_index(this._layer, 0);
            const watch = (object, signal, callback) => {
                if (object)
                    this._signals.push([object, object.connect(signal, callback)]);
            };
            watch(group, 'destroy', () => this._detach(false));
            watch(group, 'child-added', () => {
                if (this._layer && group.get_child_at_index(0) !== this._layer)
                    group.set_child_below_sibling(this._layer, null);
            });
            watch(this._shell.layoutManager, 'monitors-changed', () => this._render());
            watch(group, 'notify::mapped', () => this._syncPlayback());
            for (const box of [shield._shortLightbox, shield._longLightbox])
                watch(box, 'notify::active', () => this._syncPlayback());
            this._render();
            return;
        }

        // In unlock-dialog exit animations, leave the black backing in place
        // until GNOME destroys the dialog. On GDM exit, tear down immediately.
        this._detach(this._mode === 'gdm');
    }

    _render() {
        this._stop();
        if (!this._layer)
            return;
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
        const path = this._mode === 'gdm'
            ? this._resolveLoginMediaPath()
            : this._resolveUnlockMediaPath();
        if (!path)
            return;

        if (path.endsWith('.png')) {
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
        if (!this._host?.mapped || shield?._longLightbox?.active ||
            shield?._shortLightbox?.active || !this._screens.length) {
            this._stop();
            return;
        }
        if (this._player)
            return;
        const generation = ++this._generation;
        try {
            // Never import the in-process GStreamer player in the greeter.
            const Player = this._mode === 'gdm'
                ? (await import('./loginVideo.js')).LoginVideo
                : (await import('./player.js')).LockVideo;
            if (generation !== this._generation)
                return;
            this._player = new Player(this._video,
                (pixels, width, height) => {
                    if (generation === this._generation)
                        this._paint(pixels, width, height);
                },
                error => {
                    if (generation === this._generation)
                        this._failed(error);
                });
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
        this._mode = null;
        this._host = null;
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
