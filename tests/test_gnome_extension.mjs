// Run the actual extension with isolated Shell/Gio substitutes. These checks
// exercise asynchronous draft behavior, not native compositor rendering.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';

const source = await readFile(new URL('../extensions/cornernote@checksmc.github.io/extension.js', import.meta.url), 'utf8');

class Actor {
    constructor(properties = {}) {
        Object.assign(this, properties);
        this.children = [];
        this.signals = new Map();
        this.styles = new Set();
        this.text ??= '';
    }
    connect(signal, callback) {
        if (!this.signals.has(signal))
            this.signals.set(signal, []);
        this.signals.get(signal).push(callback);
    }
    emit(signal, ...args) {
        return (this.signals.get(signal) ?? []).map(callback => callback(this, ...args));
    }
    add_child(child) { this.children.push(child); }
    add_actor(child) { this.add_child(child); }
    set_child(child) { this.add_child(child); }
    get_text() { return this.text; }
    set_text(value) { this.text = value; this.emit('text-changed'); }
    set_single_line_mode(value) { this.singleLine = value; }
    set_activatable(value) { this.activatable = value; }
    set_line_wrap() {}
    set_max_length() {}
    set_editable(value) { this.editable = value; }
    grab_key_focus() { this.focused = true; }
    add_style_class_name(name) { this.styles.add(name); }
    remove_style_class_name(name) { this.styles.delete(name); }
    destroy() {
        this.destroyed = true;
        for (const child of this.children)
            child.destroy();
        this.signals.clear();
    }
}

class Entry extends Actor {
    constructor(properties) {
        super(properties);
        this.clutter_text = new Actor();
        this.clutter_text.editable = true;
        this.children.push(this.clutter_text);
    }
    set_text(value) { this.text = value; this.clutter_text.emit('text-changed'); }
}

class Label extends Actor {
    constructor(properties) { super(properties); this.clutter_text = new Actor(); }
}

class Menu extends Actor {
    constructor() { super(); this.actions = []; }
    addMenuItem(child) { this.add_child(child); }
    addAction(label, action) { this.actions.push({label, action}); }
    open() { this.isOpen = true; this.emit('open-state-changed', true); }
    close() { this.isOpen = false; this.emit('open-state-changed', false); }
}

async function harness(version = '51') {
    const calls = [];
    const panel = [];
    const bridge = {command: ['/python with spaces/python3', '/checkout $(literal)/corner-note'],
        config_path: '/config with spaces/settings.json'};
    class Extension {
        constructor() {
            this.uuid = 'cornernote@checksmc.github.io';
            this.dir = {get_child: () => ({load_contents: () =>
                [true, new TextEncoder().encode(JSON.stringify(bridge))]})};
        }
    }
    class Button extends Actor {
        constructor() { super(); this.menu = new Menu(); }
        destroy() { this.menu.destroy(); super.destroy(); }
    }
    class Section {
        constructor() { this.box = new Actor(); }
        destroy() { this.box.destroy(); }
    }
    class Cancellable {
        cancel() {
            this.cancelled = true;
            this.onCancel?.();
        }
    }
    class Launcher {
        setenv(name, value) { this.environment = {[name]: value}; }
        spawnv(argv) {
            const call = {argv, env: this.environment};
            calls.push(call);
            return {
                communicate_utf8_async(input, cancellable, callback) {
                    call.input = input;
                    call.cancellable = cancellable;
                    call.reply = (response, success = true, stderr = '') => {
                        call.success = success;
                        const stdout = typeof response === 'string' ? response : JSON.stringify(response);
                        callback(this, {stdout, stderr});
                    };
                    cancellable.onCancel = () => callback(this, {cancelled: true});
                },
                communicate_utf8_finish(result) {
                    if (result.cancelled)
                        throw new Error('Cancelled');
                    return [true, result.stdout, result.stderr];
                },
                get_successful() { return call.success; },
            };
        }
    }
    const Clutter = {Orientation: {VERTICAL: 1}, ModifierType: {CONTROL_MASK: 4},
        KEY_Return: 13, KEY_KP_Enter: 14, KEY_Escape: 27, EVENT_STOP: true, EVENT_PROPAGATE: false};
    const modules = {
        'gi://Clutter': {default: Clutter},
        'gi://Gio': {default: {SubprocessLauncher: Launcher, Cancellable,
            SubprocessFlags: {STDIN_PIPE: 1, STDOUT_PIPE: 2, STDERR_PIPE: 4}}},
        'gi://St': {default: {Entry, Label, Button: Actor, BoxLayout: Actor, ScrollView: Actor, Icon: Actor,
            PolicyType: {NEVER: 0, AUTOMATIC: 1}}},
        'resource:///org/gnome/shell/extensions/extension.js': {Extension},
        'resource:///org/gnome/shell/misc/config.js': {PACKAGE_VERSION: version},
        'resource:///org/gnome/shell/ui/main.js': {panel: {addToStatusArea: (...args) => panel.push(args)}},
        'resource:///org/gnome/shell/ui/panelMenu.js': {Button},
        'resource:///org/gnome/shell/ui/popupMenu.js': {
            PopupMenuSection: Section, PopupSeparatorMenuItem: Actor},
    };
    const context = vm.createContext({TextDecoder});
    const extension = new vm.SourceTextModule(source, {context});
    await extension.link(specifier => {
        const exports = modules[specifier];
        assert.ok(exports, `Unexpected host dependency: ${specifier}`);
        return new vm.SyntheticModule(Object.keys(exports), function () {
            for (const [key, value] of Object.entries(exports))
                this.setExport(key, value);
        }, {context});
    });
    await extension.evaluate();
    const instance = new extension.namespace.default();
    instance.enable();
    return {instance, calls, panel, Clutter};
}

const settle = () => new Promise(resolve => setImmediate(resolve));

for (const version of ['45', '48', '51']) {
    test(`registers a top-bar popup on Shell ${version}; hiding preserves text`, async () => {
        const {instance, panel} = await harness(version);
        assert.equal(panel.length, 1);
        instance._title.set_text('My note');
        instance._body.set_text('First line\nSecond line');
        instance._indicator.menu.close();
        assert.equal(instance._body.get_text(), 'First line\nSecond line');
        instance.disable();
        instance.enable();
        assert.equal(instance._title.get_text(), 'My note');
        assert.equal(instance._body.get_text(), 'First line\nSecond line');
        assert.equal(instance._body.clutter_text.singleLine, false);
        assert.equal(instance._body.clutter_text.activatable, false);
        instance.disable();
    });
}

test('saves asynchronously over stdin, prevents duplicate saves, and clears only after success', async () => {
    const {instance, calls} = await harness();
    instance._title.set_text('Literal $(text).md');
    instance._body.set_text('# Grüße\n**Markdown**');
    const saving = instance._submit();
    await instance._submit();
    assert.equal(calls.length, 1);
    assert.deepEqual(Array.from(calls[0].argv), ['/python with spaces/python3', '/checkout $(literal)/corner-note', 'shell', 'submit']);
    assert.deepEqual(JSON.parse(calls[0].input), {title: 'Literal $(text).md', content: '# Grüße\n**Markdown**', date_tag: ''});
    assert.equal(calls[0].env.CORNERNOTE_CONFIG, '/config with spaces/settings.json');
    assert.equal(instance._body.get_text(), '# Grüße\n**Markdown**');
    assert.equal(instance._body.clutter_text.editable, false);
    calls[0].reply({ok: true, path: '/vault/saved.md'});
    await saving;
    assert.equal(instance._body.get_text(), '');
    assert.equal(instance._body.clutter_text.editable, true);
    assert.match(instance._status.text, /Saved to/);
    instance.disable();
});

test('save errors preserve the draft and cannot be replaced by an older status reply', async () => {
    const {instance, calls} = await harness();
    instance._indicator.menu.open();
    instance._body.set_text('Keep me');
    const saving = instance._submit();
    calls[1].reply({ok: false, error: 'Vault unavailable'}, false);
    await saving;
    calls[0].reply({ok: true, note_filename: 'QuickNotes.md', vault: '/vault'});
    await settle();
    assert.equal(instance._body.get_text(), 'Keep me');
    assert.equal(instance._status.text, 'Vault unavailable');
    assert.equal(instance._body.clutter_text.editable, true);
    instance.disable();
});

test('pending save completes across disable/enable without retaining destroyed actors', async () => {
    const {instance, calls} = await harness();
    instance._body.set_text('Save across lock');
    const saving = instance._submit();
    const oldIndicator = instance._indicator;
    instance.disable();
    assert.equal(oldIndicator.destroyed, true);
    assert.equal(instance._body, null);
    assert.equal(calls[0].cancellable.cancelled, undefined);
    instance.enable();
    assert.equal(instance._body.get_text(), 'Save across lock');
    assert.equal(instance._body.clutter_text.editable, false);
    calls[0].reply({ok: true, path: '/vault/lock.md'});
    await saving;
    assert.equal(instance._body.get_text(), '');
    assert.equal(instance._body.clutter_text.editable, true);
    instance.disable();
});

test('failed save while disabled retains draft for the next enable', async () => {
    const {instance, calls} = await harness();
    instance._body.set_text('Retry later');
    const saving = instance._submit();
    instance.disable();
    calls[0].reply({ok: false, error: 'Read only'}, false);
    await saving;
    instance.enable();
    assert.equal(instance._body.get_text(), 'Retry later');
    assert.equal(instance._body.clutter_text.editable, true);
    instance.disable();
});

test('disable cancels status; keyboard commands save and hide without clearing a draft', async () => {
    const {instance, calls, Clutter} = await harness();
    instance._indicator.menu.open();
    instance._body.set_text('Keyboard note');
    instance._body.clutter_text.emit('key-press-event', {
        get_key_symbol: () => Clutter.KEY_Escape, get_state: () => 0});
    assert.equal(instance._indicator.menu.isOpen, false);
    assert.equal(instance._body.get_text(), 'Keyboard note');
    instance._body.clutter_text.emit('key-press-event', {
        get_key_symbol: () => Clutter.KEY_Return, get_state: () => Clutter.ModifierType.CONTROL_MASK});
    assert.equal(calls[1].argv.at(-1), 'submit');
    calls[1].reply({ok: true, path: '/vault/keyboard.md'});
    await settle();
    instance.disable();
    await settle();
    assert.equal(calls[0].cancellable.cancelled, true);
});

test('malformed save replies keep text; full editor errors keep the draft accessible', async () => {
    const {instance, calls} = await harness();
    instance._body.set_text('Still here');
    const saving = instance._submit();
    calls[0].reply('not JSON', false, 'Python failed');
    await saving;
    assert.equal(instance._body.get_text(), 'Still here');
    const launch = instance._openEditor();
    calls[1].reply('', false, 'GTK unavailable');
    await launch;
    assert.equal(instance._indicator.menu.isOpen, true);
    assert.equal(instance._body.get_text(), 'Still here');
    assert.match(instance._status.text, /GTK unavailable/);
    instance.disable();
    await settle();
});
