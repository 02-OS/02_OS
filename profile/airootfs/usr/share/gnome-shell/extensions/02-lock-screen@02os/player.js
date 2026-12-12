// Loaded only for a chosen clip. Decode one private, normalized WebM for all
// monitors. Never invoke GJS from a GStreamer streaming thread.
import GLib from 'gi://GLib';
import Gst from 'gi://Gst?version=1.0';
import GstApp from 'gi://GstApp?version=1.0';

export class LockVideo {
    constructor(path, onFrame, onFailure) {
        Gst.init(null);
        this._pipeline = Gst.parse_launch(
            'filesrc name=file ! matroskademux ! vp8dec threads=2 ! ' +
            'videoconvert ! video/x-raw,format=RGBA ! ' +
            'appsink name=frames max-buffers=1 drop=true sync=true');
        this._pipeline.get_by_name('file').location = path;
        this._sink = this._pipeline.get_by_name('frames');
        if (!(this._sink instanceof GstApp.AppSink))
            throw new Error('GStreamer video sink unavailable');

        this._onFrame = onFrame;
        this._onFailure = onFailure;
        this._bus = this._pipeline.get_bus();
        this._timer = 0;
        this._validated = false;
        this._deadline = GLib.get_monotonic_time() + 5 * GLib.USEC_PER_SEC;
        if (this._pipeline.set_state(Gst.State.PLAYING) === Gst.StateChangeReturn.FAILURE) {
            this.stop();
            throw new Error('Unable to start lock screen playback');
        }

        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 40, () => {
            try {
                this._tick();
                return GLib.SOURCE_CONTINUE;
            } catch (error) {
                this._timer = 0;
                this.stop();
                this._onFailure(error);
                return GLib.SOURCE_REMOVE;
            }
        });
    }

    _tick() {
        const message = this._bus.pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS);
        if (message?.type === Gst.MessageType.ERROR)
            throw new Error('Cannot decode lock screen clip');

        const sample = this._sink.try_pull_sample(0);
        if (sample) {
            if (!this._validated) {
                const [ok, duration] = this._pipeline.query_duration(Gst.Format.TIME);
                if (!ok || duration <= 0 || duration > 20 * Gst.SECOND)
                    throw new Error('Invalid clip duration');
                this._validated = true;
            }
            const caps = sample.get_caps().get_structure(0);
            const [, width] = caps.get_int('width');
            const [, height] = caps.get_int('height');
            const buffer = sample.get_buffer();
            const size = width * height * 4;
            if (width < 1 || height < 1 || width > 1280 || height > 720 ||
                size !== buffer.get_size())
                throw new Error('Unexpected lock screen frame dimensions');

            this._onFrame(buffer.extract_dup(0, size), width, height);
            this._deadline = GLib.get_monotonic_time() + 5 * GLib.USEC_PER_SEC;
        } else if (GLib.get_monotonic_time() > this._deadline) {
            throw new Error('Lock screen video stalled');
        }

        if (message?.type === Gst.MessageType.EOS &&
            !this._pipeline.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT, 0))
            throw new Error('Cannot restart lock screen clip');
    }

    stop() {
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
        this._pipeline?.set_state(Gst.State.NULL);
        this._pipeline = null;
        this._bus = null;
        this._sink = null;
    }
}
