#!/usr/bin/env python3
"""CornerNote GTK frontend and daemon for Linux and Windows."""

from __future__ import annotations

import datetime as dt
from contextlib import ExitStack
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

try:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango
except (ImportError, ValueError) as exc:
    print(
        "CornerNote requires PyGObject, GTK 3 and Cairo. "
        "On Fedora install python3-gobject python3-cairo gtk3; "
        "on Windows use the MSYS2 UCRT64 setup in README.md.",
        file=sys.stderr,
    )
    raise SystemExit(1) from exc

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from runtime import start_server, install_shutdown_signals, watch_suspend_resume as watch_host_sleep
from desktop import create_backend
from desktop_contract import BackendFactory
from host_contract import SleepMonitorFactory, Subscription
from draft_store import load_drafts, recovery_path, save_drafts
from draft_tabs import DraftTabs
from history_view import HistoryPage
from markdown_render import render_markdown
from markdown_view import apply_spans, make_view, show_markdown
import note_service
from settings_view import SettingsPage
from state import Mode, NoteState
from config import CONFIG_PATH, Config, load_config, save_config
from style import build_css


class CornerNote(Gtk.Window):
    """Single overlay window; GTK owns all event and animation scheduling."""

    def __init__(
        self, config: Config, *, backend_factory: BackendFactory | None = None,
        config_path: str | Path | None = None,
        autostart_manager: Any = None,
    ) -> None:
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.config = config
        self.config_path = Path(
            config_path if config_path is not None
            else os.environ.get("CORNERNOTE_CONFIG", CONFIG_PATH)
        )
        self.draft_path = recovery_path(self.config_path)
        self._autosave_source: int | None = None
        self._drafts_dirty = False
        self._restoring = True
        self._recovery_error = ""
        try:
            self.state = load_drafts(self.draft_path)
        except (OSError, ValueError, RecursionError) as exc:
            self.state = NoteState()
            self._recovery_error = f"Cannot restore {self.draft_path}: {exc}"
            print(f"[cornernote] {self._recovery_error}", file=sys.stderr)
        self.pointer_inside = False
        self.dropdown_open = False
        self.file_chooser_open = False
        self.expanded = False
        self.animation_source: int | None = None
        self.collapse_source: int | None = None
        self.theme_refresh_source: int | None = None
        self.resume_source: int | None = None
        self.sleep_monitor: Subscription | None = None
        self.animation_start = 0.0
        self.animation_from = 0
        self.animation_to = 0
        self.position_vertical_base = 0
        self.active_monitor: Any | None = None
        self.theme_monitors: list[Gio.FileMonitor] = []
        self.display_handlers: list[tuple[Any, int]] = []
        self.active_search_dialog: Gtk.FileChooserDialog | None = None
        self._updating_append_controls = False
        self._title_was_filepath = False
        self._quit_pending = False
        self.autostart_manager = autostart_manager

        self.set_title("CornerNote")
        self.set_name("cornernote")
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_default_size(config["width"], config["height"])
        self.set_size_request(config["width"], config["height"])
        self.set_app_paintable(True)

        self.desktop = (backend_factory or create_backend)(self, config)
        self.desktop.initialize()
        self._sync_layer()
        self._apply_position(initial=True)
        self.desktop.set_keyboard_interactivity(False)

        self._build_ui()
        self._install_accelerators()
        self._install_css()
        self.add_events(
            Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.connect("enter-notify-event", self._on_enter)
        self.connect("leave-notify-event", self._on_leave)
        self.connect("key-press-event", self._on_key)
        self.connect("delete-event", self._on_delete)
        self.connect("destroy", self._on_destroy)
        self.connect("realize", lambda *_: self._refresh_clock())
        display = Gdk.Display.get_default()
        if display is not None:
            for event in ("monitor-added", "monitor-removed"):
                self.display_handlers.append(
                    (display, display.connect(event, self._on_monitors_changed))
                )
        self.settings_page.set_desktop(self.desktop.selection)
        if self.desktop.selection.capabilities.edge_overlay:
            self.show_all()
        else:
            # Populate children without briefly mapping the managed window.
            self.get_child().show_all()
        self.page_stack.set_visible_child_name("note")
        self.dialog_box.hide()
        self.status_label.hide()
        self._display_draft()
        if self._recovery_error:
            self._show_status("Recovery unavailable · see details")
            self.status_label.set_tooltip_text(self._recovery_error)
        elif any(draft.has_edits() for draft in self.state.drafts):
            self._show_status("Drafts restored")
        self._watch_theme_files()
        self._clock_source = GLib.timeout_add_seconds(30, self._refresh_clock)
        self.settings_page.update_panel.configure(self.config.get("auto_update", False))

    def _sync_layer(self) -> None:
        """Apply stacking through the current desktop integration."""
        self.desktop.sync_stacking(self.expanded)

    def watch_suspend_resume(
        self, monitor_factory: SleepMonitorFactory = watch_host_sleep
    ) -> None:
        """Use the host's sleep subscription without depending on its event API."""
        if self.sleep_monitor is not None:
            self.sleep_monitor.close()
            self.sleep_monitor = None
        try:
            self.sleep_monitor = monitor_factory(self._on_sleep_changed)
        except (GLib.Error, OSError) as exc:
            print(
                f"[cornernote] suspend notifications unavailable: {exc}",
                file=sys.stderr,
            )

    def _on_sleep_changed(self, sleeping: bool) -> None:
        """Prepare the overlay before sleep and schedule restoration after wake."""
        print(
            f"[cornernote] sleep notification: {'suspending' if sleeping else 'resuming'}",
            file=sys.stderr,
            flush=True,
        )
        if sleeping:
            self._cancel_collapse()
            self._stop_animation()
            self.pointer_inside = False
            if self.desktop.selection.capabilities.edge_overlay:
                self.expanded = self.state.forced_open
            self.desktop.set_keyboard_interactivity(self.expanded)
            self._sync_layer()
            return
        if self.resume_source is not None:
            GLib.source_remove(self.resume_source)
        self.resume_source = GLib.timeout_add(800, self._restore_after_resume)

    def _restore_after_resume(self) -> bool:
        """Recreate the layer-shell surface after the compositor resumes."""
        print(
            "[cornernote] restoring overlay after resume", file=sys.stderr, flush=True
        )
        self.resume_source = None
        self._cancel_collapse()
        self._stop_animation()
        if not self.desktop.selection.capabilities.edge_overlay:
            # Keep managed fallback windows exactly as visible/hidden as before
            # sleep. There is no layer surface to recreate.
            self._refresh_clock()
            return GLib.SOURCE_REMOVE
        self.pointer_inside = False
        self.expanded = self.state.forced_open
        self.dropdown_open = False
        self.file_chooser_open = False
        self.hide()
        self.desktop.restore()
        self._sync_layer()
        self.desktop.set_keyboard_interactivity(self.expanded)
        self.active_monitor = None
        self._apply_position(initial=True)
        self.show()
        if self.state.forced_open:
            self.present()
            self._animate_to(self.position_vertical_base, on_done=self._sync_layer)
        self._refresh_clock()
        return GLib.SOURCE_REMOVE

    def _on_monitors_changed(
        self, _display: Gdk.Display, _monitor: Gdk.Monitor
    ) -> None:
        """Re-evaluate the configured screen once GDK updates its monitor list."""
        GLib.idle_add(self._refresh_monitor)

    def _refresh_monitor(self) -> bool:
        self._apply_position()
        return GLib.SOURCE_REMOVE

    def idle_margin(self) -> int:
        """Return the backend's position for a collapsed note."""
        return self.desktop.idle_position

    def _monitor_selection(self) -> tuple[Any | None, Any | None, int]:
        """Resolve the configured display and return its GDK index."""
        display = Gdk.Display.get_default()
        if display is None:
            return None, None, -1
        count = display.get_n_monitors()
        primary = display.get_primary_monitor()
        selected = self.config.get("monitor", "primary")
        if selected == "primary":
            monitor = primary or (display.get_monitor(0) if count else None)
        else:
            try:
                monitor = display.get_monitor(int(selected))
            except (TypeError, ValueError):
                monitor = None
            if monitor is None:
                monitor = primary or (display.get_monitor(0) if count else None)
        index = next((i for i in range(count) if display.get_monitor(i) == monitor), -1)
        return display, monitor, index

    def _apply_position(self, initial: bool = False) -> None:
        """Let the desktop integration position the note where supported."""
        self._stop_animation()
        _display, monitor, _monitor_index = self._monitor_selection()
        self.active_monitor = monitor
        self.desktop.apply_position(monitor, initial, self.expanded)
        self.position_vertical_base = self.desktop.open_position

    def _build_ui(self) -> None:
        """Construct the note editor, status area, and root layout."""
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        root.get_style_context().add_class("corner-note-root")

        root.pack_start(self._build_header(), False, False, 0)

        separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        separator.get_style_context().add_class("cn-separator")
        root.pack_start(separator, False, False, 0)

        self.page_stack = Gtk.Stack()
        self.page_stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.page_stack.set_hhomogeneous(False)
        self.page_stack.set_vhomogeneous(False)
        root.pack_start(self.page_stack, True, True, 0)
        self.page_stack.add_named(self._build_note_page(), "note")
        self.settings_page = SettingsPage(
            self.config,
            self._save_settings,
            self._show_note_page,
            self._apply_style_config,
            self._show_status,
            self._on_folder_popup,
            self._on_chooser_changed,
            on_autostart_change=self._save_autostart_preference,
            autostart_manager=self.autostart_manager,
        )
        self.page_stack.add_named(self.settings_page, "settings")
        self.history_page = HistoryPage()
        self.page_stack.add_named(self.history_page, "history")
        # Window size requests are minima in GTK. A viewport stops child/font
        # requisitions from enlarging the layer surface beyond the saved size.
        # Small notes can scroll to controls that do not fit in the viewport.
        self.layout_scroll = Gtk.ScrolledWindow()
        self.layout_scroll.set_policy(
            Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC
        )
        self.layout_scroll.set_propagate_natural_width(False)
        self.layout_scroll.set_propagate_natural_height(False)
        self.layout_scroll.add(root)
        self.add(self.layout_scroll)

    def _build_header(self) -> Gtk.Box:
        """Build the clock and page navigation controls."""
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        header.get_style_context().add_class("cn-header")
        self.day_label = Gtk.Label(xalign=0)
        self.day_label.get_style_context().add_class("cn-day")
        header.pack_start(self.day_label, False, False, 2)
        header.pack_start(Gtk.Box(), True, True, 0)
        date_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.date_label = Gtk.Label(xalign=1)
        self.time_label = Gtk.Label(xalign=1)
        self.date_label.get_style_context().add_class("cn-date")
        self.time_label.get_style_context().add_class("cn-time")
        date_box.pack_start(self.date_label, False, False, 0)
        date_box.pack_start(self.time_label, False, False, 0)
        header.pack_end(date_box, False, False, 2)
        self.settings_button = Gtk.Button(label="[ ⚙ ]")
        self.settings_button.set_tooltip_text("CornerNote settings")
        self.settings_button.connect("clicked", lambda *_: self._toggle_settings())
        header.pack_end(self.settings_button, False, False, 4)
        self.history_button = Gtk.Button(label="History")
        self.history_button.set_tooltip_text("Browse saved notes · Ctrl+H")
        self.history_button.connect("clicked", lambda *_: self._toggle_history())
        header.pack_end(self.history_button, False, False, 2)
        if not self.desktop.selection.capabilities.edge_overlay:
            quit_button = Gtk.Button(label="Quit")
            quit_button.set_tooltip_text("Keep drafts locally and quit CornerNote")
            quit_button.connect("clicked", lambda *_: self._request_quit())
            header.pack_end(quit_button, False, False, 2)
        return header

    def _build_note_page(self) -> Gtk.Box:
        """Build the draft editor and its submission controls."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        note_page = self.editor_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        page.pack_start(note_page, True, True, 0)

        self.draft_tabs = DraftTabs(
            self.state, self._switch_draft, self._new_draft, self._close_draft,
        )
        note_page.pack_start(self.draft_tabs, False, False, 0)
        self.title_entry = Gtk.Entry()
        self.title_entry.set_width_chars(1)
        self.title_entry.set_placeholder_text("Title…  (Enter for body)")
        self.title_entry.get_style_context().add_class("cn-title")
        self.title_entry.connect("activate", self._on_title_enter)
        self.title_entry.connect("changed", self._on_title_changed)
        note_page.pack_start(self.title_entry, False, False, 3)

        formatting = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        for label, tooltip, action in (
            ("H1", "Heading · Ctrl+1", self._insert_heading_marker),
            ("B", "Bold · Ctrl+B", lambda: self._wrap_selection("**")),
            ("I", "Italic · Ctrl+I", lambda: self._wrap_selection("*")),
            ("U", "Underline · Ctrl+U", lambda: self._wrap_selection("<u>", "</u>")),
        ):
            button = Gtk.Button(label=label)
            button.set_focus_on_click(False)
            button.set_tooltip_text(tooltip)
            button.connect(
                "clicked", lambda _button, callback=action: self._format_body(callback)
            )
            formatting.pack_start(button, False, False, 0)
        self.preview_button = Gtk.ToggleButton(label="Preview")
        self.preview_button.set_tooltip_text("Show rendered formatting · Ctrl+P")
        self.preview_button.connect("toggled", self._on_preview_toggled)
        formatting.pack_end(self.preview_button, False, False, 0)
        note_page.pack_start(formatting, False, False, 0)

        self.content_buffer = Gtk.TextBuffer()
        self.content_view = Gtk.TextView(buffer=self.content_buffer)
        self.content_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.content_view.set_left_margin(5)
        self.content_view.set_right_margin(5)
        self.content_view.get_style_context().add_class("cn-content")
        self.content_buffer.connect("changed", self._sync_draft)
        self.content_buffer.connect("changed", self._refresh_markdown)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.set_min_content_height(60)
        scroller.add(self.content_view)
        self.body_stack = Gtk.Stack()
        self.body_stack.set_hhomogeneous(False)
        self.body_stack.set_vhomogeneous(False)
        self.body_stack.add_named(scroller, "edit")
        self.preview_view = make_view()
        preview_scroll = Gtk.ScrolledWindow()
        preview_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        preview_scroll.set_min_content_height(60)
        preview_scroll.add(self.preview_view)
        self.body_stack.add_named(preview_scroll, "preview")
        note_page.pack_start(self.body_stack, True, True, 2)

        self.submission_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        note_page.pack_start(self.submission_box, False, False, 0)
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.date_mode_combo = Gtk.ComboBoxText()
        self.date_mode_combo.append("date", "Date")
        self.date_mode_combo.append("none", "No date")
        self.date_mode_combo.set_active_id("date")
        self.date_mode_combo.connect("changed", self._on_date_mode_changed)
        self.date_mode_combo.connect("notify::popup-shown", self._on_folder_popup)
        controls.pack_start(self.date_mode_combo, False, False, 0)
        self.date_entry = Gtk.Entry()
        self.date_entry.set_width_chars(1)
        self.date_entry.set_placeholder_text("today / tomorrow / 14.10 / none")
        self.date_entry.get_style_context().add_class("cn-date-entry")
        self.date_entry.connect("changed", self._on_date_entry_changed)
        controls.pack_start(self.date_entry, True, True, 0)
        self.folder_combo = Gtk.ComboBoxText()
        for renderer in self.folder_combo.get_cells():
            renderer.set_property("max-width-chars", 12)
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        self.folder_combo.get_style_context().add_class("cn-folder")
        self._refresh_folder_choices()
        self.folder_combo.connect("changed", self._sync_draft)
        self.folder_combo.connect("notify::popup-shown", self._on_folder_popup)
        controls.pack_start(self.folder_combo, False, False, 0)
        self.submission_box.pack_start(controls, False, False, 1)

        append_options = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.append_mode_check = Gtk.CheckButton(label="Append mode")
        self.append_mode_check.set_tooltip_text(
            "Treat the title as a Markdown filepath inside your vault"
        )
        self.append_mode_check.connect("toggled", self._on_append_checkbox_toggled)
        append_options.pack_start(self.append_mode_check, False, False, 0)
        self.submission_box.pack_start(append_options, False, False, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.status_label = Gtk.Label(xalign=0)
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.status_label.get_style_context().add_class("cn-status")
        footer.pack_start(self.status_label, True, True, 0)
        self.save_button = Gtk.Button(label="[ Submit · Ctrl+Enter ]")
        self.save_button.get_style_context().add_class("cn-save")
        self.save_button.connect("clicked", lambda *_: self.commit_note())
        footer.pack_end(self.save_button, False, False, 0)
        self.submission_box.pack_start(footer, False, False, 0)

        self.dialog_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.dialog_box.get_style_context().add_class("cn-dialog")
        self.discard_prompt_label = Gtk.Label(label="Discard draft?")
        self.dialog_box.pack_start(self.discard_prompt_label, True, True, 2)
        self.discard_yes = Gtk.Button()
        self.discard_no = Gtk.Button(label="Cancel")
        self.discard_yes.connect("clicked", lambda *_: self._resolve_discard(True))
        self.discard_no.connect("clicked", lambda *_: self._resolve_discard(False))
        self.dialog_box.pack_end(self.discard_no, False, False, 0)
        self.dialog_box.pack_end(self.discard_yes, False, False, 0)
        page.pack_start(self.dialog_box, False, False, 0)
        return page

    def _show_settings(self) -> None:
        """Populate setting controls from the active configuration."""
        self.history_button.set_label("History")
        self.history_button.set_tooltip_text("Browse saved notes · Ctrl+H")
        _display, _monitor, monitor_index = self._monitor_selection()
        self.settings_page.set_config(self.config, monitor_index)
        self.page_stack.set_visible_child_name("settings")
        self.settings_page.fields["default_vault_path"].grab_focus()

    def _toggle_settings(self) -> None:
        """Switch between settings and the note editor from the header button."""
        if self.state.mode == Mode.DISCARD_CONFIRM:
            return
        if self.page_stack.get_visible_child_name() == "settings":
            self._show_note_page()
        else:
            self._show_settings()

    def _toggle_history(self) -> None:
        """Browse vault notes while retaining all editable draft fields."""
        if self.state.mode == Mode.DISCARD_CONFIRM:
            return
        if self.page_stack.get_visible_child_name() == "history":
            self._show_note_page()
            return
        self.page_stack.set_visible_child_name("history")
        self.history_button.set_label("Draft")
        self.history_button.set_tooltip_text("Return to current draft · Ctrl+H")
        self.history_page.open(self.config)
        self.history_page.search_entry.grab_focus()

    def _show_note_page(self) -> None:
        """Return to the note editor and restore the active editing focus."""
        self.page_stack.set_visible_child_name("note")
        self.history_button.set_label("History")
        self.history_button.set_tooltip_text("Browse saved notes · Ctrl+H")
        self._focus_editor()

    def _focus_editor(self) -> None:
        """Restore focus to the currently visible draft control."""
        if self.state.mode == Mode.CONTENT:
            (
                self.preview_view
                if self.preview_button.get_active()
                else self.content_view
            ).grab_focus()
        elif self.state.mode != Mode.DISCARD_CONFIRM:
            self.title_entry.grab_focus()

    def _save_settings(self) -> bool:
        """Validate, persist, and close settings after a successful save."""
        new_config = self.settings_page.read_config(self.config)
        if not new_config["default_vault_path"] or not new_config[
            "note_filename"
        ].endswith(".md"):
            self.settings_page.status.set_text("Enter a vault path and a .md filename.")
            return False
        try:
            save_config(new_config, self.config_path)
        except OSError as exc:
            self.settings_page.status.set_text(f"Could not save settings: {exc}")
            return False
        self.config.update(new_config)
        self.settings_page.update_panel.configure(new_config["auto_update"])
        self.settings_page.set_width(new_config["width"])
        self._refresh_folder_choices()
        self._refresh_css()
        self._sync_layer()
        self.settings_page.status.set_text("Settings saved.")
        self._show_note_page()
        return True

    def _apply_style_config(self, updated: Config) -> None:
        """Persist appearance settings and refresh the overlay stylesheet."""
        save_config(updated, self.config_path)
        self.config.update(updated)
        self._refresh_css()

    def _save_autostart_preference(self, enabled: bool) -> None:
        updated = dict(self.config, autostart=enabled)
        save_config(updated, self.config_path)
        self.config.update(updated)

    def _on_chooser_changed(self, opened: bool) -> None:
        """Keep the overlay open while a file or appearance picker is active."""
        self.file_chooser_open = opened
        if opened:
            self._cancel_collapse()
        elif not self.pointer_inside and not self.state.forced_open:
            self._schedule_collapse()

    def _refresh_folder_choices(self) -> None:
        """Refresh the optional direct-child vault folder selector."""
        active = self.folder_combo.get_active_text() or "(root)"
        model = self.folder_combo.get_model()
        model.clear()
        self.folder_combo.append_text("(root)")
        vault = Path(self.config["default_vault_path"])
        folders = set(self.config.get("folders", []))
        try:
            folders.update(child.name for child in vault.iterdir() if child.is_dir())
        except OSError:
            pass
        self.available_folders = sorted(
            f for f in folders if Path(f).name == f and f not in (".", "..")
        )
        for folder in self.available_folders:
            self.folder_combo.append_text(folder)
        choices = ["(root)", *self.available_folders]
        self.folder_combo.set_active(choices.index(active) if active in choices else 0)

    def _on_folder_popup(self, combo: Any, _property: Any) -> None:
        """Keep the overlay open while a native combo menu is active."""
        self.dropdown_open = bool(combo.get_property("popup-shown"))
        if self.dropdown_open:
            self._cancel_collapse()
        elif not self.pointer_inside and not self.state.forced_open:
            self._schedule_collapse()

    def _watch_theme_files(self) -> None:
        """Watch KDE and Pywal palette files without polling."""
        config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        cache_home = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        for directory in (config_home, cache_home / "wal"):
            if not directory.is_dir():
                continue
            try:
                monitor = Gio.File.new_for_path(str(directory)).monitor_directory(
                    Gio.FileMonitorFlags.WATCH_MOVES, None
                )
                monitor.connect("changed", self._on_theme_file_changed)
                self.theme_monitors.append(monitor)
            except GLib.Error:
                pass

    def _on_theme_file_changed(self, _monitor: Any, file: Any, *_args: Any) -> None:
        """Schedule a coalesced style refresh after a palette change."""
        if file and file.get_basename() in ("kdeglobals", "colors.json"):
            if self.theme_refresh_source is not None:
                GLib.source_remove(self.theme_refresh_source)
            self.theme_refresh_source = GLib.timeout_add(
                180, self._refresh_css_debounced
            )

    def _refresh_css_debounced(self) -> bool:
        """Refresh CSS once after a short palette-write debounce."""
        self.theme_refresh_source = None
        self._refresh_css()
        return GLib.SOURCE_REMOVE

    def _refresh_css(self) -> bool:
        """Rebuild CSS from current theme configuration."""
        self.css_provider.load_from_data(build_css(self.config).encode("utf-8"))
        self._apply_dimensions()
        return GLib.SOURCE_REMOVE

    def _apply_dimensions(self) -> None:
        """Reset GTK's remembered window size after live settings changes."""
        width, height = self.config["width"], self.config["height"]
        self.set_size_request(width, height)
        self.set_default_size(width, height)
        self.resize(width, height)
        self._apply_position()

    def _install_css(self) -> None:
        """Install the initial theme on the default GDK screen."""
        self.css_provider = Gtk.CssProvider()
        self.css_provider.load_from_data(build_css(self.config).encode("utf-8"))
        screen = Gdk.Screen.get_default()
        if screen is None:
            raise RuntimeError("No default GDK screen is available")
        Gtk.StyleContext.add_provider_for_screen(
            screen,
            self.css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _refresh_clock(self) -> bool:
        """Update the compact local date and time labels."""
        now = dt.datetime.now()
        self.day_label.set_text(now.strftime("%a"))
        self.date_label.set_text(now.strftime("%d.%m.%y"))
        self.time_label.set_text(now.strftime("%H:%M"))
        return GLib.SOURCE_CONTINUE

    def _sync_draft(self, *_args: Any) -> None:
        """Copy the editable GTK controls into persistent in-memory state."""
        if self._restoring:
            return
        draft = self.state.draft
        draft.title = self.title_entry.get_text()
        start, end = self.content_buffer.get_bounds()
        draft.content = self.content_buffer.get_text(start, end, True)
        draft.date_tag = self.date_entry.get_text()
        draft.folder = self.folder_combo.get_active_text() or "(root)"
        draft.append_mode = (
            self.append_mode_check.get_active() or self._is_filepath_title(draft.title)
        )
        self.draft_tabs.rename(self.state.active_index, draft)
        if not self._recovery_error:
            self.status_label.hide()
        self._drafts_dirty = True
        # Coalesce keystrokes without postponing recovery during continuous typing.
        if self._autosave_source is None:
            self._autosave_source = GLib.timeout_add(500, self._autosave)

    def _autosave(self) -> bool:
        self._autosave_source = None
        self._flush_drafts()
        return GLib.SOURCE_REMOVE

    def _flush_drafts(self) -> bool:
        """Flush pending edits, keeping the previous snapshot on any write error."""
        if self._autosave_source is not None:
            GLib.source_remove(self._autosave_source)
            self._autosave_source = None
        if not self._drafts_dirty:
            return True
        try:
            if self._recovery_error and self.draft_path.exists():
                raise ValueError(self._recovery_error)
            save_drafts(self.draft_path, self.state)
        except (OSError, ValueError) as exc:
            self._show_status("Drafts not autosaved")
            self.status_label.set_tooltip_text(str(exc))
            print(f"[cornernote] draft recovery failed: {exc}", file=sys.stderr)
            return False
        self._drafts_dirty = False
        self._recovery_error = ""
        self.status_label.set_tooltip_text(None)
        return True

    def _is_filepath_title(self, title: str) -> bool:
        """Recognize Markdown file paths entered in the title field."""
        return (
            Path(os.path.expandvars(os.path.expanduser(title.strip()))).suffix.lower()
            == ".md"
        )

    def _on_title_changed(self, _entry: Gtk.Entry) -> None:
        """Automatically enable append mode when the title is a Markdown path."""
        if self._restoring:
            return
        is_filepath = self._is_filepath_title(self.title_entry.get_text())
        if is_filepath:
            self._set_append_mode(True)
        elif self._title_was_filepath:
            self._set_append_mode(False)
        self._title_was_filepath = is_filepath
        self._sync_draft()

    def _set_append_mode(self, enabled: bool) -> None:
        """Set the single append-mode control and synchronize the draft."""
        self._updating_append_controls = True
        self.append_mode_check.set_active(enabled)
        self._updating_append_controls = False
        self._sync_draft()

    def _on_append_checkbox_toggled(self, _button: Gtk.CheckButton) -> None:
        """Mirror checkbox changes in the submit mode selector."""
        if not self._updating_append_controls:
            self._set_append_mode(self.append_mode_check.get_active())

    def _on_date_mode_changed(self, combo: Gtk.ComboBoxText) -> None:
        """Set the date field to an explicit date or the no-date value."""
        if self._restoring:
            return
        no_date = combo.get_active_id() == "none"
        self.date_entry.set_sensitive(not no_date)
        expected = "none" if no_date else "today"
        current = self.date_entry.get_text().strip().casefold()
        if (current in ("none", "no date")) != no_date:
            self.date_entry.set_text(expected)
        self._sync_draft()

    def _on_date_entry_changed(self, _entry: Gtk.Entry) -> None:
        """Keep the date selector aligned when users type `none`."""
        if self._restoring:
            return
        value = self.date_entry.get_text().strip().casefold()
        expected = "none" if value in ("none", "no date") else "date"
        if self.date_mode_combo.get_active_id() != expected:
            self.date_mode_combo.set_active_id(expected)
        self._sync_draft()

    def _display_draft(self) -> None:
        """Populate the shared controls without writing intermediate values back."""
        draft = self.state.draft
        self._restoring = True
        try:
            self.draft_tabs.set_current_page(self.state.active_index)
            self.draft_tabs.rename(self.state.active_index, draft)
            self._title_was_filepath = self._is_filepath_title(draft.title)
            self.title_entry.set_text(draft.title)
            self.content_buffer.set_text(draft.content)
            self.date_entry.set_text(draft.date_tag)
            no_date = draft.date_tag.strip().casefold() in ("none", "no date")
            self.date_mode_combo.set_active_id("none" if no_date else "date")
            self.date_entry.set_sensitive(not no_date)
            self.append_mode_check.set_active(draft.append_mode or self._title_was_filepath)
            folder = draft.folder or "(root)"
            if folder != "(root)" and folder not in self.available_folders:
                # A disconnected vault must not silently redirect a recovered note.
                self.available_folders.append(folder)
                self.folder_combo.append_text(folder)
            index = 0 if folder == "(root)" else self.available_folders.index(folder) + 1
            self.folder_combo.set_active(index)
            self.draft_tabs.restore(self.content_buffer, self.preview_button)
        finally:
            self._restoring = False
        self.status_label.hide()
        self._focus_editor()

    def _switch_draft(self, index: int) -> None:
        if self._restoring or index == self.state.active_index:
            return
        self.draft_tabs.remember(
            self.state.active_index, self.content_buffer, self.preview_button.get_active(),
        )
        self.state.select_draft(index)
        self._display_draft()
        self._drafts_dirty = True
        self._flush_drafts()

    def _new_draft(self) -> None:
        if self.page_stack.get_visible_child_name() != "note" or self.state.mode == Mode.DISCARD_CONFIRM:
            return
        self.draft_tabs.remember(
            self.state.active_index, self.content_buffer, self.preview_button.get_active(),
        )
        self.state.new_draft()
        self.draft_tabs.add_draft(self.state.draft)
        self._display_draft()
        self._drafts_dirty = True
        self._flush_drafts()

    def _cycle_draft(self, step: int) -> None:
        if self.page_stack.get_visible_child_name() == "note" and self.state.mode != Mode.DISCARD_CONFIRM:
            index = (self.state.active_index + step) % len(self.state.drafts)
            self.draft_tabs.set_current_page(index)

    def _close_draft(self) -> None:
        if self.page_stack.get_visible_child_name() != "note" or self.state.mode == Mode.DISCARD_CONFIRM:
            return
        self._open_discard_prompt(close_tab=True)

    def _after_draft_closed(self, index: int, hide: bool) -> None:
        """Retire the submitted or discarded page and immediately update recovery."""
        self._restoring = True
        self.draft_tabs.remove_page(index)
        if self.draft_tabs.get_n_pages() == 0:
            self.draft_tabs.add_draft(self.state.draft)
        for i in range(index, len(self.state.drafts)):
            self.draft_tabs.rename(i, self.state.drafts[i])
        self._display_draft()
        self._drafts_dirty = True
        if self._flush_drafts() and hide:
            self.force_close()

    def _refresh_markdown(self, *_args: Any) -> None:
        """Style the editable source and update its rendered counterpart."""
        source = self.content_buffer.get_text(*self.content_buffer.get_bounds(), True)
        rendered = render_markdown(source)
        apply_spans(self.content_buffer, rendered.source_spans)
        show_markdown(self.preview_view.get_buffer(), source, rendered)

    def _on_preview_toggled(self, button: Gtk.ToggleButton) -> None:
        """Switch presentation without replacing the draft's Markdown buffer."""
        preview = button.get_active()
        self.body_stack.set_visible_child_name("preview" if preview else "edit")
        if preview:
            self._refresh_markdown()
            self.preview_view.grab_focus()
        else:
            self.content_view.grab_focus()

    def _toggle_preview(self) -> None:
        if self.page_stack.get_visible_child_name() == "note":
            self.preview_button.set_active(not self.preview_button.get_active())

    def _format_body(self, callback: Any) -> None:
        """Keep toolbar actions attached to the editable body and selection."""
        self.preview_button.set_active(False)
        self.state.begin_content()
        self.content_view.grab_focus()
        callback()

    def _on_title_enter(self, _entry: Any) -> None:
        """Move focus from title to body when Enter is pressed."""
        self.state.begin_content()
        self.preview_button.set_active(False)
        self.content_view.grab_focus()

    def _on_enter(self, _widget: Any, event: Any) -> bool:
        """Expand an edge overlay when the pointer enters its exposed tab."""
        if not self.desktop.selection.capabilities.edge_overlay:
            return False
        if event.detail == Gdk.NotifyType.INFERIOR:
            return False
        self.pointer_inside = True
        self._cancel_collapse()
        self.expand(focus=not self.expanded)
        return False

    def _on_leave(self, _widget: Any, event: Any) -> bool:
        """Schedule collapse after pointer and transient menus leave."""
        if not self.desktop.selection.capabilities.edge_overlay:
            return False
        if event.detail == Gdk.NotifyType.INFERIOR:
            return False
        self.pointer_inside = False
        if (
            not self.dropdown_open
            and not self.file_chooser_open
            and not self.state.forced_open
            and self.state.mode != Mode.DISCARD_CONFIRM
        ):
            self._schedule_collapse()
        return False

    def _animate_to(
        self, target: int, on_done: Callable[[], None] | None = None
    ) -> None:
        """Animate a backend position; call ``on_done`` once it arrives."""
        self._stop_animation()
        if not self.desktop.selection.capabilities.edge_overlay:
            if on_done is not None:
                on_done()
            return
        current = self.desktop.get_position()
        self.animation_from = current
        self.animation_to = target
        self.animation_start = time.monotonic()
        duration = max(1, self.config["anim_ms"]) / 1000.0

        def frame() -> bool:
            """Advance one animation frame and stop at the final position."""
            progress = min(1.0, (time.monotonic() - self.animation_start) / duration)
            eased = 1.0 - (1.0 - progress) ** 3
            value = round(
                self.animation_from + (self.animation_to - self.animation_from) * eased
            )
            self.desktop.set_position(value)
            if progress >= 1.0:
                self.animation_source = None
                if on_done is not None:
                    on_done()
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        self.animation_source = GLib.timeout_add(16, frame)

    def _stop_animation(self) -> None:
        """Cancel a running margin animation if one exists."""
        if self.animation_source is not None:
            GLib.source_remove(self.animation_source)
            self.animation_source = None

    def _cancel_collapse(self) -> None:
        """Cancel a pending hide callback."""
        if self.collapse_source is not None:
            GLib.source_remove(self.collapse_source)
            self.collapse_source = None

    def _schedule_collapse(self) -> None:
        """Schedule a deferred collapse after pointer leave."""
        if not self.desktop.selection.capabilities.edge_overlay:
            return
        self._cancel_collapse()

        def finish() -> bool:
            """Collapse only if no pointer or forced-open state prevents it."""
            self.collapse_source = None
            if (
                not self.pointer_inside
                and not self.dropdown_open
                and not self.file_chooser_open
                and not self.state.forced_open
            ):
                self.collapse()
            return GLib.SOURCE_REMOVE

        delay = int(self.config.get("collapse_delay_ms", 700))
        if delay <= 0:
            finish()
        else:
            self.collapse_source = GLib.timeout_add(delay, finish)

    def expand(self, focus: bool = False) -> None:
        """Reveal the overlay and optionally focus the active editor."""
        self.expanded = True
        self.desktop.set_keyboard_interactivity(True)
        if not self.desktop.selection.capabilities.edge_overlay:
            self.show()
        # Raise after sliding out so the note emerges from behind a panel on
        # the same edge instead of drawing its hidden part over the panel.
        self._animate_to(self.position_vertical_base, on_done=self._sync_layer)
        if focus:
            self.desktop.focus_on_expand()
        if not focus or self.page_stack.get_visible_child_name() == "settings":
            return
        if self.page_stack.get_visible_child_name() == "history":
            page = self.history_page
            (
                page.viewer
                if page.stack.get_visible_child_name() == "detail"
                else page.search_entry
            ).grab_focus()
            return
        self._focus_editor()

    def collapse(self) -> None:
        """Hide the overlay to its idle tab without changing the draft."""
        if self.dropdown_open:
            return
        self._flush_drafts()
        self._cancel_collapse()
        self.expanded = False
        self.desktop.set_keyboard_interactivity(False)
        if not self.desktop.selection.capabilities.edge_overlay:
            self.hide()
            return
        # Lower before sliding away so the collapsing note tucks behind panels.
        self._sync_layer()
        self._animate_to(self.idle_margin())

    def force_open(self) -> None:
        """Open the overlay and retain it until toggled closed."""
        self.state.forced_open = True
        self.desktop.set_keyboard_interactivity(True)
        self.expand(focus=True)
        self.present()

    def force_close(self) -> None:
        """Clear forced-open mode and collapse when the pointer is outside."""
        self.state.forced_open = False
        if not self.pointer_inside or not self.desktop.selection.capabilities.edge_overlay:
            self.collapse()

    def toggle(self) -> None:
        """Toggle the forced-open state for IPC commands."""
        if self.state.forced_open:
            self.force_close()
        else:
            self.force_open()

    def _on_key(self, _widget: Any, event: Any) -> bool:
        """Handle shortcuts directly when GTK does not activate an accelerator."""
        key = event.keyval
        control = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(event.state & Gdk.ModifierType.SHIFT_MASK)
        if self.state.mode == Mode.DISCARD_CONFIRM:
            if key in (Gdk.KEY_y, Gdk.KEY_Y):
                self._resolve_discard(True)
            elif key in (Gdk.KEY_n, Gdk.KEY_N, Gdk.KEY_Escape):
                self._resolve_discard(False)
            return True
        if control and key in (Gdk.KEY_t, Gdk.KEY_T):
            self._new_draft()
            return True
        if control and key in (Gdk.KEY_w, Gdk.KEY_W):
            self._close_draft()
            return True
        if control and key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            self._cycle_draft(-1 if shift else 1)
            return True
        if control and key in (Gdk.KEY_s, Gdk.KEY_S):
            self._toggle_settings()
            return True
        if control and key in (Gdk.KEY_p, Gdk.KEY_P):
            self._toggle_preview()
            return True
        if control and key in (Gdk.KEY_h, Gdk.KEY_H):
            self._toggle_history()
            return True
        if control and shift and key in (Gdk.KEY_f, Gdk.KEY_F):
            self._open_search_mode()
            return True
        if control and shift and key in (Gdk.KEY_d, Gdk.KEY_D):
            self._open_date_menu()
            return True
        if control and shift and key in (Gdk.KEY_a, Gdk.KEY_A):
            self._toggle_append_mode()
            return True
        if control and key in (Gdk.KEY_d, Gdk.KEY_D):
            self._toggle_date_mode()
            return True
        if control and key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if self.page_stack.get_visible_child_name() == "note":
                self.commit_note()
                return True
        if control and key in (Gdk.KEY_1, Gdk.KEY_KP_1):
            if self._body_has_focus():
                self._insert_heading_marker()
                return True
        if control and key in (Gdk.KEY_b, Gdk.KEY_B):
            self._wrap_if_editing("**")
            return self._body_has_focus()
        if control and key in (Gdk.KEY_i, Gdk.KEY_I):
            self._wrap_if_editing("*")
            return self._body_has_focus()
        if control and key in (Gdk.KEY_u, Gdk.KEY_U):
            self._wrap_if_editing("<u>", "</u>")
            return self._body_has_focus()
        if key == Gdk.KEY_Escape:
            if self.page_stack.get_visible_child_name() == "settings":
                self._show_note_page()
                return True
            if self.page_stack.get_visible_child_name() == "history":
                if not self.history_page.go_back():
                    self._show_note_page()
                return True
            self._open_discard_prompt()
            return True
        return False

    def _install_accelerators(self) -> None:
        """Register Ctrl shortcuts before focused GTK inputs process key events."""
        self.accel_group = Gtk.AccelGroup()
        self.add_accel_group(self.accel_group)
        control = Gdk.ModifierType.CONTROL_MASK
        shift = Gdk.ModifierType.SHIFT_MASK
        bindings: tuple[tuple[int, Gdk.ModifierType, Any], ...] = (
            (Gdk.KEY_t, control, self._new_draft),
            (Gdk.KEY_w, control, self._close_draft),
            (Gdk.KEY_s, control, self._toggle_settings),
            (Gdk.KEY_p, control, self._toggle_preview),
            (Gdk.KEY_h, control, self._toggle_history),
            (Gdk.KEY_F, control | shift, self._open_search_mode),
            (Gdk.KEY_D, control | shift, self._open_date_menu),
            (Gdk.KEY_A, control | shift, self._toggle_append_mode),
            (Gdk.KEY_d, control, self._toggle_date_mode),
            (Gdk.KEY_Return, control, self.commit_note),
            (Gdk.KEY_KP_Enter, control, self.commit_note),
            (Gdk.KEY_1, control, self._insert_heading_if_editing),
            (Gdk.KEY_b, control, lambda: self._wrap_if_editing("**")),
            (Gdk.KEY_i, control, lambda: self._wrap_if_editing("*")),
            (Gdk.KEY_u, control, lambda: self._wrap_if_editing("<u>", "</u>")),
        )
        for keyval, modifiers, callback in bindings:
            self.accel_group.connect(
                keyval,
                modifiers,
                Gtk.AccelFlags.VISIBLE,
                self._accelerator_callback(callback),
            )

    def _accelerator_callback(self, callback: Any) -> Any:
        """Adapt a no-argument action to the GTK accelerator closure signature."""

        def activate(*_args: Any) -> bool:
            if self.state.mode != Mode.DISCARD_CONFIRM:
                callback()
            return True

        return activate

    def _open_date_menu(self) -> None:
        """Focus and open the date selection menu."""
        if self.page_stack.get_visible_child_name() != "note":
            return
        self.date_mode_combo.grab_focus()
        self.date_mode_combo.popup()

    def _toggle_append_mode(self) -> None:
        """Toggle append mode from its keyboard shortcut."""
        if self.page_stack.get_visible_child_name() != "note":
            return
        self._set_append_mode(not self.append_mode_check.get_active())

    def _toggle_date_mode(self) -> None:
        """Toggle between today's date and no date."""
        if self.page_stack.get_visible_child_name() != "note":
            return
        set_no_date = self.date_mode_combo.get_active_id() != "none"
        self.date_mode_combo.set_active_id("none" if set_no_date else "date")
        if not set_no_date and self.date_entry.get_text().strip().casefold() == "none":
            self.date_entry.set_text("today")

    def _body_has_focus(self) -> bool:
        """Return whether body-formatting shortcuts have a valid target."""
        return (
            self.page_stack.get_visible_child_name() == "note"
            and self.get_focus() == self.content_view
        )

    def _wrap_if_editing(self, prefix: str, suffix: str | None = None) -> None:
        """Apply Markdown delimiters only while the note body has focus."""
        if self._body_has_focus():
            self._wrap_selection(prefix, suffix)

    def _insert_heading_if_editing(self) -> None:
        """Insert a heading marker only while the note body has focus."""
        if self._body_has_focus():
            self._insert_heading_marker()

    def _open_search_mode(self) -> None:
        """Show a Markdown-only picker for selecting an existing vault note."""
        if self.page_stack.get_visible_child_name() != "note":
            return
        vault = Path(self.config["default_vault_path"]).expanduser()
        dialog = Gtk.FileChooserDialog(
            title="Search Markdown notes",
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
            buttons=(
                "Cancel",
                Gtk.ResponseType.CANCEL,
                "Select",
                Gtk.ResponseType.ACCEPT,
            ),
        )
        dialog.set_modal(True)
        if vault.is_dir():
            dialog.set_current_folder(str(vault))
        file_filter = Gtk.FileFilter()
        file_filter.set_name("Markdown notes (*.md)")
        file_filter.add_pattern("*.md")
        file_filter.add_pattern("*.MD")
        dialog.add_filter(file_filter)
        self._on_chooser_changed(True)

        def response(chooser: Gtk.FileChooserDialog, result: int) -> None:
            """Use the selected vault note as the append destination."""
            filename = (
                chooser.get_filename() if result == Gtk.ResponseType.ACCEPT else None
            )
            if filename:
                selected = Path(filename)
                try:
                    title = selected.relative_to(vault).as_posix()
                except ValueError:
                    title = str(selected)
                self.title_entry.set_text(title)
                self._set_append_mode(True)
                self.state.begin_content()
                self.preview_button.set_active(False)
                self.content_view.grab_focus()
            chooser.destroy()
            self._on_chooser_changed(False)

        dialog.connect("response", response)
        self.active_search_dialog = dialog
        dialog.show_all()

    def _wrap_selection(self, prefix: str, suffix: str | None = None) -> None:
        """Wrap selected Markdown body text or place the cursor between markers."""
        closing = suffix if suffix is not None else prefix
        selection = self.content_buffer.get_selection_bounds()
        if selection:
            start, end = selection
            selected = self.content_buffer.get_text(start, end, True)
            self.content_buffer.delete(start, end)
            self.content_buffer.insert(start, f"{prefix}{selected}{closing}")
            self.content_buffer.place_cursor(start)
            return
        self.content_buffer.insert_at_cursor(f"{prefix}{closing}")
        cursor = self.content_buffer.get_iter_at_mark(self.content_buffer.get_insert())
        cursor.backward_chars(len(closing))
        self.content_buffer.place_cursor(cursor)

    def _insert_heading_marker(self) -> None:
        """Prefix the current body line with a level-one Markdown heading."""
        cursor = self.content_buffer.get_iter_at_mark(self.content_buffer.get_insert())
        line_start = cursor.copy()
        line_start.set_line_offset(0)
        line_end = line_start.copy()
        line_end.forward_to_line_end()
        line = self.content_buffer.get_text(line_start, line_end, True)
        if not line.startswith("# "):
            self.content_buffer.insert(line_start, "# ")

    def _open_discard_prompt(self, *, close_tab: bool = False) -> None:
        """Escape retains the existing hide behavior on a single empty editor."""
        if not self.state.ask_discard():
            if close_tab:
                index = self.state.active_index
                self.state.close_draft()
                self._after_draft_closed(index, hide=False)
            else:
                self.force_close()
            return
        self._confirm_action("Discard this draft?", "Discard")

    def _confirm_action(self, question: str, action: str) -> None:
        self.state.mode = Mode.DISCARD_CONFIRM
        self.discard_prompt_label.set_text(question)
        self.discard_yes.set_label(action)
        self.editor_box.set_sensitive(False)
        self.submission_box.hide()
        self.dialog_box.show_all()
        self.discard_no.grab_focus()

    def _resolve_discard(self, discard: bool) -> None:
        """Confirm only the active tab's removal. Quit retains the entire session."""
        if self.state.mode != Mode.DISCARD_CONFIRM:
            return
        quitting = self._quit_pending
        self._quit_pending = False
        self.dialog_box.hide()
        self.submission_box.show()
        self.editor_box.set_sensitive(True)
        self.state.cancel_discard()
        if discard and quitting:
            if self._flush_drafts():
                Gtk.main_quit()
            else:
                self._focus_editor()
        elif discard:
            index = self.state.active_index
            self.state.confirm_discard()
            self._after_draft_closed(index, hide=self.draft_tabs.get_n_pages() == 1)
        else:
            self._focus_editor()

    def _request_quit(self) -> None:
        """Keep all open drafts on normal exit, including inactive tabs."""
        if self.state.mode == Mode.DISCARD_CONFIRM:
            return
        if not any(draft.has_edits() for draft in self.state.drafts):
            if self._flush_drafts():
                Gtk.main_quit()
            return
        self._quit_pending = True
        self._show_note_page()
        self.force_open()
        self._confirm_action("Keep drafts and quit?", "Quit")

    def commit_note(self) -> None:
        """Persist the current draft and clear it only after success."""
        if self.page_stack.get_visible_child_name() != "note" or self.state.mode == Mode.DISCARD_CONFIRM:
            return
        self._sync_draft()
        index = self.state.active_index
        try:
            destination = note_service.submit(self.config, self.state)
        except (OSError, ValueError, KeyError) as exc:
            self._show_status(f"Save failed: {exc}")
            print(f"[cornernote] save failed: {exc}", file=sys.stderr)
            return
        if destination is None:
            self._show_status("Nothing to save.")
            return
        print(f"[cornernote] saved {destination}")
        self._after_draft_closed(index, hide=self.draft_tabs.get_n_pages() == 1)

    def _show_status(self, message: str) -> None:
        """Show an inline save result in the note footer."""
        self.status_label.set_text(message)
        self.status_label.show()

    def _on_delete(self, *_args: Any) -> bool:
        """Hide the persistent overlay instead of terminating the daemon."""
        self.state.forced_open = False
        if self.state.mode == Mode.DISCARD_CONFIRM:
            self._resolve_discard(False)
        self.dropdown_open = False
        self.collapse()
        return True

    def _on_destroy(self, *_args: Any) -> None:
        """Release frontend timers and host subscriptions with the window."""
        self._flush_drafts()
        self._cancel_collapse()
        self._stop_animation()
        for attribute in ("theme_refresh_source", "resume_source", "_clock_source"):
            source = getattr(self, attribute, None)
            if source is not None:
                GLib.source_remove(source)
                setattr(self, attribute, None)
        if self.sleep_monitor is not None:
            self.sleep_monitor.close()
            self.sleep_monitor = None
        for monitor in self.theme_monitors:
            monitor.cancel()
        self.theme_monitors.clear()
        for display, handler in self.display_handlers:
            display.disconnect(handler)
        self.display_handlers.clear()


def main() -> int:
    """Start the GTK daemon and run its event loop."""
    if GLib.get_prgname() != "cornernote":
        GLib.set_prgname("cornernote")
    if GLib.get_application_name() != "CornerNote":
        GLib.set_application_name("CornerNote")
    if not Gtk.init_check()[0]:
        print("[cornernote] No graphical display is available", file=sys.stderr)
        return 1
    try:
        with ExitStack() as resources:
            config_file = Path(os.environ.get("CORNERNOTE_CONFIG", CONFIG_PATH))
            config = load_config(config_file)
            window = CornerNote(config, config_path=config_file)
            resources.callback(window.destroy)
            print(
                f"[cornernote] desktop backend: {window.desktop.selection.name}: "
                f"{window.desktop.selection.reason}", file=sys.stderr
            )
            window.watch_suspend_resume()
            socket_server = start_server(
                config["socket_path"], window.toggle, on_show=window.force_open,
            )
            resources.callback(socket_server.close)
            shutdown_signals = install_shutdown_signals(Gtk.main_quit)
            resources.callback(shutdown_signals.close)
            Gtk.main()
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"[cornernote] startup failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
