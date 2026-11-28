"""Windows lifecycle callbacks and worker-to-main-thread command dispatch."""

from pathlib import Path
import signal
import sys
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import windows_glib


class FakeGLib:
    SOURCE_CONTINUE, SOURCE_REMOVE = True, False

    def __init__(self):
        self.sources = {}
        self.removed = []
        self.pending = threading.Event()
        self.lock = threading.RLock()
        self.sequence = 0

    def idle_add(self, callback, *args):
        with self.lock:
            self.sequence += 1
            self.sources[self.sequence] = (callback, args)
            self.pending.set()
            return self.sequence

    def timeout_add(self, interval, callback):
        self.interval = interval
        return self.idle_add(callback)

    def source_remove(self, source):
        with self.lock:
            self.removed.append(source)
            self.sources.pop(source, None)

    def drain(self):
        with self.lock:
            sources = list(self.sources.items())
        for source, (callback, args) in sources:
            result = callback(*args)
            if not result:
                with self.lock:
                    self.sources.pop(source, None)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.glib = FakeGLib()
        self.toggle = Mock()
        self.show = Mock()
        self.transport = Mock()
        self.factory = Mock(return_value=self.transport)
        self.server = windows_glib.WindowsServer(
            "private-endpoint", self.toggle, self.glib, on_show=self.show,
            transport_factory=self.factory,
        )
        self.addCleanup(self.server.close)
        self.handler = self.factory.call_args.args[1]

    def worker_command(self, payload):
        results = []
        worker = threading.Thread(target=lambda: results.append(self.handler(payload)))
        worker.start()
        self.assertTrue(self.glib.pending.wait(1), "worker did not schedule GTK callback")
        return worker, results

    def test_callbacks_only_run_when_main_loop_dispatches(self):
        main_thread = threading.get_ident()
        called_threads = []
        self.toggle.side_effect = lambda: called_threads.append(threading.get_ident())
        worker, results = self.worker_command(b"toggle\n")
        self.toggle.assert_not_called()
        self.glib.drain()
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results, [b"ok\n"])
        self.assertEqual(called_threads, [main_thread])
        self.show.assert_not_called()

    def test_show_uses_idempotent_show_callback(self):
        worker, results = self.worker_command(b"show\n")
        self.glib.drain()
        worker.join(timeout=1)
        self.assertEqual(results, [b"ok\n"])
        self.show.assert_called_once_with()
        self.toggle.assert_not_called()

    def test_close_cancels_queued_commands_before_stopping_transport(self):
        worker, results = self.worker_command(b"toggle\n")
        callback, args = next(iter(self.glib.sources.values()))
        self.transport.close.side_effect = lambda: self.assertFalse(self.glib.sources)
        self.server.close()
        self.server.close()
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results, [b"error: daemon is closing\n"])
        self.transport.close.assert_called_once_with()
        self.assertFalse(callback(*args))
        self.toggle.assert_not_called()
        self.assertEqual(self.handler(b"toggle\n"), b"error: daemon is closing\n")

    def test_unresponsive_main_loop_times_out_and_removes_callback(self):
        with patch.object(windows_glib, "_DISPATCH_TIMEOUT", 0.01):
            worker, results = self.worker_command(b"toggle\n")
            worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results, [b"error: command timed out\n"])
        self.assertFalse(self.glib.sources)
        self.toggle.assert_not_called()

    def test_callback_failure_is_reported_and_worker_released(self):
        self.toggle.side_effect = ValueError("test callback failure")
        worker, results = self.worker_command(b"toggle\n")
        with self.assertLogs("windows_glib", level="ERROR"):
            self.glib.drain()
        worker.join(timeout=1)
        self.assertEqual(results, [b"error: command failed\n"])
        self.assertFalse(self.glib.sources)

    def test_running_callback_timeout_is_reported_without_a_false_closing_reply(self):
        with patch.object(windows_glib, "_DISPATCH_TIMEOUT", 0.01):
            worker, results = self.worker_command(b"show\n")
            self.show.side_effect = lambda: worker.join(timeout=1)
            self.glib.drain()
        self.assertFalse(worker.is_alive())
        self.assertEqual(results, [b"error: command timed out\n"])
        self.show.assert_called_once_with()
        self.assertFalse(self.server._pending)

    def test_idle_registration_failure_does_not_leave_pending_jobs(self):
        self.glib.idle_add = Mock(side_effect=ValueError("test idle failure"))
        with self.assertLogs("windows_glib", level="ERROR"):
            response = self.handler(b"toggle\n")
        self.assertEqual(response, b"error: command scheduling failed\n")
        self.assertFalse(self.server._pending)
        self.toggle.assert_not_called()

    def test_transport_construction_failure_releases_bridge(self):
        factory = Mock(side_effect=OSError("test bind failure"))
        with self.assertRaisesRegex(OSError, "test bind failure"):
            windows_glib.WindowsServer("endpoint", self.toggle, self.glib,
                                       transport_factory=factory)
        self.assertFalse(self.glib.sources)


class SignalTests(unittest.TestCase):
    def setUp(self):
        self.glib = FakeGLib()
        self.callback = Mock()
        signums = {signal.SIGINT, signal.SIGTERM}
        if hasattr(signal, "SIGBREAK"):
            signums.add(signal.SIGBREAK)
        self.handlers = {signum: Mock() for signum in signums}
        self.previous = dict(self.handlers)

    def install(self, signum, handler):
        previous = self.handlers.get(signum)
        self.handlers[signum] = handler
        return previous

    def test_signal_only_queues_shutdown_until_glib_runs_and_restores_handlers(self):
        with patch.object(windows_glib.signal, "signal", side_effect=self.install), \
                patch.object(windows_glib.signal, "getsignal", side_effect=self.handlers.get):
            handle = windows_glib.install_shutdown_signals(self.callback, glib=self.glib)
            self.glib.drain()
            self.callback.assert_not_called()
            self.handlers[signal.SIGINT](signal.SIGINT, None)
            self.callback.assert_not_called()
            self.glib.drain()
            self.assertTrue(handle.closed)
            self.callback.assert_called_once_with()
            self.assertEqual(self.handlers, self.previous)
            self.assertFalse(self.glib.sources)
            handle.close()
            self.callback.assert_called_once_with()

    def test_cleanup_removes_poll_and_ignores_late_signals(self):
        with patch.object(windows_glib.signal, "signal", side_effect=self.install), \
                patch.object(windows_glib.signal, "getsignal", side_effect=self.handlers.get):
            handle = windows_glib.install_shutdown_signals(self.callback, glib=self.glib)
            received = self.handlers[signal.SIGINT]
            handle.close()
            received(signal.SIGINT, None)
            self.glib.drain()
            self.assertFalse(self.glib.sources)
            self.callback.assert_not_called()
            self.assertEqual(self.handlers, self.previous)

    def test_suspend_subscription_emits_no_unimplemented_power_events(self):
        callback = Mock()
        handle = windows_glib.watch_suspend_resume(callback)
        handle.close()
        handle.close()
        self.assertTrue(handle.closed)
        callback.assert_not_called()


if __name__ == "__main__":
    unittest.main()
