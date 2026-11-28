"""Authenticated Windows transport, tested with real loopback sockets."""

import json
import os
from pathlib import Path
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import windows_ipc


class FrameTests(unittest.TestCase):
    def test_fragmented_frames_are_reassembled(self):
        connection = Mock()
        connection.recv.side_effect = [b"\0", b"\0\0", b"\x03", b"o", b"k\n"]
        self.assertEqual(windows_ipc._recv_frame(connection, 128, 1), b"ok\n")

    def test_oversized_frame_is_rejected_before_reading_payload(self):
        connection = Mock()
        connection.recv.return_value = struct.pack("!I", 10000)
        with self.assertRaisesRegex(ValueError, "too large"):
            windows_ipc._recv_frame(connection, 128, 1)
        connection.recv.assert_called_once_with(4)

    def test_unfinished_frame_reports_disconnection(self):
        connection = Mock()
        connection.recv.side_effect = [b"\0\0", b""]
        with self.assertRaises(ConnectionError):
            windows_ipc._recv_frame(connection, 128, 1)

    def test_reads_use_one_deadline_for_the_whole_frame(self):
        connection = Mock()
        with patch.object(windows_ipc.time, "monotonic", side_effect=[1.0, 1.1, 2.0]):
            connection.recv.return_value = struct.pack("!I", 1)
            with self.assertRaises(TimeoutError):
                windows_ipc._recv_frame(connection, 128, 0.5)
        connection.recv.assert_called_once_with(4)


class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "endpoint.json"
        self.endpoint = windows_ipc.Endpoint(12345, "a" * 64, "b" * 32, 42)

    def write_private(self, payload):
        with os.fdopen(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(payload)

    def test_secret_is_omitted_from_endpoint_repr(self):
        self.assertNotIn("a" * 64, repr(self.endpoint))

    def test_missing_endpoint_is_reported_as_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            windows_ipc.send_command(self.path)

    def test_roundtrip_metadata_and_bounded_validation(self):
        self.write_private(self.endpoint.serialize())
        self.assertEqual(windows_ipc.read_endpoint(self.path)[0], self.endpoint)
        for data in ({}, {"protocol": "unknown"}, {"protocol": windows_ipc._PROTOCOL},
                     dict(json.loads(self.endpoint.serialize()), token="public"),
                     dict(json.loads(self.endpoint.serialize()), port=True),
                     dict(json.loads(self.endpoint.serialize()), instance="not-an-instance")):
            with self.subTest(data=data):
                self.path.write_text(json.dumps(data))
                with self.assertRaises(RuntimeError):
                    windows_ipc.read_endpoint(self.path)
        self.path.write_text("x" * 4097)
        with self.assertRaisesRegex(RuntimeError, "too large"):
            windows_ipc.read_endpoint(self.path)

    def test_symlinks_and_public_metadata_are_refused(self):
        self.write_private(self.endpoint.serialize())
        other = self.path.with_name("link")
        try:
            other.symlink_to(self.path)
        except OSError as exc:
            if sys.platform == "win32" and getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows symlink privilege unavailable")
            raise
        with self.assertRaisesRegex(RuntimeError, "unsafe"):
            windows_ipc.read_endpoint(other)
        if sys.platform != "win32":
            self.path.chmod(0o644)
            with self.assertRaisesRegex(RuntimeError, "not private"):
                windows_ipc.read_endpoint(self.path)

    def test_windows_creation_uses_protected_file_helper(self):
        with patch.object(windows_ipc.sys, "platform", "win32"), \
                patch.object(windows_ipc, "_win_private_file", return_value=71) as create:
            self.assertEqual(windows_ipc._create_private_file(self.path), 71)
        create.assert_called_once_with(self.path)

    def test_malformed_metadata_is_preserved(self):
        self.write_private(b"an unrelated file")
        with self.assertRaises(RuntimeError):
            windows_ipc.LoopbackServer(self.path, Mock())
        self.assertEqual(self.path.read_bytes(), b"an unrelated file")


class LoopbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "private" / "endpoint.json"
        self.handler = Mock(return_value=b"ok\n")
        self.server = windows_ipc.LoopbackServer(self.path, self.handler)
        self.addCleanup(self.server.close)

    def raw_command(self, payload):
        endpoint = self.server.endpoint
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.settimeout(1)
            client.connect(("127.0.0.1", endpoint.port))
            windows_ipc._send_frame(client, payload)
            return windows_ipc._recv_frame(client, 128, 1)

    def test_roundtrip_binds_only_loopback_and_keeps_secret_private(self):
        self.assertEqual(self.server._listener.getsockname()[0], "127.0.0.1")
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        windows_ipc.send_command(self.path)
        self.handler.assert_called_once_with(b"toggle\n")

    def test_unauthenticated_clients_cannot_dispatch(self):
        for payload in (b"toggle\n", b"0" * 64 + b" toggle\n"):
            with self.subTest(payload=payload):
                self.assertEqual(self.raw_command(payload), b"error: authentication failed\n")
        self.handler.assert_not_called()
        windows_ipc.send_command(self.path)
        self.handler.assert_called_once_with(b"toggle\n")

    def test_duplicate_server_does_not_replace_secret_or_toggle(self):
        original = self.path.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "already running"):
            windows_ipc.LoopbackServer(self.path, Mock())
        self.assertEqual(self.path.read_bytes(), original)
        self.handler.assert_not_called()
        windows_ipc.send_command(self.path, "show")
        self.handler.assert_called_once_with(b"show\n")

    def test_rejected_commands_are_reported(self):
        self.handler.return_value = b"error: unsupported command\n"
        with self.assertRaisesRegex(RuntimeError, "unsupported command"):
            windows_ipc.send_command(self.path, "unsupported")
        with self.assertRaisesRegex(ValueError, "too large"):
            windows_ipc.send_command(self.path, "x" * 129)

    def test_changed_secret_does_not_authorize_a_command(self):
        data = json.loads(self.path.read_text())
        data["token"] = "0" * 64
        self.path.write_text(json.dumps(data))
        with self.assertRaisesRegex(RuntimeError, "authentication failed"):
            windows_ipc.send_command(self.path)
        self.handler.assert_not_called()

    def test_close_removes_owned_metadata_and_stops_worker(self):
        thread = self.server._thread
        self.server.close()
        self.server.close()
        self.assertTrue(self.server.closed)
        self.assertFalse(thread.is_alive())
        self.assertFalse(self.path.exists())

    def test_close_preserves_replacement_file(self):
        self.path.unlink()
        self.path.write_text("replacement")
        self.server.close()
        self.assertEqual(self.path.read_text(), "replacement")

    def test_stale_private_endpoint_can_be_reclaimed(self):
        original = self.path.read_bytes()
        self.server.close()
        with os.fdopen(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(original)
        replacement = windows_ipc.LoopbackServer(self.path, self.handler)
        self.addCleanup(replacement.close)
        self.assertNotEqual(self.path.read_bytes(), original)
        windows_ipc.send_command(self.path)
        self.handler.assert_called_once_with(b"toggle\n")

    def test_handler_failure_does_not_stop_the_server(self):
        self.handler.side_effect = [ValueError("test failure"), b"ok\n"]
        with self.assertLogs("windows_ipc", level="ERROR"):
            with self.assertRaisesRegex(RuntimeError, "command failed"):
                windows_ipc.send_command(self.path)
        windows_ipc.send_command(self.path)

    def test_windows_facade_dispatches_on_real_glib_main_thread(self):
        try:
            from gi.repository import GLib
        except ImportError:
            self.skipTest("optional PyGObject integration")
        self.server.close()
        main_thread = threading.get_ident()
        callbacks, errors = [], []
        handle = windows_ipc.start_server(
            self.path, lambda: callbacks.append(("toggle", threading.get_ident())),
            on_show=lambda: callbacks.append(("show", threading.get_ident())), glib=GLib,
        )
        self.addCleanup(handle.close)
        completed = threading.Event()

        def client():
            try:
                windows_ipc.send_command(self.path, "show")
            except Exception as exc:
                errors.append(exc)
            finally:
                completed.set()

        worker = threading.Thread(target=client)
        worker.start()
        context = GLib.MainContext.default()
        deadline = time.monotonic() + 2
        while not completed.is_set() and time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            completed.wait(0.005)
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(callbacks, [("show", main_thread)])
        handle.close()
        self.assertFalse(self.path.exists())

    def test_partial_client_does_not_prevent_shutdown(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            client.settimeout(1)
            client.connect(("127.0.0.1", self.server.endpoint.port))
            client.sendall(b"\0")
            self.server.close()
        self.assertFalse(self.server._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
