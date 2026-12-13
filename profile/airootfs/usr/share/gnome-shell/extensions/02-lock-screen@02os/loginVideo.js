// GDM must never initialize a media framework on the Shell thread. The two
// children run sequentially as the greeter, with no desktop/session environment.
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

const INPUT = ['-v', 'error', '-protocol_whitelist', 'file', '-f', 'matroska',
    '-max_pixels', '921600'];
const STARTUP_MS = 5000;
const FRAME_MS = 2000;

export class LoginVideo {
    constructor(path, onFrame, onFailure) {
        this._onFrame = onFrame;
        this._onFailure = onFailure;
        this._cancel = new Gio.Cancellable();
        this._deadline = 0;
        this._child = this._spawn([
            '/usr/bin/ffprobe', ...INPUT, '-select_streams', 'v:0',
            '-show_entries', 'stream=codec_name,width,height,duration:format=duration,nb_streams',
            '-of', 'json', path,
        ]);
        this._arm(STARTUP_MS);
        this._child.communicate_utf8_async(null, this._cancel, (child, result) => {
            try {
                const [, output] = child.communicate_utf8_finish(result);
                if (this._cancel.is_cancelled())
                    return;
                if (!child.get_successful())
                    throw new Error('Cannot probe login video');
                this._decode(path, JSON.parse(output));
            } catch (error) {
                this._fail(error);
            }
        });
    }

    _spawn(argv) {
        const launcher = new Gio.SubprocessLauncher({
            flags: Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE,
        });
        launcher.set_environ(['LC_ALL=C']);
        return launcher.spawnv(argv);
    }

    _decode(path, {streams, format}) {
        // Check even existing selections published by older helpers.
        const {codec_name: codec, width, height, duration} = streams[0];
        const durations = [format.duration, duration]
            .filter(value => value != null && value !== 'N/A').map(Number);
        if (format.nb_streams !== 1 || codec !== 'vp8' ||
            !Number.isInteger(width) || width < 1 || width > 1280 ||
            !Number.isInteger(height) || height < 1 || height > 720 ||
            !durations.length || durations.some(s => !Number.isFinite(s) || s <= 0 || s > 20))
            throw new Error('Invalid login video');

        this._child = this._spawn([
            '/usr/bin/ffmpeg', '-nostdin', '-xerror', '-filter_threads', '1', ...INPUT,
            '-stream_loop', '-1', '-re', '-threads', '2', '-c:v', 'vp8', '-i', path,
            '-map', '0:v:0', '-an', '-sn', '-dn', '-vf', `fps=24,scale=${width}:${height}`,
            '-threads:v', '1', '-pix_fmt', 'rgba', '-c:v', 'rawvideo', '-f', 'rawvideo', 'pipe:1',
        ]);

        // One bounded frame, one outstanding read. The pipe supplies backpressure.
        // A partial read must never reset the watchdog or reach the compositor.
        const frame = new Uint8Array(width * height * 4);
        let offset = 0;
        const pipe = this._child.get_stdout_pipe();
        const read = () => pipe.read_bytes_async(Math.min(frame.length - offset, 65536),
            GLib.PRIORITY_DEFAULT_IDLE, this._cancel, receive);
        const receive = (stream, result) => {
            try {
                const bytes = stream.read_bytes_finish(result);
                if (this._cancel.is_cancelled())
                    return;
                if (!bytes.get_size())
                    throw new Error('Login video decoder stopped');
                frame.set(bytes.get_data(), offset);
                offset += bytes.get_size();
                if (offset === frame.length) {
                    this._onFrame(frame, width, height);
                    if (this._cancel.is_cancelled())
                        return;
                    offset = 0;
                    this._arm(FRAME_MS);
                }
                read();
            } catch (error) {
                this._fail(error);
            }
        };
        read();
    }

    _arm(ms) {
        if (this._deadline)
            GLib.source_remove(this._deadline);
        this._deadline = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
            this._deadline = 0;
            this._fail(new Error('Login video timed out'));
            return GLib.SOURCE_REMOVE;
        });
    }

    _fail(error) {
        if (this._cancel.is_cancelled())
            return;
        const onFailure = this._onFailure;
        this.stop();
        onFailure(error);
    }

    stop() {
        // A cancelled read can finish later. Drop references to the dialog and
        // its Clutter context immediately, including on Shell shutdown.
        this._onFrame = null;
        this._onFailure = null;
        this._cancel.cancel();
        if (this._deadline)
            GLib.source_remove(this._deadline);
        this._deadline = 0;
        // GSubprocess reaps asynchronously, even when the decoder is stuck.
        this._child?.force_exit();
        this._child = null;
    }
}
