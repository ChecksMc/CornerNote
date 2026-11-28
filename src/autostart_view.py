"""GTK login-startup controls; native changes run outside the UI loop."""

from __future__ import annotations

import threading
from typing import Any, Callable

from gi.repository import GLib, Gtk

from autostart import AutostartManager


class AutostartPanel(Gtk.Box):
    def __init__(self, save_preference: Callable[[bool], None], manager: Any = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.manager = AutostartManager() if manager is None else manager
        self.save_preference = save_preference
        self.busy = False
        self._destroyed = False
        self._available = False
        self._actual_enabled: bool | None = None
        self.enabled = Gtk.CheckButton(label="Start at login")
        self.enabled.set_sensitive(False)
        self.enabled.set_inconsistent(True)
        self.pack_start(self.enabled, False, False, 0)
        self.status = Gtk.Label(label="Check the installed login startup setting.", xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(30)
        self.pack_start(self.status, False, False, 0)
        hint = Gtk.Label(label="Changes affect the next login. Your current note stays open.", xalign=0)
        hint.set_line_wrap(True)
        hint.set_max_width_chars(30)
        self.pack_start(hint, False, False, 0)
        self.apply_button = Gtk.Button(label="Apply startup")
        self.apply_button.set_sensitive(False)
        self.apply_button.connect("clicked", lambda *_: self.apply())
        self.pack_start(self.apply_button, False, False, 0)
        self.refresh_button = Gtk.Button(label="Refresh startup status")
        self.refresh_button.connect("clicked", lambda *_: self.refresh())
        self.pack_start(self.refresh_button, False, False, 0)
        self.connect("destroy", self._on_destroy)

    def _on_destroy(self, *_args: Any) -> None:
        self._destroyed = True

    def _begin(self, message: str) -> bool:
        if self.busy or self._destroyed:
            return False
        self.busy = True
        self.status.set_text(message)
        self.enabled.set_sensitive(False)
        self.apply_button.set_sensitive(False)
        self.refresh_button.set_sensitive(False)
        return True

    def _run(self, operation: Callable[[], Any], preference: bool | None) -> None:
        def worker() -> None:
            try:
                result, error = operation(), ""
            except (OSError, RuntimeError, ValueError) as exc:
                result, error = None, str(exc)
            GLib.idle_add(self._finished, result, error, preference)

        threading.Thread(target=worker, daemon=True).start()

    def refresh(self) -> None:
        if self._begin("Checking login startup…"):
            self._run(self.manager.get_status, None)

    def apply(self) -> None:
        if not self._available:
            return
        desired = self.enabled.get_active()
        if self._begin("Applying login startup…"):
            self._run(lambda: self.manager.set_enabled(desired), desired)

    def _finished(self, result: Any, error: str, preference: bool | None) -> bool:
        if self._destroyed:
            return GLib.SOURCE_REMOVE
        self.busy = False
        self.refresh_button.set_sensitive(True)
        if error:
            if self._actual_enabled is not None:
                self.enabled.set_active(self._actual_enabled)
            self.status.set_text(f"Could not change startup: {error}" if preference is not None else error)
        else:
            self._available = result.available
            self._actual_enabled = result.enabled
            self.enabled.set_inconsistent(False)
            self.enabled.set_active(result.enabled)
            self.status.set_text(result.detail)
            if preference is not None:
                try:
                    self.save_preference(preference)
                except (OSError, ValueError) as exc:
                    self.status.set_text(f"Startup changed, but the preference could not be saved: {exc}")
        self.enabled.set_sensitive(self._available)
        self.apply_button.set_sensitive(self._available)
        return GLib.SOURCE_REMOVE
