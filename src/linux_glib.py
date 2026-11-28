"""Linux session lifecycle integrations for a GLib event loop.

The frontend receives plain sleep-state and shutdown callbacks. Gio, D-Bus
signatures, and Unix signal sources stay in this host adapter; importing it
does not require GTK or a live system bus.
"""

from __future__ import annotations

import signal
from typing import Any, Callable


class LogindSleepMonitor:
    """Own one logind subscription on Gio's shared system-bus connection."""

    def __init__(self, on_sleep_changed: Callable[[bool], None], gio: Any) -> None:
        self._on_sleep_changed: Callable[[bool], None] | None = on_sleep_changed
        self._connection = gio.bus_get_sync(gio.BusType.SYSTEM, None)
        self._subscription_id: int | None = None
        self._closed = False
        try:
            self._subscription_id = self._connection.signal_subscribe(
                "org.freedesktop.login1",
                "org.freedesktop.login1.Manager",
                "PrepareForSleep",
                "/org/freedesktop/login1",
                None,
                gio.DBusSignalFlags.NONE,
                self._on_signal,
            )
        except BaseException:
            self.close()
            raise

    @property
    def closed(self) -> bool:
        return self._closed

    def _on_signal(
        self,
        _connection: Any,
        _sender: str,
        _path: str,
        _interface: str,
        _signal: str,
        parameters: Any,
        _user_data: Any = None,
    ) -> None:
        if not self._closed and self._on_sleep_changed is not None:
            self._on_sleep_changed(bool(parameters.unpack()[0]))

    def close(self) -> None:
        """Unsubscribe once without closing Gio's shared bus connection."""
        if self._closed:
            return
        self._closed = True
        subscription, self._subscription_id = self._subscription_id, None
        self._on_sleep_changed = None
        if subscription is not None:
            self._connection.signal_unsubscribe(subscription)


def watch_suspend_resume(
    on_sleep_changed: Callable[[bool], None], *, gio: Any = None
) -> LogindSleepMonitor:
    """Translate logind sleep notifications; let callers report unavailable buses."""
    if gio is None:
        from gi.repository import Gio

        gio = Gio
    return LogindSleepMonitor(on_sleep_changed, gio)


class ShutdownSignals:
    """Own SIGINT/SIGTERM GLib sources and dispatch shutdown at most once."""

    def __init__(self, callback: Callable[[], None], glib: Any) -> None:
        self._callback: Callable[[], None] | None = callback
        self._glib = glib
        self._source_ids: set[int] = set()
        self._closed = False
        try:
            self._register(signal.SIGINT)
            self._register(signal.SIGTERM)
        except BaseException:
            self.close()
            raise

    @property
    def closed(self) -> bool:
        return self._closed

    def _register(self, signum: int) -> None:
        def on_signal() -> bool:
            # Returning SOURCE_REMOVE owns removal of this executing source.
            # Drop it before close() removes the sibling, including when the
            # application callback closes the handle again during shutdown.
            self._source_ids.discard(source_id)
            if self._closed:
                return self._glib.SOURCE_REMOVE
            callback = self._callback
            self.close()
            if callback is not None:
                callback()
            return self._glib.SOURCE_REMOVE

        source_id = self._glib.unix_signal_add(
            self._glib.PRIORITY_DEFAULT, signum, on_signal
        )
        self._source_ids.add(source_id)

    def close(self) -> None:
        """Remove every pending signal source; repeated cleanup is harmless."""
        if self._closed:
            return
        self._closed = True
        sources, self._source_ids = self._source_ids, set()
        self._callback = None
        for source_id in sources:
            self._glib.source_remove(source_id)


def install_shutdown_signals(
    callback: Callable[[], None], *, glib: Any = None
) -> ShutdownSignals:
    """Register Linux termination signals without exposing GLib callback details."""
    if glib is None:
        from gi.repository import GLib

        glib = GLib
    return ShutdownSignals(callback, glib)
