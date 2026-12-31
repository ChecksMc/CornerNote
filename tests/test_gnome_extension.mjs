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
    disconnect() { this.signals.clear(); }
    set_style(style) { this.style = style; }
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
    set_line_wrap_mode(value) { this.wrapMode = value; }
    set_max_length() {}
    get_cursor_position() { return this.cursor ?? -1; }
    position_to_coords() { return this.cursorCoords ?? [true, 0, 0, 18]; }
    get_allocation_box() { return {...(this.allocation ?? {x1: 0, y1: 0, x2: 340, y2: 20})}; }
    allocate(box) { this.allocation = {...box}; }
    grab_key_focus() { this.focused = true; }
    add_style_class_name(name) { this.styles.add(name); }
    remove_style_class_name(name) { this.styles.delete(name); }
    destroy() {
        this.destroyed = true;
        this.emit('destroy');
        for (const child of this.children)
            child.destroy();
        this.signals.clear();
    }
}

class Entry extends Actor {
    constructor(properties) {
        super(properties);
        this.clutter_text = new Actor();
        this.hint = new Actor({visible: true});
        this.children.push(this.clutter_text, this.hint);
    }
    set_text(value) { this.text = value; this.clutter_text.emit('text-changed'); }
    grab_key_focus() { this.focused = true; this.clutter_text.emit('key-focus-in'); }
    get_hint_actor() { return this.hint; }
    get_theme_node() {
        return {get_content_box: box => ({x1: 12, y1: 12, x2: box.x2 - box.x1 - 12,
            y2: box.y2 - box.y1 - 12})};
    }
    vfunc_allocate(box) {
        this.allocate(box);
        const middle = (box.y2 - box.y1 - 20) / 2;
        for (const actor of [this.clutter_text, this.hint])
            actor.allocate({x1: 12, y1: middle, x2: box.x2 - box.x1 - 12, y2: middle + 20});
    }
}

class Label extends Actor {
    constructor(properties) { super(properties); this.clutter_text = new Actor(); }
}

class Menu extends Actor {
    constructor() { super(); this.actor = new Actor(); this.actions = []; }
    addMenuItem(child) { this.add_child(child); }
    addAction(label, action) { this.actions.push({label, action}); }
    open() { this.isOpen = true; this.emit('open-state-changed', true); }
    close() { this.isOpen = false; this.emit('open-state-changed', false); }
}

async function harness(version = '51') {
    const calls = [];
    const panel = [];
    let nextLater = 0;
    const pendingLaters = new Map();
    const laters = {
        add(_type, callback) { pendingLaters.set(++nextLater, callback); return nextLater; },
        remove(id) { pendingLaters.delete(id); },
    };
    const flushLaters = () => {
        const callbacks = [...pendingLaters.values()];
        pendingLaters.clear();
        for (const callback of callbacks)
            callback();
    };
    const bridge = {command: ['/python with spaces/python3', '/checkout $(literal)/corner-note'],
        config_path: '/config with spaces/settings.json'};
    const settings = new Actor();
    const values = {'popup-width': 360, 'editor-height': 210, 'monospace': false, 'focus-editor': true};
    settings.get_int = key => values[key];
    settings.get_boolean = key => values[key];
    settings.set = (key, value) => {
        values[key] = value;
        settings.emit('changed', key);
    };
    class Extension {
        getSettings() { return settings; }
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
    class ScrollView extends Actor {
        constructor(properties) {
            super(properties);
            const adjustment = {
                value: 0, lower: 0, upper: 800, page_size: 180,
                clamp_page(lower, upper) {
                    if (this.value + this.page_size < upper)
                        this.value = upper - this.page_size;
                    if (this.value > lower)
                        this.value = lower;
                    this.value = Math.max(this.lower, Math.min(this.value, this.upper - this.page_size));
                },
            };
            if (Number.parseInt(version) === 45) {
                this.vscroll = {adjustment};
                this.set_child = undefined;
            } else {
                this.vadjustment = adjustment;
            }
        }
    }
    const Clutter = {Orientation: {VERTICAL: 1}, ModifierType: {CONTROL_MASK: 4},
        KEY_Return: 13, KEY_KP_Enter: 14, KEY_Escape: 27, EVENT_STOP: true, EVENT_PROPAGATE: false};
    const modules = {
        'gi://Clutter': {default: Clutter},
        'gi://Gio': {default: {SubprocessLauncher: Launcher, Cancellable,
            SubprocessFlags: {STDIN_PIPE: 1, STDOUT_PIPE: 2, STDERR_PIPE: 4}}},
        'gi://GObject': {default: {registerClass: cls => cls}},
        'gi://Meta': {default: {LaterType: {BEFORE_REDRAW: 1}}},
        'gi://Pango': {default: {WrapMode: {WORD_CHAR: 2}}},
        'gi://St': {default: {Entry, Label, Button: Actor, BoxLayout: Actor, ScrollView, Icon: Actor,
            PolicyType: {NEVER: 0, AUTOMATIC: 1}}},
        'resource:///org/gnome/shell/extensions/extension.js': {Extension},
        'resource:///org/gnome/shell/misc/config.js': {PACKAGE_VERSION: version},
        'resource:///org/gnome/shell/ui/main.js': {panel: {addToStatusArea: (...args) => panel.push(args)}},
        'resource:///org/gnome/shell/ui/panelMenu.js': {Button},
        'resource:///org/gnome/shell/ui/popupMenu.js': {
            PopupMenuSection: Section, PopupSeparatorMenuItem: Actor},
        'resource:///org/gnome/shell/ui/shellEntry.js': {addContextMenu: entry => {
            entry.menu = new Menu();
            entry.connect('destroy', () => entry.menu.destroy());
        }},
    };
    const context = vm.createContext({TextDecoder, global: {compositor: {get_laters: () => laters}}});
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
    return {instance, calls, panel, Clutter, pendingLaters, flushLaters, settings};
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
    assert.equal(instance._body.can_focus, false);
    calls[0].reply({ok: true, path: '/vault/saved.md'});
    await saving;
    assert.equal(instance._body.get_text(), '');
    assert.equal(instance._body.can_focus, true);
    assert.match(instance._status.text, /Saved to/);
    instance.disable();
});

test('save errors preserve the draft and cannot be replaced by an older status reply', async () => {
    const {instance, calls, flushLaters} = await harness();
    instance._indicator.menu.open();
    flushLaters();
    instance._date.grab_key_focus();
    instance._body.set_text('Keep me');
    const saving = instance._submit();
    instance._date.focused = false;
    calls[1].reply({ok: false, error: 'Vault unavailable'}, false);
    await saving;
    flushLaters();
    assert.equal(instance._date.focused, true);
    calls[0].reply({ok: true, note_filename: 'QuickNotes.md', vault: '/vault'});
    await settle();
    assert.equal(instance._body.get_text(), 'Keep me');
    assert.equal(instance._status.text, 'Vault unavailable');
    assert.equal(instance._body.can_focus, true);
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
    assert.equal(instance._body.can_focus, false);
    calls[0].reply({ok: true, path: '/vault/lock.md'});
    await saving;
    assert.equal(instance._body.get_text(), '');
    assert.equal(instance._body.can_focus, true);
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
    assert.equal(instance._body.can_focus, true);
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

test('multiline text and placeholder start at the top and long words can wrap', async () => {
    const {instance} = await harness();
    instance._body.vfunc_allocate({x1: 0, y1: 0, x2: 340, y2: 204});
    const text = instance._body.clutter_text.get_allocation_box();
    const hint = instance._body.get_hint_actor().get_allocation_box();
    assert.equal(text.y1, 12);
    assert.equal(text.y2, 192);
    assert.equal(hint.y1, 12);
    assert.equal(hint.y2 - hint.y1, 20);
    assert.equal(instance._body.clutter_text.wrapMode, 2);
    instance.disable();
});

test('clicking below the last Markdown line focuses the editor and propagates the click', async () => {
    const {instance, Clutter} = await harness();
    instance._title.grab_key_focus();
    instance._body.emit('button-press-event', {get_button: () => 3});
    assert.equal(instance._body.focused, undefined);
    const result = instance._body.emit('button-press-event', {get_button: () => 1});
    assert.deepEqual(result, [Clutter.EVENT_PROPAGATE]);
    assert.equal(instance._body.focused, true);
    instance.disable();
});

test('reopening returns to the last input field and closes its clipboard menu on hide', async () => {
    const {instance, flushLaters} = await harness();
    instance._body.grab_key_focus();
    instance._body.menu.open();
    instance._indicator.menu.close();
    assert.equal(instance._body.menu.isOpen, false);
    instance._body.focused = false;
    instance._indicator.menu.open();
    flushLaters();
    assert.equal(instance._body.focused, true);
    instance._date.grab_key_focus();
    instance._indicator.menu.close();
    instance._date.focused = false;
    instance._indicator.menu.open();
    flushLaters();
    assert.equal(instance._date.focused, true);
    instance.disable();
    await settle();
});

for (const version of ['45', '51']) {
    test(`follows the caret in long notes and cancels pending layout work on Shell ${version}`, async () => {
        const {instance, flushLaters, pendingLaters} = await harness(version);
        instance._body.vfunc_allocate({x1: 0, y1: 0, x2: 340, y2: 204});
        instance._body.allocate({x1: 0, y1: 0, x2: 340, y2: 600});
        const text = instance._body.clutter_text;
        const adjustment = instance._bodyScroll.vadjustment ?? instance._bodyScroll.vscroll.adjustment;
        text.cursorCoords = [true, 0, 500, 18];
        text.emit('cursor-changed');
        text.emit('notify::allocation');
        assert.equal(pendingLaters.size, 1);
        flushLaters();
        assert.ok(adjustment.value <= 512);
        assert.ok(adjustment.value + adjustment.page_size >= 530);
        text.cursorCoords = [true, 0, 0, 18];
        text.emit('cursor-changed');
        flushLaters();
        assert.ok(adjustment.value <= 12);
        text.emit('cursor-changed');
        text.connect('destroy', () => text.emit('notify::allocation'));
        instance.disable();
        assert.equal(pendingLaters.size, 0);
        flushLaters();
    });
}

test('a clipboard reply arriving during save keeps the newer draft', async () => {
    const {instance, calls} = await harness();
    instance._body.set_text('Submitted snapshot');
    instance._body.menu.open();
    const saving = instance._submit();
    assert.equal(instance._body.menu.isOpen, false);
    assert.equal(instance._body.reactive, false);
    // Shell clipboard replies are asynchronous and insert text programmatically.
    instance._body.set_text('Submitted snapshot\nLate clipboard text');
    calls[0].reply({ok: true, path: '/vault/snapshot.md'});
    await saving;
    assert.equal(JSON.parse(calls[0].input).content, 'Submitted snapshot');
    assert.equal(instance._body.get_text(), 'Submitted snapshot\nLate clipboard text');
    assert.equal(instance._body.reactive, true);
    assert.match(instance._status.text, /New edits kept/);
    instance.disable();
    instance.enable();
    assert.equal(instance._body.get_text(), 'Submitted snapshot\nLate clipboard text');
    instance.disable();
});

test('popup preferences apply live and new notes focus the configured field', async () => {
    const {instance, calls, settings, flushLaters} = await harness();
    assert.equal(instance._form.style, 'width: 360px;');
    settings.set('popup-width', 480);
    settings.set('editor-height', 300);
    settings.set('monospace', true);
    assert.equal(instance._form.style, 'width: 480px;');
    assert.equal(instance._bodyScroll.style, 'height: 300px;');
    assert.equal(instance._body.style, 'font-family: monospace;');

    instance._indicator.menu.open();
    // Shell can give the title temporary focus before the menu finishes opening.
    instance._title.grab_key_focus();
    flushLaters();
    assert.equal(instance._body.focused, true);
    settings.set('focus-editor', false);
    instance._title.focused = false;
    instance._body.set_text('A note');
    const saving = instance._submit();
    calls.at(-1).reply({ok: true, path: '/vault/quick.md'});
    await saving;
    flushLaters();
    assert.equal(instance._title.focused, true);
    instance.disable();
    await settle();
});
