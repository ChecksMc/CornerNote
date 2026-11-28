"""Command transport, endpoint safety, and event-loop resource ownership."""

import errno
import gc
import os
from pathlib import Path
import socket
import stat
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import weakref

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import ipc
import ipc_glib
import ipc_protocol


class ProtocolTests(unittest.TestCase):
    def test_show_dispatches_without_toggling_and_requires_a_handler(self):
        toggle, show = Mock(), Mock()
        self.assertEqual(ipc.dispatch_command(b"show\n", toggle, show), b"ok\n")
        show.assert_called_once_with()
        toggle.assert_not_called()
        self.assertIn(b"unsupported", ipc.dispatch_command(b"show\n", toggle))

    def test_toggle_dispatches_once_and_acknowledges(self):
        toggle = Mock()
        self.assertEqual(ipc.dispatch_command(b"toggle\n", toggle), b"ok\n")
        toggle.assert_called_once_with()

    def test_unknown_invalid_and_oversized_commands_do_not_toggle(self):
        toggle = Mock()
        for payload in (b"", b"quit\n", b"toggle\nquit\n", b"toggle\xff", b" " * 128 + b"toggle"):
            with self.subTest(payload=payload):
                self.assertEqual(ipc_protocol.dispatch_command(payload, toggle), b"error: unsupported command\n")
        toggle.assert_not_called()

    def test_client_rejection_is_reported(self):
        with patch.object(ipc.socket, "socket") as factory:
            client = factory.return_value.__enter__.return_value
            client.recv.return_value = b"error: unsupported command\n"
            with self.assertRaisesRegex(RuntimeError, "unsupported command"):
                ipc.send_command("/private/daemon.sock", "unknown")
            client.settimeout.assert_called_once_with(1.5)
            client.sendall.assert_called_once_with(b"unknown\n")


class SocketTests(unittest.TestCase):
    def test_show_command_uses_the_supplied_show_handler(self):
        show = Mock()
        server = ipc.UnixSocketServer(self.path, self.toggle, on_show=show)
        self.addCleanup(server.close)
        self.assertEqual(self.command(server, b"show\n"), b"ok\n")
        show.assert_called_once_with()
        self.toggle.assert_not_called()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "private" / "daemon.sock"
        self.toggle = Mock()

    def make_server(self):
        server = ipc.UnixSocketServer(self.path, self.toggle)
        self.addCleanup(server.close)
        return server

    def command(self, server, payload=b"toggle\n"):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1)
            client.connect(str(self.path))
            client.sendall(payload)
            server.handle_ready()
            return client.recv(128)

    def test_socket_is_private_and_round_trip_preserves_protocol(self):
        server = self.make_server()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertEqual(self.command(server), b"ok\n")
        self.assertEqual(self.command(server, b"unknown\n"), b"error: unsupported command\n")
        self.toggle.assert_called_once_with()
        # No pending client is a harmless readiness race.
        server.handle_ready()
        self.assertFalse(server.closed)

    def test_real_glib_watch_dispatches_and_closes_when_available(self):
        try:
            from gi.repository import GLib
        except ImportError:
            self.skipTest("optional PyGObject integration")
        handle = ipc_glib.start_server(self.path, self.toggle, glib=GLib)
        self.addCleanup(handle.close)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(1)
            client.connect(str(self.path))
            client.sendall(b"toggle\n")
            context = GLib.MainContext.default()
            while context.pending():
                context.iteration(False)
            self.assertEqual(client.recv(128), b"ok\n")
        self.toggle.assert_called_once_with()
        handle.close()
        self.assertFalse(self.path.exists())
        while context.pending():
            context.iteration(False)
        self.toggle.assert_called_once_with()

    def test_close_releases_descriptor_and_own_endpoint_once(self):
        server = self.make_server()
        descriptor = server.fileno()
        server.close()
        server.close()
        self.assertTrue(server.closed)
        self.assertEqual(server.fileno(), -1)
        self.assertFalse(self.path.exists())
        with self.assertRaises(OSError):
            os.fstat(descriptor)
        server.handle_ready()
        self.toggle.assert_not_called()

    def test_active_peer_is_not_replaced_by_second_daemon(self):
        server = self.make_server()
        original = self.path.stat()
        with self.assertRaisesRegex(RuntimeError, "already running"):
            ipc.UnixSocketServer(self.path, Mock())
        self.assertEqual(self.path.stat().st_ino, original.st_ino)
        # Drain the liveness probe, then the original server still responds.
        server.handle_ready()
        self.assertEqual(self.command(server), b"ok\n")

    def test_stale_owned_socket_is_replaced(self):
        self.path.parent.mkdir()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            stale.bind(str(self.path))
        server = self.make_server()
        self.assertEqual(self.command(server), b"ok\n")

    def test_regular_file_and_symlink_are_never_replaced(self):
        self.path.parent.mkdir()
        self.path.write_text("keep this file")
        with self.assertRaisesRegex(RuntimeError, "unsafe socket path"):
            self.make_server()
        self.assertEqual(self.path.read_text(), "keep this file")
        self.path.unlink()
        target = self.path.parent / "target"
        self.path.symlink_to(target)
        with self.assertRaisesRegex(RuntimeError, "unsafe socket path"):
            self.make_server()
        self.assertTrue(self.path.is_symlink())
        self.assertFalse(target.exists())

    def test_socket_owned_by_another_uid_is_never_replaced(self):
        self.path.parent.mkdir()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as other:
            other.bind(str(self.path))
            with patch.object(ipc.os, "getuid", return_value=os.getuid() + 1):
                with self.assertRaisesRegex(RuntimeError, "unsafe socket path"):
                    ipc.UnixSocketServer(self.path, Mock())
            self.assertTrue(self.path.exists())

    def test_cleanup_preserves_replacement_file_and_socket(self):
        server = self.make_server()
        self.path.unlink()
        self.path.write_text("replacement")
        server.close()
        self.assertEqual(self.path.read_text(), "replacement")
        self.path.unlink()
        server = self.make_server()
        self.path.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as replacement:
            replacement.bind(str(self.path))
            server.close()
            self.assertTrue(self.path.exists())

    def test_start_failure_releases_its_descriptor_and_endpoint(self):
        real_socket = socket.socket

        class FailedListen(real_socket):
            def listen(self, backlog):
                raise OSError(errno.EIO, "test listen failure")

        with patch.object(ipc.socket, "socket", FailedListen):
            with self.assertRaisesRegex(OSError, "test listen failure"):
                self.make_server()
        self.assertFalse(self.path.exists())

    def test_handler_failure_replies_with_error_and_keeps_transport_usable(self):
        self.toggle.side_effect = [ValueError("test callback failure"), None]
        server = self.make_server()
        with self.assertLogs("ipc", level="ERROR"):
            self.assertEqual(self.command(server), b"error: command failed\n")
        self.assertEqual(self.command(server), b"ok\n")
        self.assertFalse(server.closed)


class FakeChannel:
    def set_close_on_unref(self, value):
        self.close_on_unref = value

    def set_encoding(self, value):
        self.encoding = value

    def set_buffered(self, value):
        self.buffered = value


class FakeGLib:
    IO_IN, IO_HUP, IO_ERR, IO_NVAL = 1, 2, 4, 8
    PRIORITY_DEFAULT = 0
    SOURCE_CONTINUE, SOURCE_REMOVE = True, False

    def __init__(self):
        self.sources = {}
        self.removed = []
        self.next_id = 1
        self.IOChannel = Mock(unix_new=self.make_channel)

    def make_channel(self, descriptor):
        self.descriptor = descriptor
        channel = FakeChannel()
        self.channel = weakref.ref(channel)
        return channel

    def io_add_watch(self, channel, priority, condition, callback):
        self.priority = priority
        source = self.next_id
        self.next_id += 1
        self.sources[source] = (channel, condition, callback)
        return source

    def source_remove(self, source):
        self.removed.append(source)
        del self.sources[source]

    def emit(self, condition):
        for source, (channel, _mask, callback) in list(self.sources.items()):
            if not callback(channel, condition):
                self.sources.pop(source, None)


class GLibAdapterTests(unittest.TestCase):
    def setUp(self):
        self.glib = FakeGLib()
        self.server = Mock(spec=ipc.CommandServer)
        self.server.fileno.return_value = 17
        self.handle = ipc_glib.GLibServer(self.server, self.glib)
        self.addCleanup(self.handle.close)

    def test_readiness_dispatches_without_closing_or_unlinking(self):
        self.assertEqual(self.glib.descriptor, 17)
        self.assertFalse(self.glib.channel().close_on_unref)
        self.glib.emit(self.glib.IO_IN)
        self.server.handle_ready.assert_called_once_with()
        self.server.close.assert_not_called()
        self.assertEqual(len(self.glib.sources), 1)

    def test_close_removes_watch_and_channel_before_transport(self):
        def check_watch_removed():
            self.assertFalse(self.glib.sources)
            self.assertIsNone(self.glib.channel())

        self.server.close.side_effect = check_watch_removed
        callback = next(iter(self.glib.sources.values()))[2]
        self.handle.close()
        self.handle.close()
        gc.collect()
        self.server.close.assert_called_once_with()
        self.assertTrue(self.handle.closed)
        self.assertEqual(self.glib.removed, [1])
        # A previously queued callback cannot dispatch after closure.
        self.assertFalse(callback(None, self.glib.IO_IN))
        self.server.handle_ready.assert_not_called()

    def test_injected_transport_does_not_load_unix_implementation(self):
        glib = FakeGLib()
        transport = Mock(spec=ipc_protocol.CommandServer)
        transport.fileno.return_value = 19
        factory = Mock(return_value=transport)
        toggle = Mock()
        # A future OS transport can be used without importing the Unix module.
        with patch.dict(sys.modules, {"ipc": None}):
            handle = ipc_glib.start_server(
                "alternate-endpoint", toggle, glib=glib, transport_factory=factory
            )
        self.addCleanup(handle.close)
        factory.assert_called_once_with("alternate-endpoint", toggle)
        glib.emit(glib.IO_IN)
        transport.handle_ready.assert_called_once_with()
        handle.close()
        transport.close.assert_called_once_with()
        self.assertFalse(glib.sources)

    def test_terminal_conditions_close_and_remove_callback(self):
        for condition in (self.glib.IO_HUP, self.glib.IO_ERR, self.glib.IO_NVAL):
            with self.subTest(condition=condition):
                glib = FakeGLib()
                server = Mock(spec=ipc.CommandServer)
                server.fileno.return_value = 17
                handle = ipc_glib.GLibServer(server, glib)
                glib.emit(condition)
                self.assertTrue(handle.closed)
                self.assertFalse(glib.sources)
                server.close.assert_called_once_with()
                server.handle_ready.assert_not_called()
                self.assertEqual(glib.removed, [])

    def test_registration_failure_closes_transport_and_drops_channel(self):
        glib = FakeGLib()
        glib.io_add_watch = Mock(side_effect=ValueError("watch registration failed"))
        server = Mock(spec=ipc.CommandServer)
        with self.assertRaisesRegex(ValueError, "watch registration failed"):
            ipc_glib.GLibServer(server, glib)
        server.close.assert_called_once_with()
        # The failed Mock call retains its arguments; clear it to release the
        # test's own channel reference, independently of the adapter.
        glib.io_add_watch.reset_mock()
        gc.collect()
        self.assertIsNone(glib.channel())

    def test_transport_failure_does_not_leave_a_spinning_watch(self):
        self.server.handle_ready.side_effect = OSError("test accept failure")
        with self.assertLogs("ipc_glib", level="ERROR"):
            self.glib.emit(self.glib.IO_IN)
        self.assertTrue(self.handle.closed)
        self.assertFalse(self.glib.sources)
        self.server.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
