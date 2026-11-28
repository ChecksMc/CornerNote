"""Lifecycle adapter tests without GI, GTK, signals, or a system bus."""

import importlib.util
from pathlib import Path
import signal
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

import linux_glib


def fake_gio():
    connection = Mock()
    connection.signal_subscribe.return_value = 17
    gio = SimpleNamespace(
        BusType=SimpleNamespace(SYSTEM="system"),
        DBusSignalFlags=SimpleNamespace(NONE=0),
        bus_get_sync=Mock(return_value=connection),
    )
    return gio, connection


def test_import_does_not_load_gi_or_gtk():
    spec = importlib.util.spec_from_file_location("cornernote_test_linux_glib", SRC / "linux_glib.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"gi": None, "gi.repository": None}):
        spec.loader.exec_module(module)
    assert callable(module.watch_suspend_resume)
    assert callable(module.install_shutdown_signals)


def test_logind_subscription_translates_raw_signals_to_plain_booleans():
    gio, connection = fake_gio()
    callback = Mock()
    monitor = linux_glib.watch_suspend_resume(callback, gio=gio)
    gio.bus_get_sync.assert_called_once_with(gio.BusType.SYSTEM, None)
    args = connection.signal_subscribe.call_args.args
    assert args[:6] == (
        "org.freedesktop.login1", "org.freedesktop.login1.Manager",
        "PrepareForSleep", "/org/freedesktop/login1", None, gio.DBusSignalFlags.NONE,
    )
    raw_callback = args[6]

    for sleeping in (True, False):
        raw_callback(connection, "sender", "path", "interface", "PrepareForSleep",
                     SimpleNamespace(unpack=lambda: (sleeping,)))
        assert callback.call_args.args == (sleeping,)
        assert type(callback.call_args.args[0]) is bool

    assert callback.call_count == 2
    assert not monitor.closed


def test_logind_close_unsubscribes_once_and_ignores_queued_notifications():
    gio, connection = fake_gio()
    callback = Mock()
    monitor = linux_glib.watch_suspend_resume(callback, gio=gio)
    raw_callback = connection.signal_subscribe.call_args.args[6]

    monitor.close()
    monitor.close()
    raw_callback(connection, "", "", "", "",
                 SimpleNamespace(unpack=lambda: (True,)), None)

    assert monitor.closed
    connection.signal_unsubscribe.assert_called_once_with(17)
    connection.close.assert_not_called()
    callback.assert_not_called()


@pytest.mark.parametrize("stage", ["bus", "subscribe"])
def test_logind_unavailability_propagates_for_frontend_warning(stage):
    gio, connection = fake_gio()
    failure = OSError("System bus unavailable")
    if stage == "bus":
        gio.bus_get_sync.side_effect = failure
    else:
        connection.signal_subscribe.side_effect = failure

    with pytest.raises(OSError) as error:
        linux_glib.watch_suspend_resume(Mock(), gio=gio)

    assert error.value is failure
    connection.signal_unsubscribe.assert_not_called()
    connection.close.assert_not_called()


class FakeGLib:
    PRIORITY_DEFAULT = 0
    SOURCE_REMOVE = False

    def __init__(self, fail_on_registration=None):
        self.sources = {}
        self.removed = []
        self.registrations = []
        self.fail_on_registration = fail_on_registration
        self.dispatching = None

    def unix_signal_add(self, priority, signum, callback):
        self.registrations.append((priority, signum))
        if len(self.registrations) == self.fail_on_registration:
            raise RuntimeError("Cannot register signal")
        source_id = len(self.registrations)
        self.sources[source_id] = (signum, callback)
        return source_id

    def source_remove(self, source_id):
        assert source_id != self.dispatching, "Executing source must return SOURCE_REMOVE"
        assert source_id in self.sources, "Source already removed"
        self.removed.append(source_id)
        del self.sources[source_id]

    def emit(self, signum):
        source_id, (_, callback) = next(
            (source_id, source) for source_id, source in self.sources.items()
            if source[0] == signum
        )
        self.dispatching = source_id
        try:
            result = callback()
            if result is self.SOURCE_REMOVE:
                del self.sources[source_id]
            return result
        finally:
            self.dispatching = None


def test_signal_sources_are_owned_and_close_is_idempotent():
    glib = FakeGLib()
    callback = Mock()
    handlers = linux_glib.install_shutdown_signals(callback, glib=glib)
    assert glib.registrations == [(0, signal.SIGINT), (0, signal.SIGTERM)]

    handlers.close()
    handlers.close()

    assert handlers.closed
    assert sorted(glib.removed) == [1, 2]
    assert not glib.sources
    callback.assert_not_called()


@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_signal_dispatch_releases_sources_before_reentrant_shutdown(signum):
    glib = FakeGLib()
    callback = Mock(side_effect=lambda: handlers.close())
    handlers = linux_glib.install_shutdown_signals(callback, glib=glib)
    # Simulate an already-queued sibling callback after its source is removed.
    sibling = next(callback for registered, callback in glib.sources.values() if registered != signum)

    assert glib.emit(signum) is glib.SOURCE_REMOVE
    assert sibling() is glib.SOURCE_REMOVE
    handlers.close()

    callback.assert_called_once_with()
    assert handlers.closed
    assert not glib.sources
    assert len(glib.removed) == 1


def test_partial_signal_registration_failure_removes_successful_source():
    glib = FakeGLib(fail_on_registration=2)
    callback = Mock()

    with pytest.raises(RuntimeError, match="Cannot register signal"):
        linux_glib.install_shutdown_signals(callback, glib=glib)

    assert glib.removed == [1]
    assert not glib.sources
    callback.assert_not_called()


def test_callback_failure_does_not_leave_owned_signal_ids():
    glib = FakeGLib()
    failure = RuntimeError("Shutdown callback failed")
    handlers = linux_glib.install_shutdown_signals(Mock(side_effect=failure), glib=glib)
    _, callback = glib.sources[1]

    with pytest.raises(RuntimeError) as error:
        callback()

    assert error.value is failure
    assert handlers.closed
    # The dispatcher removes the executing source after the callback exits;
    # later explicit cleanup must not attempt to remove either source again.
    handlers.close()
    assert glib.removed == [2]
