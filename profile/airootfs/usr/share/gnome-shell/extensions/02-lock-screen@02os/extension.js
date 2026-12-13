import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {LockBackground} from './background.js';

export default class LockScreen extends Extension {
    enable() {
        let settings = null;
        try {
            if (!Main.sessionMode.isGreeter)
                settings = this.getSettings();
        } catch (error) {
            console.warn(`02 Lock Screen: ${error.message}`);
        }
        this._background = new LockBackground(Main, global.stage, settings);
    }

    disable() {
        this._background?.destroy();
        this._background = null;
    }
}
