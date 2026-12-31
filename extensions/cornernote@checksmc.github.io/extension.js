import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Pango from 'gi://Pango';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Config from 'resource:///org/gnome/shell/misc/config.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as ShellEntry from 'resource:///org/gnome/shell/ui/shellEntry.js';

const NoteEntry = GObject.registerClass(class CornerNoteEntry extends St.Entry {
    vfunc_get_preferred_height(width) {
        // Keep all wrapped lines in the scrollable content when space runs out.
        const [, natural] = super.vfunc_get_preferred_height(width);
        return [natural, natural];
    }

    vfunc_allocate(box) {
        super.vfunc_allocate(box);
        // St.Entry normally allocates only a line of text in an empty field.
        // Fill the editor so its entire writing area can receive clicks.
        const content = this.get_theme_node().get_content_box(box);
        this.clutter_text.allocate(content);
        const hint = this.get_hint_actor();
        if (hint?.visible) {
            const allocation = hint.get_allocation_box();
            const height = allocation.y2 - allocation.y1;
            allocation.y1 = content.y1;
            allocation.y2 = content.y1 + height;
            hint.allocate(allocation);
        }
    }
});

function emptyDraft() {
    return {title: '', content: '', date_tag: ''};
}

function verticalBox(properties = {}) {
    // St removed `vertical` in Shell 51; `orientation` first appeared in 48.
    const orientation = Number.parseInt(Config.PACKAGE_VERSION) >= 48
        ? {orientation: Clutter.Orientation.VERTICAL} : {vertical: true};
    return new St.BoxLayout({...orientation, ...properties});
}

export default class CornerNoteExtension extends Extension {
    enable() {
        this._disabling = false;
        // Plain draft data survives disable/enable (including screen lock).
        // It intentionally does not survive a Shell restart or logout.
        this._draft ??= emptyDraft();
        this._requests ??= new Set();
        this._generation = (this._generation ?? 0) + 1;
        this._indicator = new PanelMenu.Button(1.0, 'CornerNote');
        this._indicator.add_child(new St.Icon({
            icon_name: 'accessories-text-editor-symbolic',
            style_class: 'system-status-icon',
        }));

        const section = new PopupMenu.PopupMenuSection();
        const form = this._form = verticalBox({style_class: 'cornernote-form'});
        section.box.add_child(form);
        this._indicator.menu.addMenuItem(section);
        form.add_child(new St.Label({text: 'Quick note', style_class: 'cornernote-heading'}));

        this._title = new St.Entry({hint_text: 'Title or path/to/note.md',
            accessible_name: 'Note title', can_focus: true, x_expand: true});
        this._body = new NoteEntry({hint_text: 'Write a Markdown note…',
            accessible_name: 'Note body', can_focus: true, x_expand: true,
            style_class: 'cornernote-body', reactive: true, y_expand: true});
        const text = this._body.clutter_text;
        text.set_single_line_mode(false);
        text.set_activatable(false);
        text.set_line_wrap(true);
        text.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR);
        text.set_max_length(262144);
        // Below the last line Shell picks the entry itself, not ClutterText.
        // Let normal text clicks keep their native caret and selection handling.
        this._body.connect('button-press-event', (_entry, event) => {
            if (event.get_button() === 1 && !this._saving)
                this._body.grab_key_focus();
            return Clutter.EVENT_PROPAGATE;
        });
        this._title.clutter_text.set_max_length(4096);
        this._date = new St.Entry({hint_text: 'Date: today, tomorrow, none…',
            accessible_name: 'Note date (blank means today)', can_focus: true, x_expand: true});
        this._date.clutter_text.set_max_length(256);
        form.add_child(this._title);

        const scroll = new St.ScrollView({style_class: 'cornernote-body-scroll',
            hscrollbar_policy: St.PolicyType.NEVER, vscrollbar_policy: St.PolicyType.AUTOMATIC,
            x_expand: true, overlay_scrollbars: true});
        this._bodyScroll = scroll;
        const bodyBox = verticalBox({x_expand: true});
        bodyBox.add_child(this._body);
        // ScrollView's single-child API differs between supported Shell versions.
        if (typeof scroll.set_child === 'function')
            scroll.set_child(bodyBox);
        else
            scroll.add_actor(bodyBox);
        form.add_child(scroll);
        form.add_child(this._date);

        this._save = new St.Button({label: 'Save note', style_class: 'button',
            can_focus: true, x_expand: true, accessible_name: 'Save note (Control Enter)'});
        this._save.connect('clicked', () => this._submit());
        form.add_child(this._save);
        this._status = new St.Label({text: 'Ctrl+Enter saves · Esc hides',
            style_class: 'cornernote-status', x_expand: true});
        this._status.clutter_text.set_line_wrap(true);
        form.add_child(this._status);
        this._indicator.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._indicator.menu.addAction('Open full editor', () => this._openEditor());
        this._indicator.menu.addAction('Quick Note Settings', () => this.openPreferences());

        this._settings = this.getSettings();
        this._settingsChanged = this._settings.connect('changed', () => this._applySettings());
        this._applySettings();

        this._fillDraft(this._draft);
        this._setBusy(Boolean(this._saving));
        this._title.clutter_text.connect('activate', () => this._body.grab_key_focus());
        for (const field of ['title', 'body', 'date']) {
            const entry = this[`_${field}`];
            ShellEntry.addContextMenu(entry);
            entry.clutter_text.connect('key-focus-in', () => {
                if (!this._restoreFocus)
                    this._focusedField = field;
            });
            entry.clutter_text.connect('text-changed', () => {
                this._draft = this._readDraft();
                if (field === 'body')
                    this._queueCursorScroll();
            });
            entry.clutter_text.connect('key-press-event', (_actor, event) => {
                const symbol = event.get_key_symbol();
                if ((symbol === Clutter.KEY_Return || symbol === Clutter.KEY_KP_Enter) &&
                    (event.get_state() & Clutter.ModifierType.CONTROL_MASK)) {
                    this._submit();
                    return Clutter.EVENT_STOP;
                }
                if (symbol === Clutter.KEY_Escape) {
                    this._indicator.menu.close();
                    return Clutter.EVENT_STOP;
                }
                return Clutter.EVENT_PROPAGATE;
            });
        }
        text.connect('cursor-changed', () => this._queueCursorScroll());
        text.connect('notify::allocation', () => this._queueCursorScroll());
        this._indicator.menu.connect('open-state-changed', (_menu, open) => {
            if (open) {
                this._restoreFocus = true;
                this._queueCursorScroll();
                this._refreshStatus();
            } else {
                this._restoreFocus = false;
                for (const entry of [this._title, this._body, this._date])
                    entry.menu.close();
            }
        });
        Main.panel.addToStatusArea(this.uuid, this._indicator);
    }

    _applySettings() {
        const width = this._settings.get_int('popup-width');
        const height = this._settings.get_int('editor-height');
        this._form.set_style(`width: ${width}px;`);
        this._bodyScroll.set_style(`height: ${height}px;`);
        const font = this._settings.get_boolean('monospace') ? 'font-family: monospace;' : '';
        this._body.set_style(font);
        this._queueCursorScroll();
    }

    _readDraft() {
        return {title: this._title.get_text(), content: this._body.get_text(),
            date_tag: this._date.get_text()};
    }

    _fillDraft(draft) {
        this._title.set_text(draft.title);
        this._body.set_text(draft.content);
        this._date.set_text(draft.date_tag);
    }

    _setBusy(busy) {
        // Move keyboard focus off the entry before blocking pointer and Tab
        // access. Toggling ClutterText.editable disrupts its input method.
        if (busy && this._indicator.menu.isOpen)
            this._indicator.menu.actor.grab_key_focus();
        this._save.reactive = !busy;
        this._save.can_focus = !busy;
        this._save.label = busy ? 'Saving…' : 'Save note';
        for (const entry of [this._title, this._body, this._date]) {
            if (busy)
                entry.menu?.close();
            entry.reactive = !busy;
            entry.can_focus = !busy;
        }
    }

    _queueCursorScroll() {
        if (this._disabling || this._cursorLater || !this._indicator)
            return;
        // Wait for wrapping and allocation before measuring a pasted/typed line.
        this._cursorLater = global.compositor.get_laters().add(Meta.LaterType.BEFORE_REDRAW, () => {
            this._cursorLater = 0;
            if (this._disabling || !this._body || !this._bodyScroll)
                return false;
            // Shell's menu grab and keyboard navigation run after the open signal.
            if (this._restoreFocus) {
                this._restoreFocus = false;
                const firstField = this._settings.get_boolean('focus-editor') ? 'body' : 'title';
                this[`_${this._focusedField ?? firstField}`].grab_key_focus();
            }
            const text = this._body.clutter_text;
            const [valid, , y, height] = text.position_to_coords(text.get_cursor_position());
            if (valid) {
                const top = this._body.get_allocation_box().y1 + text.get_allocation_box().y1 + y;
                const adjustment = this._bodyScroll.vadjustment ?? this._bodyScroll.vscroll.adjustment;
                adjustment.clamp_page(Math.max(0, top - 8), top + height + 8);
            }
            return false;
        });
    }

    _message(message, error = false) {
        if (!this._indicator)
            return;
        // Plain text only: saved paths and errors must never become markup.
        this._status.set_text(message);
        if (error)
            this._status.add_style_class_name('cornernote-error');
        else
            this._status.remove_style_class_name('cornernote-error');
    }

    _bridge() {
        try {
            const [, contents] = this.dir.get_child('bridge.json').load_contents(null);
            const bridge = JSON.parse(new TextDecoder().decode(contents));
            if (!Array.isArray(bridge.command) || bridge.command.length !== 2 ||
                !bridge.command.every(arg => typeof arg === 'string' && arg.startsWith('/')) ||
                (bridge.config_path !== undefined && typeof bridge.config_path !== 'string'))
                throw new Error('Invalid bridge command');
            return bridge;
        } catch (_error) {
            throw new Error('Reinstall the extension with packaging/gnome/install_extension.py.');
        }
    }

    _request(arguments_, input = null, writing = false) {
        const bridge = this._bridge();
        const launcher = new Gio.SubprocessLauncher({flags:
            Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE |
            Gio.SubprocessFlags.STDERR_PIPE});
        if (bridge.config_path)
            launcher.setenv('CORNERNOTE_CONFIG', bridge.config_path, true);
        const process = launcher.spawnv([...bridge.command, ...arguments_]);
        const request = {process, cancellable: new Gio.Cancellable(), writing};
        this._requests.add(request);
        return new Promise((resolve, reject) => {
            process.communicate_utf8_async(input, request.cancellable, (proc, result) => {
                this._requests.delete(request);
                try {
                    const [, stdout, stderr] = proc.communicate_utf8_finish(result);
                    // launch has human-readable diagnostics; shell uses a JSON protocol.
                    if (arguments_[0] === 'launch') {
                        if (!proc.get_successful())
                            throw new Error(stderr.trim() || 'Could not open the editor.');
                        resolve({ok: true});
                        return;
                    }
                    let response;
                    try {
                        response = JSON.parse(stdout);
                    } catch (_error) {
                        throw new Error(stderr.trim() || 'CornerNote returned an invalid response.');
                    }
                    if (!proc.get_successful() || response?.ok !== true)
                        throw new Error(response?.error || stderr.trim() || 'CornerNote failed.');
                    resolve(response);
                } catch (error) {
                    reject(error);
                }
            });
        });
    }

    async _refreshStatus() {
        if (this._statusPending || this._saving)
            return;
        const generation = this._generation;
        const token = {};
        this._statusPending = token;
        try {
            const result = await this._request(['shell', 'status']);
            if (this._indicator && generation === this._generation &&
                this._statusPending === token && !this._saving)
                this._message(`${result.note_filename} · ${result.vault}\nCtrl+Enter saves · Esc hides`);
        } catch (error) {
            if (generation === this._generation && this._statusPending === token && !this._saving)
                this._message(error.message, true);
        } finally {
            if (this._statusPending === token)
                this._statusPending = null;
        }
    }

    async _submit() {
        if (this._saving || !this._indicator)
            return;
        const draft = this._readDraft();
        if (!draft.title.trim() && !draft.content.trim()) {
            this._message('Enter a title or note before saving.', true);
            return;
        }
        const token = {};
        this._saving = token;
        // An earlier status reply must not replace this save's success/error.
        this._statusPending = null;
        this._setBusy(true);
        this._message('Saving…');
        try {
            const result = await this._request(['shell', 'submit'], JSON.stringify(draft), true);
            if (typeof result.path !== 'string')
                throw new Error('Save result is unclear. Check your vault before retrying.');
            // Clipboard reads can finish after Save was pressed. Never erase
            // edits that arrived while the submitted snapshot was being saved.
            const unchanged = Object.keys(draft).every(key => this._draft[key] === draft[key]);
            if (unchanged) {
                this._draft = emptyDraft();
                this._focusedField = null;
            }
            if (this._indicator) {
                if (unchanged)
                    this._fillDraft(this._draft);
                this._message(`Saved to ${result.path}${unchanged ? '' : '\nNew edits kept in the draft.'}`);
            }
        } catch (error) {
            this._message(error.message, true);
        } finally {
            if (this._saving === token)
                this._saving = null;
            if (this._indicator) {
                this._setBusy(false);
                // Disabling input during the write drops Shell's keyboard focus.
                // Resume the draft on error, or start a fresh note on success.
                if (this._indicator.menu.isOpen) {
                    this._restoreFocus = true;
                    this._queueCursorScroll();
                }
            }
        }
    }

    async _openEditor() {
        const generation = this._generation;
        try {
            await this._request(['launch']);
        } catch (error) {
            if (this._indicator && generation === this._generation) {
                this._indicator.menu.open();
                this._message(error.message, true);
            }
        }
    }

    disable() {
        this._disabling = true;
        this._generation = (this._generation ?? 0) + 1;
        if (this._indicator)
            this._draft = this._readDraft();
        for (const request of this._requests ?? []) {
            // A file append must finish. Cancelling its reply would leave the
            // user unable to tell whether retrying would duplicate their note.
            // Its callback retains only the extension and process, no actors.
            if (!request.writing)
                request.cancellable.cancel();
        }
        this._statusPending = null;
        this._settings?.disconnect(this._settingsChanged);
        this._settings = null;
        this._restoreFocus = false;
        if (this._cursorLater) {
            global.compositor.get_laters().remove(this._cursorLater);
            this._cursorLater = 0;
        }
        this._indicator?.destroy();
        this._indicator = null;
        this._form = null;
        this._title = null;
        this._body = null;
        this._bodyScroll = null;
        this._date = null;
        this._save = null;
        this._status = null;
    }
}
