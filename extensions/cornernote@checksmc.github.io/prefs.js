import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk';

import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

export default class CornerNotePreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings();
        const page = new Adw.PreferencesPage({title: 'Quick Note'});
        const layout = new Adw.PreferencesGroup({title: 'Popup layout'});
        const editor = new Adw.PreferencesGroup({title: 'Markdown editor'});

        for (const [key, title] of [
            ['popup-width', 'Popup width'],
            ['editor-height', 'Writing area height'],
        ]) {
            const [, [min, max]] = settings.settings_schema.get_key(key).get_range().recursiveUnpack();
            const input = Gtk.SpinButton.new_with_range(min, max, 10);
            input.valign = Gtk.Align.CENTER;
            input.set_value(settings.get_int(key));
            input.connect('value-changed', () => settings.set_int(key, input.get_value_as_int()));
            const row = new Adw.ActionRow({title, subtitle: 'Pixels', activatable_widget: input});
            row.add_suffix(input);
            layout.add(row);
        }
        for (const [key, title] of [
            ['monospace', 'Use a monospace font'],
            ['focus-editor', 'Start new notes in the writing area'],
        ]) {
            const row = new Adw.SwitchRow({title});
            settings.bind(key, row, 'active', Gio.SettingsBindFlags.DEFAULT);
            editor.add(row);
        }

        page.add(layout);
        page.add(editor);
        window.add(page);
    }
}
