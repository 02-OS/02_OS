import { createContext, runInContext } from 'node:vm';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import * as Ecs from '../../profile/airootfs/usr/share/gnome-shell/extensions/pop-shell@system76.com/ecs.js';
import * as NodeMod from '../../profile/airootfs/usr/share/gnome-shell/extensions/pop-shell@system76.com/node.js';
import {
    exception_applies,
    literal_rule_field,
} from '../../profile/airootfs/usr/share/gnome-shell/extensions/pop-shell@system76.com/float_pattern.js';
import { WobblyModel } from '../../profile/airootfs/usr/share/gnome-shell/extensions/compiz-windows-effect@hermes83.github.com/src/effects/wobbly_model.js';
import {
    safe_speedup_divider,
    settings_for_effect,
    DEFAULT_SPEEDUP_FACTOR,
} from '../../profile/airootfs/usr/share/gnome-shell/extensions/compiz-windows-effect@hermes83.github.com/settings_data.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const pop = join(root, 'profile/airootfs/usr/share/gnome-shell/extensions/pop-shell@system76.com');

function assertTilingControls() {
    // Evaluate the shipped classes without starting a Shell session. Share
    // the Pop Shell wrapper, but keep its private Ext instance module-local.
    const popSource = readFileSync(join(pop, 'extension.js'), 'utf8');
    const popClasses = popSource.slice(popSource.indexOf('export class Ext '),
        popSource.indexOf('const handler = windowAttentionHandler'))
        .replace('export class Ext', 'class Ext')
        .replace('export default class PopShellExtension', 'class PopShellExtension');
    const snapSource = readFileSync(join(dirname(pop), '02-snap-layout@02os/extension.js'), 'utf8')
        .replace(/^import .*;$/gm, '')
        .replace('export default class SnapLayoutExtension', 'class SnapLayoutExtension');
    const switchItem = {state: true, toggle() { this.state = !this.state; }};
    const Main = {
        panel: {statusArea: {'pop-shell': {menu: {_getMenuItems: () => [switchItem]}}}},
        notify() {},
    };
    const context = createContext({
        Ecs, Main, Tags: {Floating: 1, ForceTile: 3}, Extension: class {},
        Gio: {Settings: {sync() {}}},
    });
    const runtime = runInContext(popClasses + `
        ext = Object.create(Ext.prototype);
        globalThis.popShellExtension = new PopShellExtension();
        ext;`, context);
    const snap = runInContext(snapSource + '\nnew SnapLayoutExtension()', context);
    let mode = 'float-window';
    let enabled = true;
    snap._settings = {
        get_boolean: key => key === 'enabled' ? enabled : true,
        get_string: () => mode,
    };
    let floating = false;
    const target = {};
    const win = {entity: [1, 0], prev_rect: {}};
    runtime.get_window = meta => meta === target ? win : null;
    runtime.is_floating = () => floating;
    runtime.delete_tag = () => {};
    runtime.add_tag = (_entity, tag) => { floating = tag === 1; };
    let detaches = 0;
    runtime.auto_tiler = {
        detach_window(ext, entity) {
            assert.equal(ext, runtime);
            assert.equal(entity, win.entity);
            assert.equal(win.ignore_detach, true);
            detaches++;
        },
    };
    assert.equal(snap._applyTilingHandoff(target), true);
    assert.equal(snap._applyTilingHandoff(target), true);
    assert.equal(detaches, 1);
    assert.equal(win.prev_rect, null);
    assert.equal(win.ignore_detach, false);
    assert.equal(snap._applyTilingHandoff({}), false);
    assert.equal(switchItem.state, true, 'floating must preserve global tiling');
    mode = 'hide-while-tiling';
    assert.equal(snap._canSnap(), false);
    snap._togglePicker(); // Hidden pickers must not even query a focused window.
    mode = 'disable-tiling';
    assert.equal(snap._applyTilingHandoff(target), true);
    assert.equal(switchItem.state, false);
    enabled = false;
    snap._syncPanelButton();
    assert.ok(!snap._panelButton);

    const fork = {monitor: 0};
    runtime.settings = {gap_inner: () => 4, gap_outer: () => 4, smart_gaps: () => false};
    runtime.auto_tiler.forest = {toplevel: new Map([[0, [1]]]), forks: new Map([[1, fork]])};
    runtime.auto_tiler.tile = () => {};
    let updates = 0;
    runtime.auto_tiler.update_toplevel = (ext, node) => {
        assert.equal(node, fork);
        updates++;
    };
    for (const scale of [1, 2]) {
        runtime.dpi = scale;
        runtime.on_gap_inner();
        runtime.on_gap_outer();
        assert.equal(runtime.gap_inner, 4 * scale);
        assert.equal(runtime.gap_inner_half, 2 * scale);
        assert.equal(runtime.gap_outer, 4 * scale);
    }
    assert.equal(updates, 2);
}

function assertFloatLiterals() {
    const titles = ['Compile (', 'Compile [draft]', 'file.txt', 'a+b', 'C:\\Program Files\\App'];
    const impostors = {
        'Compile (': 'Compile X',
        'Compile [draft]': 'Compile d',
        'file.txt': 'fileXtxt',
        'a+b': 'aaab',
        'C:\\Program Files\\App': 'C:Program FilesApp',
    };
    for (const title of titles) {
        const stored = {
            class: literal_rule_field('org.gnome.Console'),
            title: literal_rule_field(title),
        };
        assert.equal(exception_applies([stored], 'org.gnome.Console', title), true, title);
        assert.equal(exception_applies([stored], 'org.gnome.Console', impostors[title]), false, title);
        assert.equal(exception_applies([stored], 'orgXgnomeXConsole', title), false, title);
    }

    assert.equal(
        exception_applies([{ class: 'org.gnome.Console', title: 'Compile (' }], 'org.gnome.Console', 'Compile ('),
        true,
    );
    assert.equal(
        exception_applies(
            [{ class: 'org.gnome.Console', title: 'Compile (' }, { class: 'OtherApp' }],
            'OtherApp',
            'untouched',
        ),
        true,
    );
    assert.equal(exception_applies([{ class: 'ibus-.*' }], 'ibus-daemon', 'x'), true);
    assert.equal(exception_applies([{ class: 'ibus-.*' }], 'firefox', 'x'), false);
    assert.equal(
        exception_applies([{ class: 'Steam', title: '^.*(Guard|Login).*' }], 'Steam', 'Steam Guard'),
        true,
    );

    for (const name of ['config.js', 'floating_exceptions/config.js']) {
        const source = readFileSync(join(pop, name), 'utf8');
        assert.match(source, /literal_rule_field\(wmclass/);
        assert.match(source, /literal_rule_field\(title\)/);
        assert.match(source, /exception_applies\(/);
        assert.doesNotMatch(source, /new RegExp\(rule\./);
    }
}

function assertEntities() {
    assert.equal(Ecs.entity_eq([1, 0], [1, 99]), false);
    assert.equal(Ecs.entity_eq([1, 99], [1, 99]), true);
    assert.equal(NodeMod.Node.window([1, 99]).is_window([1, 0]), false);
    assert.equal(NodeMod.stack_find({ entities: [[1, 99]] }, [1, 0]), null);
    assert.equal(NodeMod.stack_find({ entities: [[1, 99], [2, 0]] }, [2, 0]), 1);

    const world = new Ecs.World();
    const windows = world.register_storage();
    world.create_entity();
    const old = world.create_entity();
    windows.insert(old, 'old window');
    const pendingFocus = () => windows.get(old);
    world.delete_entity(old);
    const replacement = world.create_entity();
    windows.insert(replacement, 'replacement window');
    assert.deepEqual(old, [1, 0]);
    assert.equal(pendingFocus(), null);
    assert.notEqual(replacement, old);
    assert.deepEqual(replacement, [1, 1]);
    assert.equal(windows.get(replacement), 'replacement window');

    const slotWorld = new Ecs.World();
    const slotWindows = slotWorld.register_storage();
    const slotOld = slotWorld.create_entity();
    slotWindows.insert(slotOld, 'zero');
    slotWorld.delete_entity(slotOld);
    const slotNext = slotWorld.create_entity();
    slotWindows.insert(slotNext, 'next');
    assert.deepEqual(slotOld, [0, 0]);
    assert.deepEqual(slotNext, [0, 1]);
    assert.notEqual(slotOld, slotNext);
    assert.equal(slotWindows.get(slotOld), null);
    assert.equal(slotWindows.get(slotNext), 'next');
    slotWorld.delete_entity(slotOld);
    const third = slotWorld.create_entity();
    assert.deepEqual(third, [1, 0]);
    assert.equal(slotWindows.get(slotNext), 'next');
}

function assertWobblySteps() {
    assert.equal(safe_speedup_divider(0), DEFAULT_SPEEDUP_FACTOR);
    assert.equal(safe_speedup_divider(-4), DEFAULT_SPEEDUP_FACTOR);
    assert.equal(safe_speedup_divider(Number.POSITIVE_INFINITY), DEFAULT_SPEEDUP_FACTOR);
    assert.equal(safe_speedup_divider(Number.NaN), DEFAULT_SPEEDUP_FACTOR);
    assert.equal(safe_speedup_divider(8), 8);

    const raw = {
        SPEEDUP_FACTOR: {
            key: 'speedup-factor-divider',
            get() { return 0; },
            set() {},
        },
    };
    const prepared = settings_for_effect(raw);
    assert.equal(prepared.SPEEDUP_FACTOR.get(), DEFAULT_SPEEDUP_FACTOR);
    assert.equal(settings_for_effect({
        SPEEDUP_FACTOR: { key: 'speedup-factor-divider', get() { return 12; }, set() {} },
    }).SPEEDUP_FACTOR.get(), 12);

    const model = new WobblyModel({ sizeX: 200, sizeY: 120, friction: 3.5, springK: 3.8, mass: 70 });
    const started = Date.now();
    model.step(16 / 0);
    model.step(Number.POSITIVE_INFINITY);
    model.step(Number.NaN);
    const elapsed = Date.now() - started;
    assert.ok(elapsed < 2000, `step did not return promptly (${elapsed}ms)`);
}

assertTilingControls();
assertFloatLiterals();
assertEntities();
assertWobblySteps();
console.log('desktop js regressions ok');
