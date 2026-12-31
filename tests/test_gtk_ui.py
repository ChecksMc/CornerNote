"""GTK allocation regressions; opt in with CORNERNOTE_GTK_TESTS=1 on a test display."""

import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import DEFAULT, Mock, patch

from gtk_backend import fake_layer_shell

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@unittest.skipUnless(os.environ.get("CORNERNOTE_GTK_TESTS") == "1",
                     "requires an isolated GTK test display")
class GtkUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import main
        import style
        if not main.Gtk.init_check()[0]:
            raise unittest.SkipTest("GTK display unavailable")
        cls.app = main
        cls.style = style

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(os.environ, {
            "XDG_STATE_HOME": str(Path(self.temp.name) / "state"),
            "LOCALAPPDATA": str(Path(self.temp.name) / "local"),
            "CORNERNOTE_CONFIG": str(Path(self.temp.name) / "config.json")})
        self.env.start()
        self.addCleanup(self.env.stop)
        # Broadway exercises GTK's actual size negotiation without requiring a
        # layer-shell compositor or touching the running CornerNote instance.
        self.layer_shell = fake_layer_shell()
        layer = patch.multiple(self.layer_shell, **dict.fromkeys((
            "init_for_window", "set_namespace", "set_layer", "set_monitor",
            "set_anchor", "set_margin", "set_exclusive_zone",
            "set_keyboard_interactivity"), DEFAULT))
        self.layer_mocks = layer.start()
        self.addCleanup(layer.stop)
        from desktop import LayerShellBackend
        factory = patch.object(self.app, "create_backend", side_effect=lambda window, config:
                               LayerShellBackend(window, config, self.layer_shell))
        factory.start()
        self.addCleanup(factory.stop)
        self.window = None
        self.addCleanup(self.close_window)

    def close_window(self):
        if self.window is not None:
            self.window.destroy()
            self.settle()

    def settle(self):
        deadline = time.monotonic() + 0.15
        while time.monotonic() < deadline:
            while self.app.Gtk.events_pending():
                self.app.Gtk.main_iteration_do(False)
            time.sleep(0.005)

    def make_window(self, *, backend_factory=None, config_path=None, autostart_manager=None, **settings):
        config = dict(self.style.DEFAULTS,
                      default_vault_path=self.temp.name,
                      theme_source="fallback")
        config.update(settings)
        self.window = self.app.CornerNote(
            config, backend_factory=backend_factory, config_path=config_path,
            autostart_manager=autostart_manager,
        )
        self.settle()
        return self.window

    def test_layer_surface_reserves_no_space_and_starts_below_panels(self):
        self.make_window()
        self.layer_mocks["set_layer"].assert_called_once_with(
            self.window, self.layer_shell.Layer.BOTTOM
        )
        self.layer_mocks["set_exclusive_zone"].assert_called_once_with(
            self.window, 0
        )

    def test_auto_stacking_raises_above_panels_only_while_open(self):
        window = self.make_window(layer="auto")
        layers = self.layer_shell.Layer
        set_layer = self.layer_mocks["set_layer"]
        # Finish animations immediately; margins are not under test here.
        with patch.object(window, "_animate_to",
                          side_effect=lambda _target, on_done=None:
                          on_done and on_done()):
            set_layer.reset_mock()
            window.expand()
            set_layer.assert_called_once_with(window, layers.OVERLAY)
            set_layer.reset_mock()
            window.collapse()
            set_layer.assert_called_once_with(window, layers.BOTTOM)

    def test_fixed_stacking_modes_do_not_change_on_expand(self):
        layers = self.layer_shell.Layer
        for mode, layer in (("overlay", layers.OVERLAY), ("bottom", layers.BOTTOM)):
            with self.subTest(layer=mode):
                window = self.make_window(layer=mode)
                set_layer = self.layer_mocks["set_layer"]
                set_layer.assert_called_once_with(window, layer)
                with patch.object(window, "_animate_to",
                                  side_effect=lambda _target, on_done=None:
                                  on_done and on_done()):
                    window.expand()
                    window.collapse()
                set_layer.assert_called_once_with(window, layer)
                self.close_window()
                self.window = None
                set_layer.reset_mock()

    def wait_for(self, predicate):
        deadline = time.monotonic() + 4
        while not predicate() and time.monotonic() < deadline:
            self.settle()
        self.assertTrue(predicate(), "GTK background operation did not complete")

    def test_managed_fallback_toggles_and_closes_without_losing_draft(self):
        from desktop import WindowBackend
        window = self.make_window(backend_factory=WindowBackend)
        self.assertFalse(window.get_visible())
        self.assertTrue(window.get_decorated())
        window.title_entry.set_text("Keep this title")
        window.content_buffer.set_text("Keep **this draft**")
        draft = replace(window.state.draft)
        window.toggle()
        self.settle()
        self.assertTrue(window.get_visible())
        window._on_leave(window, SimpleNamespace(detail=self.app.Gdk.NotifyType.NONLINEAR))
        window._schedule_collapse()
        self.assertIsNone(window.collapse_source)
        self.assertIsNone(window.animation_source)
        self.assertTrue(window.get_visible())
        window.pointer_inside = True
        window.toggle()
        self.assertFalse(window.get_visible())
        window.toggle()
        self.assertTrue(window._on_delete())
        self.assertFalse(window.get_visible())
        self.assertFalse(window.state.forced_open)
        self.assertEqual(window.state.draft, draft)

    def test_gnome_and_windows_windows_show_repeatedly_without_hiding_draft(self):
        from desktop import GnomeBackend, WindowsBackend
        for factory in (GnomeBackend, WindowsBackend):
            with self.subTest(backend=factory.__name__):
                window = self.make_window(backend_factory=factory)
                window.title_entry.set_text("Managed desktop draft")
                self.assertTrue(window.get_decorated())
                window.force_open()
                window.force_open()
                self.assertTrue(window.get_visible())
                self.assertTrue(window.state.forced_open)
                window._on_delete()
                self.assertFalse(window.get_visible())
                self.assertEqual(window.state.draft.title, "Managed desktop draft")
                self.close_window()
                self.window = None

    def test_managed_quit_confirms_and_keeps_draft_for_recovery(self):
        from desktop import GnomeBackend
        window = self.make_window(backend_factory=GnomeBackend)
        window.title_entry.set_text("Keep this until confirmed")
        draft = replace(window.state.draft)
        with patch.object(self.app.Gtk, "main_quit") as quit_app:
            window._request_quit()
            self.assertTrue(window.get_visible())
            self.assertIn("and quit", window.discard_prompt_label.get_text())
            quit_app.assert_not_called()
            window._resolve_discard(False)
            self.assertEqual(window.state.draft, draft)
            quit_app.assert_not_called()
            window._request_quit()
            window._on_delete()
            self.assertFalse(window._quit_pending)
            self.assertEqual(window.state.draft, draft)
            quit_app.assert_not_called()
            window._request_quit()
            window._resolve_discard(True)
            quit_app.assert_called_once_with()
            self.assertEqual(window.state.draft, draft)
            self.close_window()
            restored = self.make_window(backend_factory=GnomeBackend)
            self.assertEqual(restored.state.draft, draft)

    def test_tab_switches_keep_markdown_options_selection_and_preview_independent(self):
        (Path(self.temp.name) / "Work").mkdir()
        window = self.make_window()
        window.title_entry.set_text("Project.md")
        window.content_buffer.set_text("**Review**")
        window.content_buffer.select_range(*window.content_buffer.get_bounds())
        window.date_mode_combo.set_active_id("none")
        window.folder_combo.set_active(1)
        window._toggle_preview()
        first = replace(window.state.draft)
        control = self.app.Gdk.ModifierType.CONTROL_MASK
        activate = self.app.Gtk.accel_groups_activate
        self.assertTrue(activate(window, self.app.Gdk.KEY_t, control))
        self.assertEqual(window.draft_tabs.get_n_pages(), 2)
        self.assertEqual(window.title_entry.get_text(), "")
        self.assertFalse(window.preview_button.get_active())
        self.assertFalse(window.append_mode_check.get_active())
        self.assertTrue(window.date_entry.get_sensitive())
        self.assertEqual(window.folder_combo.get_active(), 0)
        window.title_entry.set_text("Second")
        window.content_buffer.set_text("Other body")
        window.date_entry.set_text("tomorrow")
        second = replace(window.state.draft)
        event = SimpleNamespace(keyval=self.app.Gdk.KEY_Tab, state=control)
        self.assertTrue(window._on_key(window, event))
        self.assertEqual(window.state.draft, first)
        self.assertTrue(window.preview_button.get_active())
        self.assertTrue(window.append_mode_check.get_active())
        self.assertFalse(window.date_entry.get_sensitive())
        self.assertEqual(window.folder_combo.get_active_text(), "Work")
        self.assertTrue(window.content_buffer.get_has_selection())
        window._toggle_history()
        window._toggle_history()
        window._toggle_settings()
        window._toggle_settings()
        self.assertEqual(window.state.draft, first)
        window.draft_tabs.set_current_page(1)
        self.assertEqual(window.state.draft, second)
        self.assertEqual(window.date_entry.get_text(), "tomorrow")
        self.assertFalse(window.append_mode_check.get_active())
        self.assertEqual(window.title_entry.get_text(), "Second")

    def test_autosave_without_hiding_restores_the_selected_draft_after_restart(self):
        window = self.make_window()
        window.title_entry.set_text("Unsubmitted")
        window._new_draft()
        window.content_buffer.set_text("β\n*Markdown*")
        window.date_entry.set_text("tomorrow")
        window.append_mode_check.set_active(True)
        self.wait_for(lambda: window._autosave_source is None)
        recovered = self.app.load_drafts(window.draft_path)
        self.assertEqual(recovered.active_index, 1)
        self.assertEqual(recovered.drafts, window.state.drafts)
        self.assertEqual(list(Path(self.temp.name).glob("*.md")), [])
        self.close_window()
        window = self.make_window()
        self.assertEqual(window.draft_tabs.get_current_page(), 1)
        self.assertEqual(window.content_buffer.get_text(*window.content_buffer.get_bounds(), True),
                         "β\n*Markdown*")
        self.assertTrue(window.append_mode_check.get_active())
        window._cycle_draft(-1)
        self.assertEqual(window.title_entry.get_text(), "Unsubmitted")

    def test_confirm_or_cancel_discard_affects_only_the_selected_draft(self):
        window = self.make_window()
        window.title_entry.set_text("Keep")
        window._new_draft()
        window.content_buffer.set_text("Discard me")
        window._close_draft()
        self.assertTrue(window.dialog_box.get_visible())
        self.assertFalse(window.editor_box.get_sensitive())
        window._new_draft()
        window.commit_note()
        self.assertEqual(len(window.state.drafts), 2)
        window._resolve_discard(False)
        self.assertEqual(window.state.draft.content, "Discard me")
        window._close_draft()
        window._resolve_discard(True)
        self.assertEqual(window.title_entry.get_text(), "Keep")
        self.assertEqual(len(self.app.load_drafts(window.draft_path).drafts), 1)
        window._close_draft()
        window._resolve_discard(True)
        self.assertFalse(window.draft_path.exists())
        self.assertEqual(window.draft_tabs.get_n_pages(), 1)
        self.assertEqual(window.title_entry.get_text(), "")

    def test_submit_removes_only_successful_tab_from_recovery(self):
        window = self.make_window()
        window.title_entry.set_text("Submit me")
        window._new_draft()
        window.title_entry.set_text("Keep")
        window._cycle_draft(-1)
        with patch.object(self.app.note_service, "write_note", side_effect=OSError("offline")):
            window.commit_note()
        self.assertEqual(len(window.state.drafts), 2)
        self.assertEqual(window.title_entry.get_text(), "Submit me")
        window.commit_note()
        self.assertEqual(window.title_entry.get_text(), "Keep")
        recovered = self.app.load_drafts(window.draft_path)
        self.assertEqual([draft.title for draft in recovered.drafts], ["Keep"])
        self.assertNotIn("Keep", (Path(self.temp.name) / "QuickNotes.md").read_text())

    def test_recovery_failure_keeps_draft_and_prevents_unsafe_quit(self):
        from desktop import GnomeBackend
        window = self.make_window(backend_factory=GnomeBackend)
        window.title_entry.set_text("Still editing")
        with patch.object(self.app, "save_drafts", side_effect=OSError("full")), \
                patch.object(self.app.Gtk, "main_quit") as quit_app:
            window._request_quit()
            window._resolve_discard(True)
            quit_app.assert_not_called()
            self.assertIn("not autosaved", window.status_label.get_text())
            self.assertEqual(window.state.draft.title, "Still editing")
        self.assertTrue(window._flush_drafts())
        self.assertEqual(self.app.load_drafts(window.draft_path).draft.title, "Still editing")

    def test_broken_snapshot_is_preserved_and_shows_how_to_find_it(self):
        path = self.app.recovery_path(Path(self.temp.name) / "config.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"drafts": [', encoding="utf-8")
        window = self.make_window()
        self.assertIn("Recovery unavailable", window.status_label.get_text())
        self.assertIn(str(path), window.status_label.get_tooltip_text())
        window.title_entry.set_text("New text")
        self.assertFalse(window._flush_drafts())
        self.assertEqual(path.read_text(encoding="utf-8"), '{"drafts": [')
        self.assertEqual(window.state.draft.title, "New text")
        path.rename(path.with_suffix(".backup"))
        self.assertTrue(window._flush_drafts())
        self.assertEqual(self.app.load_drafts(path).draft.title, "New text")

    def test_draft_with_missing_folder_cannot_silently_save_to_root(self):
        folder = Path(self.temp.name) / "Work"
        folder.mkdir()
        window = self.make_window()
        window.title_entry.set_text("Needs its original folder")
        window.folder_combo.set_active(1)
        window._new_draft()
        self.close_window()
        folder.rmdir()
        window = self.make_window()
        window.draft_tabs.set_current_page(0)
        self.assertEqual(window.folder_combo.get_active_text(), "Work")
        window.commit_note()
        self.assertIn("Save failed", window.status_label.get_text())
        self.assertEqual(window.state.draft.folder, "Work")
        self.assertFalse((Path(self.temp.name) / "QuickNotes.md").exists())

    def test_empty_tab_closes_immediately_and_option_only_tab_asks_first(self):
        window = self.make_window()
        window.title_entry.set_text("Keep")
        window._new_draft()
        window._close_draft()
        self.assertFalse(window.dialog_box.get_visible())
        self.assertEqual(window.title_entry.get_text(), "Keep")
        window._new_draft()
        window.date_entry.set_text("tomorrow")
        window._close_draft()
        self.assertTrue(window.dialog_box.get_visible())
        window._resolve_discard(False)
        self.assertEqual(window.date_entry.get_text(), "tomorrow")
        window._resolve_discard(True)
        self.assertEqual(window.date_entry.get_text(), "tomorrow")

    def test_many_tabs_keep_current_label_and_submit_visible_at_default_size(self):
        window = self.make_window()
        window.force_open()
        for index in range(10):
            if index:
                window._new_draft()
            window.title_entry.set_text(f"Long project title that needs ellipsizing {index}")
        self.settle()
        page = window.draft_tabs.get_nth_page(9)
        label = window.draft_tabs.get_tab_label(page)
        self.assertTrue(label.get_mapped())
        self.assertGreater(label.get_allocated_width(), 40)
        self.assertEqual(window.draft_tabs.get_current_page(), 9)
        self.assertEqual(tuple(window.get_size()), (380, 340))
        _, top = window.save_button.translate_coordinates(window, 0, 0)
        self.assertLessEqual(top + window.save_button.get_allocated_height(), 340)
        window._close_draft()
        self.settle()
        _, top = window.dialog_box.translate_coordinates(window, 0, 0)
        self.assertLessEqual(top + window.dialog_box.get_allocated_height(), 340)

    def test_empty_managed_window_quits_without_discard_prompt(self):
        from desktop import WindowsBackend
        window = self.make_window(backend_factory=WindowsBackend)
        with patch.object(self.app.Gtk, "main_quit") as quit_app:
            window._request_quit()
            quit_app.assert_called_once_with()
        self.assertFalse(window.dialog_box.get_visible())

    def test_managed_fallback_preserves_visibility_across_resume(self):
        from desktop import WindowBackend
        window = self.make_window(backend_factory=WindowBackend)
        window.title_entry.set_text("Survive sleep")
        for visible in (False, True, False):
            if visible:
                window.force_open()
            else:
                window.force_close()
            window._on_sleep_changed(True)
            window._restore_after_resume()
            self.assertEqual(window.get_visible(), visible)
            self.assertEqual(window.state.draft.title, "Survive sleep")

    def test_managed_settings_preserve_unavailable_overlay_preferences(self):
        from desktop import WindowBackend
        window = self.make_window(
            backend_factory=WindowBackend, monitor="primary", layer="overlay",
            offset_y=-999, offset_x=123, idle_fraction=0.037,
        )
        window._show_settings()
        page = window.settings_page
        for key in ("monitor", "position_horizontal", "position_vertical", "offset_x",
                    "offset_y", "layer", "idle_percent", "anim_ms", "collapse_delay_ms"):
            self.assertFalse(page.fields[key].get_sensitive(), key)
        self.assertTrue(page.fields["width"].get_sensitive())
        updated = page.read_config(window.config)
        for key in page.unavailable_settings:
            self.assertEqual(updated[key], window.config[key], key)

    def test_x11_frontend_animates_and_preserves_draft(self):
        from desktop import X11Backend
        window = self.make_window(backend_factory=X11Backend, layer="auto", anim_ms=1)
        window.title_entry.set_text("X11 draft")
        with patch.object(window, "move") as move, \
                patch.object(window, "set_keep_above") as above, \
                patch.object(window, "set_keep_below") as below:
            window.force_open()
            self.wait_for(lambda: window.animation_source is None)
            move.assert_called_with(window.desktop.x, window.desktop.open_position)
            above.assert_called_with(True)
            below.assert_called_with(False)
            window.pointer_inside = False
            window.force_close()
            self.wait_for(lambda: window.animation_source is None)
            move.assert_called_with(window.desktop.x, window.desktop.idle_position)
            above.assert_called_with(False)
            below.assert_called_with(True)
        self.assertEqual(window.state.draft.title, "X11 draft")

    def test_editor_accepts_an_injected_host_with_an_unknown_backend_name(self):
        from desktop import WindowBackend
        from desktop_contract import BackendSelection, Capabilities

        class FutureHost(WindowBackend):
            def __init__(self, window, config):
                super().__init__(window, config)
                self.selection = BackendSelection(
                    "future-native-host", Capabilities(False, False, False, False),
                    "Window management supplied by another host integration.",
                )

        window = self.make_window(backend_factory=FutureHost)
        window.title_entry.set_text("Portable draft")
        with patch.object(window.desktop, "focus_on_expand") as focus:
            window.toggle()
            focus.assert_called_once_with()
        self.assertTrue(window.get_visible())
        window.toggle()
        self.assertFalse(window.get_visible())
        self.assertEqual(window.state.draft.title, "Portable draft")

    def test_window_owns_sleep_subscription_and_releases_it_on_destroy(self):
        window = self.make_window()
        first, second = Mock(), Mock()
        factory = Mock(side_effect=[first, second])
        window.watch_suspend_resume(factory)
        window.watch_suspend_resume(factory)
        first.close.assert_called_once_with()
        second.close.assert_not_called()
        factory.assert_called_with(window._on_sleep_changed)
        window.destroy()
        self.window = None
        second.close.assert_called_once_with()
        self.assertIsNone(window.sleep_monitor)
        self.assertIsNone(window._clock_source)
        self.assertEqual(window.theme_monitors, [])
        self.assertEqual(window.display_handlers, [])

    def test_injected_config_destination_is_used_when_saving_settings(self):
        destination = Path(self.temp.name) / "another-host" / "settings.json"
        window = self.make_window(config_path=destination)
        window._show_settings()
        self.assertTrue(window._save_settings())
        self.assertEqual(window.config_path, destination)
        self.assertTrue(destination.is_file())
        self.assertFalse((Path(self.temp.name) / "config.json").exists())

    def test_startup_changes_apply_without_touching_the_current_draft(self):
        manager = Mock()
        manager.get_status.return_value = SimpleNamespace(enabled=True, available=True, detail="Start at login is enabled.")
        manager.set_enabled.return_value = SimpleNamespace(enabled=False, available=True, detail="Start at login is disabled.")
        window = self.make_window(autostart_manager=manager)
        window.title_entry.set_text("Keep running")
        window.content_buffer.set_text("Do not discard this draft")
        draft = replace(window.state.draft)
        window.force_open()
        window._show_settings()
        manager.get_status.assert_not_called()
        window.settings_page.startup_expander.set_expanded(True)
        panel = window.settings_page.startup_panel
        self.wait_for(lambda: not panel.busy)
        self.assertTrue(panel.enabled.get_active())
        panel.enabled.set_active(False)
        panel.apply_button.clicked()
        self.wait_for(lambda: not panel.busy)
        manager.set_enabled.assert_called_once_with(False)
        self.assertIs(window.config["autostart"], False)
        self.assertIs(self.style.load_config(window.config_path)["autostart"], False)
        self.assertEqual(window.state.draft, draft)
        self.assertTrue(window.get_visible())

    def test_failed_startup_change_does_not_save_a_false_preference(self):
        manager = Mock()
        manager.get_status.return_value = SimpleNamespace(enabled=True, available=True, detail="Enabled")
        manager.set_enabled.side_effect = RuntimeError("Startup permission denied")
        window = self.make_window(autostart_manager=manager)
        panel = window.settings_page.startup_panel
        panel.refresh()
        self.wait_for(lambda: not panel.busy)
        panel.enabled.set_active(False)
        panel.apply()
        self.wait_for(lambda: not panel.busy)
        self.assertIn("permission denied", panel.status.get_text())
        self.assertTrue(panel.enabled.get_active())
        self.assertIsNone(window.config["autostart"])
        self.assertFalse(window.config_path.exists())

    def test_daemon_releases_resources_on_loop_exit_and_partial_startup(self):
        # Exercise the composition root without opening a daemon or its socket.
        for fail_signals in (False, True):
            with self.subTest(fail_signals=fail_signals):
                calls = Mock()
                window, server, signals = calls.window, calls.server, calls.signals
                with patch.object(self.app, "load_config", return_value={"socket_path": "test"}), \
                        patch.object(self.app, "CornerNote", return_value=window), \
                        patch.object(self.app, "start_server", return_value=server), \
                        patch.object(self.app, "install_shutdown_signals", return_value=signals,
                                     side_effect=OSError("signal setup") if fail_signals else None), \
                        patch.object(self.app.Gtk, "main") as main_loop:
                    self.assertEqual(self.app.main(), 1 if fail_signals else 0)
                window.destroy.assert_called_once_with()
                server.close.assert_called_once_with()
                if fail_signals:
                    signals.close.assert_not_called()
                    main_loop.assert_not_called()
                else:
                    signals.close.assert_called_once_with()
                    main_loop.assert_called_once_with()
                    self.assertLess(calls.mock_calls.index(unittest.mock.call.signals.close()),
                                    calls.mock_calls.index(unittest.mock.call.server.close()))

    def test_configured_size_is_independent_of_font_and_page(self):
        for size, width, height in ((8, 380, 340), (28, 380, 340), (28, 240, 180)):
            with self.subTest(font_size=size, width=width, height=height):
                window = self.make_window(font_size=size, width=width, height=height)
                self.assertEqual(tuple(window.get_size()), (width, height))
                window._show_settings()
                window.settings_page.appearance_expander.set_expanded(True)
                self.settle()
                self.assertEqual(tuple(window.get_size()), (width, height))
                window._show_note_page()
                self.settle()
                self.assertEqual(tuple(window.get_size()), (width, height))
                saved = Path(self.temp.name) / "sizing.md"
                saved.write_text("# Saved heading\n**Saved body**")
                window._toggle_history()
                self.wait_for(lambda: not window.history_page.loading)
                self.assertEqual(tuple(window.get_size()), (width, height))
                page = window.history_page
                page.list_box.emit("row-activated", page.list_box.get_children()[0])
                self.wait_for(lambda: not page.reading)
                self.assertEqual(tuple(window.get_size()), (width, height))
                self.close_window()
                self.window = None

    def test_style_changes_restore_size_without_restarting(self):
        window = self.make_window()
        window.resize(700, 600)
        self.settle()
        for font_size in (28, 8, 11):
            window._apply_style_config(dict(window.config, font_size=font_size))
            self.settle()
            self.assertEqual(tuple(window.get_size()), (380, 340))
        window._show_settings()
        window.settings_page.fields["width"].set_value(260)
        window.settings_page.fields["height"].set_value(200)
        self.assertTrue(window._save_settings())
        self.settle()
        self.assertEqual(tuple(window.get_size()), (260, 200))
        self.assertEqual(window.idle_margin(), -192)
        window._apply_style_config(dict(window.config, font_size=28))
        self.settle()
        self.assertEqual(tuple(window.get_size()), (260, 200))

    def test_rendered_formatting_preserves_markdown_and_saves_source(self):
        window = self.make_window()
        source = "# Heading\n**bold** and *italic* and <u>underlined</u>"
        window.title_entry.set_text("Formatting")
        window.content_buffer.set_text(source)
        bold = window.content_buffer.get_tag_table().lookup("md-bold")
        self.assertTrue(window.content_buffer.get_iter_at_offset(source.index("bold")).has_tag(bold))
        window._toggle_preview()
        self.assertEqual(window.body_stack.get_visible_child_name(), "preview")
        preview = window.preview_view.get_buffer()
        self.assertEqual(preview.get_text(*preview.get_bounds(), True),
                         "Heading\nbold and italic and underlined")
        self.assertEqual(window.state.draft.content, source)
        window._toggle_preview()
        self.assertEqual(window.content_buffer.get_text(*window.content_buffer.get_bounds(), True), source)
        window._toggle_preview()
        window.commit_note()
        self.assertIn(source, (Path(self.temp.name) / "QuickNotes.md").read_text())
        self.assertFalse(window.state.draft.has_content())

    def test_settings_validation_and_write_failure_preserve_config_and_draft(self):
        window = self.make_window()
        window.title_entry.set_text("Unsaved title")
        window.content_buffer.set_text("Keep this draft")
        draft = replace(window.state.draft)
        config = dict(window.config)
        window._show_settings()
        page = window.settings_page
        page.fields["width"].set_value(500)
        page.fields["note_filename"].set_text("invalid.txt")
        self.assertFalse(window._save_settings())
        self.assertIn(".md filename", page.status.get_text())
        self.assertFalse(window.config_path.exists())
        self.assertEqual(window.config, config)
        self.assertEqual(window.state.draft, draft)

        page.fields["note_filename"].set_text("valid.md")
        with patch.object(self.app, "save_config", side_effect=OSError("Disk unavailable")):
            self.assertFalse(window._save_settings())
        self.assertIn("Disk unavailable", page.status.get_text())
        self.assertEqual(window.page_stack.get_visible_child_name(), "settings")
        self.assertFalse(window.config_path.exists())
        self.assertEqual(window.config, config)
        self.assertEqual(window.state.draft, draft)
        self.assertEqual(tuple(window.get_size()), (config["width"], config["height"]))

    def test_cancelled_settings_are_reset_when_reopened(self):
        window = self.make_window()
        window.content_buffer.set_text("Keep this draft")
        draft = replace(window.state.draft)
        config = dict(window.config)
        window._toggle_settings()
        fields = window.settings_page.fields
        fields["default_vault_path"].set_text("/another/vault")
        fields["note_filename"].set_text("Another.md")
        fields["width"].set_value(500)
        window._toggle_settings()
        self.assertEqual(window.page_stack.get_visible_child_name(), "note")
        self.assertEqual(window.config, config)
        self.assertEqual(window.state.draft, draft)
        self.assertFalse(window.config_path.exists())

        window._toggle_settings()
        self.assertEqual(fields["default_vault_path"].get_text(), self.temp.name)
        self.assertEqual(fields["note_filename"].get_text(), config["note_filename"])
        self.assertEqual(fields["width"].get_value_as_int(), config["width"])
        self.assertEqual(window.state.draft, draft)

    def test_vault_chooser_cancel_and_accept_preserve_draft_until_settings_save(self):
        selected = Path(self.temp.name) / "selected-vault"
        selected.mkdir()
        window = self.make_window()
        window.pointer_inside = True
        window.content_buffer.set_text("Keep this draft")
        draft = replace(window.state.draft)
        window._show_settings()
        page = window.settings_page
        for result, expected in ((self.app.Gtk.ResponseType.CANCEL, self.temp.name),
                                 (self.app.Gtk.ResponseType.ACCEPT, str(selected))):
            with self.subTest(response=result), \
                    patch.object(self.app.Gtk.FileChooserNative, "new") as create:
                dialog = create.return_value
                dialog.get_filename.return_value = str(selected)
                page.select_vault_button.clicked()
                self.assertTrue(window.file_chooser_open)
                response = dialog.connect.call_args.args[1]
                response(dialog, result)
                dialog.destroy.assert_called_once_with()
                self.assertFalse(window.file_chooser_open)
                self.assertEqual(page.fields["default_vault_path"].get_text(), expected)
                self.assertEqual(window.config["default_vault_path"], self.temp.name)
                self.assertFalse(window.config_path.exists())
                self.assertEqual(window.state.draft, draft)

        self.assertTrue(window._save_settings())
        self.assertEqual(self.style.load_config(window.config_path)["default_vault_path"],
                         str(selected))
        self.assertEqual(window.state.draft, draft)

    def test_vertical_offsets_keep_idle_tab_visible_and_save_clamped_values(self):
        window = self.make_window(height=200, idle_fraction=0.10)
        window._show_settings()
        fields = window.settings_page.fields
        fields["offset_y"].set_value(-1000)
        self.assertEqual(fields["offset_y"].get_value_as_int(), -19)
        fields["height"].set_value(400)
        fields["offset_y"].set_value(-1000)
        self.assertEqual(fields["offset_y"].get_value_as_int(), -39)
        fields["idle_percent"].set_value(5)
        self.assertEqual(fields["offset_y"].get_value_as_int(), -19)

        for position, requested, expected in (("top", -1000, -19),
                                               ("bottom", 1000, 19),
                                               ("center", 1000, 1000)):
            with self.subTest(position=position):
                fields["position_vertical"].set_active_id(position)
                fields["offset_y"].set_value(requested)
                self.assertEqual(fields["offset_y"].get_value_as_int(), expected)
                self.assertTrue(window._save_settings())
                saved = self.style.load_config(window.config_path)
                self.assertEqual(saved["position_vertical"], position)
                self.assertEqual(saved["offset_y"], expected)
                window._show_settings()

    def test_folder_refresh_filters_paths_and_preserves_available_selection(self):
        root = Path(self.temp.name)
        (root / "Work").mkdir()
        (root / "Nested" / "grandchild").mkdir(parents=True)
        (root / "a-note.md").write_text("A file is not a folder")
        window = self.make_window(folders=["Configured", "Nested", ".", "..",
                                           "nested/path", "/absolute"])

        def choices():
            return [row[0] for row in window.folder_combo.get_model()]

        self.assertEqual(choices(), ["(root)", "Configured", "Nested", "Work"])
        window.folder_combo.set_active(3)
        (root / "Added").mkdir()
        window._refresh_folder_choices()
        self.assertEqual(choices(), ["(root)", "Added", "Configured", "Nested", "Work"])
        self.assertEqual(window.folder_combo.get_active_text(), "Work")
        self.assertEqual(window.state.draft.folder, "Work")

        (root / "Work").rmdir()
        window._refresh_folder_choices()
        self.assertEqual(window.folder_combo.get_active_text(), "(root)")
        self.assertEqual(window.state.draft.folder, "(root)")

    def test_toolbar_formats_selected_text_and_returns_from_preview(self):
        window = self.make_window()
        window.content_buffer.set_text("selected")
        window.content_buffer.select_range(*window.content_buffer.get_bounds())
        window._toggle_preview()
        window._format_body(lambda: window._wrap_selection("**"))
        self.assertEqual(window.body_stack.get_visible_child_name(), "edit")
        self.assertEqual(window.content_buffer.get_text(*window.content_buffer.get_bounds(), True),
                         "**selected**")

    def test_failed_save_from_preview_preserves_draft(self):
        window = self.make_window()
        window.title_entry.set_text("Keep this draft")
        window.content_buffer.set_text("**Keep this formatting**")
        window._toggle_preview()
        with patch.object(self.app.note_service, "write_note", side_effect=OSError("Disk unavailable")):
            window.commit_note()
        self.assertEqual(window.state.draft.content, "**Keep this formatting**")
        self.assertEqual(window.body_stack.get_visible_child_name(), "preview")
        self.assertIn("Disk unavailable", window.status_label.get_text())

    def test_history_search_and_reading_preserve_unsaved_draft(self):
        root = Path(self.temp.name)
        old = root / "older.md"
        old.write_text("# Older note\n**Saved body**")
        os.utime(old, ns=(1, 1))
        (root / "recent.md").write_text("# Recent note")
        window = self.make_window()
        window.title_entry.set_text("Unsaved title")
        window.content_buffer.set_text("*Unsaved body*")
        window.date_entry.set_text("tomorrow")
        window.state.begin_content()
        window._toggle_preview()
        draft = replace(window.state.draft)
        self.assertTrue(self.app.Gtk.accel_groups_activate(
            window, self.app.Gdk.KEY_h, self.app.Gdk.ModifierType.CONTROL_MASK))
        page = window.history_page
        self.wait_for(lambda: not page.loading)
        rows = page.list_box.get_children()
        self.assertEqual([row.note.path.name for row in rows], ["recent.md", "older.md"])
        page.search_entry.set_text("OLDER")
        self.wait_for(lambda: sum(row.get_child_visible() for row in rows) == 1)
        self.assertTrue(rows[1].get_child_visible())
        page.search_entry.set_text("No match")
        self.wait_for(lambda: "match your search" in page.list_status.get_text())
        page.search_entry.set_text("OLDER")
        self.wait_for(lambda: not page.list_status.get_visible())
        page.list_box.emit("row-activated", rows[1])
        self.wait_for(lambda: not page.reading)
        buffer = page.viewer.get_buffer()
        self.assertEqual(buffer.get_text(*buffer.get_bounds(), True), "Older note\nSaved body")
        self.assertFalse(page.viewer.get_editable())
        window.commit_note()
        window._toggle_date_mode()
        window._toggle_append_mode()
        self.assertEqual(window.state.draft, draft)
        escape = SimpleNamespace(keyval=self.app.Gdk.KEY_Escape, state=0)
        window._on_key(window, escape)
        self.assertEqual(page.stack.get_visible_child_name(), "list")
        window._on_key(window, escape)
        self.assertEqual(window.page_stack.get_visible_child_name(), "note")
        self.assertEqual(window.body_stack.get_visible_child_name(), "preview")
        self.assertEqual(window.state.draft, draft)
        self.assertFalse((root / "QuickNotes.md").exists())

    def test_history_reports_empty_vault_and_removed_note(self):
        window = self.make_window()
        window._toggle_history()
        page = window.history_page
        self.wait_for(lambda: not page.loading)
        self.assertIn("No saved Markdown notes", page.list_status.get_text())
        removed = Path(self.temp.name) / "removed.md"
        removed.write_text("Saved content")
        page.refresh()
        self.wait_for(lambda: not page.loading)
        row = page.list_box.get_children()[0]
        removed.unlink()
        page.list_box.emit("row-activated", row)
        self.wait_for(lambda: not page.reading)
        self.assertIn("Could not open note", page.detail_status.get_text())
        self.assertEqual(page.viewer.get_buffer().get_char_count(), 0)

    def test_history_refresh_ignores_previous_vault_results(self):
        window = self.make_window()
        (Path(self.temp.name) / "previous.md").write_text("Previous")
        window._toggle_history()
        page = window.history_page
        self.wait_for(lambda: not page.loading)
        stale_generation = page._generation
        alternate = Path(self.temp.name) / "alternate"
        alternate.mkdir()
        (alternate / "current.md").write_text("Current")
        page.open(dict(window.config, default_vault_path=str(alternate)))
        self.wait_for(lambda: not page.loading)
        page._finish_loading(stale_generation, [], "Stale error")
        self.assertEqual([row.note.path.name for row in page.list_box.get_children()], ["current.md"])
        self.assertFalse(page.list_status.get_visible())


if __name__ == "__main__":
    unittest.main()
