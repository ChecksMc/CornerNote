"""Authenticated Windows transport, tested with real loopback sockets."""

import errno
import json
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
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
                     dict(json.loads(self.endpoint.serialize()), instance="not-an-instance"),
                     dict(json.loads(self.endpoint.serialize()), ownership={"scheme": "unknown"}),
                     dict(json.loads(self.endpoint.serialize()), ownership={"scheme": "file-lock-v1", "identity": [True, 2]})):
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


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "endpoint.json"

    def acquire(self):
        owner = windows_ipc._OwnershipLock.try_acquire(self.path)
        self.assertIsNotNone(owner)
        self.addCleanup(owner.close)
        return owner

    def test_ownership_is_exclusive_and_persistent_after_idempotent_close(self):
        owner = self.acquire()
        original_identity = owner.identity
        self.assertIsNone(windows_ipc._OwnershipLock.try_acquire(self.path))
        owner.close()
        owner.close()
        self.assertTrue(self.path.with_name(self.path.name + ".lock").exists())
        replacement = self.acquire()
        self.assertEqual(replacement.identity, original_identity)

    def test_lock_file_identity_change_releases_acquired_descriptor(self):
        owner = self.acquire()
        owner.close()
        lock_path = self.path.with_name(self.path.name + ".lock")
        info = lock_path.lstat()
        changed = SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino + 1)
        with patch.object(windows_ipc, "_safe_file_info", side_effect=[info, changed]):
            with self.assertRaisesRegex(RuntimeError, "changed while locking"):
                windows_ipc._OwnershipLock.try_acquire(self.path)
        self.acquire()  # The failed attempt released the lock and descriptor.

    def test_windows_locking_uses_nonblocking_byte_lock_and_unlock(self):
        fake = SimpleNamespace(locking=Mock(), LK_NBLCK=21, LK_UNLCK=22)
        with tempfile.TemporaryFile() as stream:
            descriptor = stream.fileno()
            stream.write(b"ownership")
            stream.flush()
            with patch.object(windows_ipc.sys, "platform", "win32"), \
                    patch.dict(sys.modules, {"msvcrt": fake}):
                self.assertTrue(windows_ipc._try_lock_descriptor(descriptor))
                self.assertEqual(os.lseek(descriptor, 0, os.SEEK_CUR), 0)
                windows_ipc._unlock_descriptor(descriptor)
                self.assertEqual(fake.locking.call_args_list[0].args, (descriptor, 21, 1))
                self.assertEqual(fake.locking.call_args_list[1].args, (descriptor, 22, 1))
                fake.locking.side_effect = OSError(errno.EACCES, "locked")
                self.assertFalse(windows_ipc._try_lock_descriptor(descriptor))
                fake.locking.side_effect = OSError(errno.EIO, "lock failed")
                with self.assertRaises(OSError):
                    windows_ipc._try_lock_descriptor(descriptor)

    def test_process_exit_releases_ownership_without_removing_sidecar(self):
        source = str(Path(windows_ipc.__file__).parent)
        code = ("import pathlib,sys,time; sys.path.insert(0,sys.argv[1]); "
                "import windows_ipc; owner=windows_ipc._OwnershipLock.try_acquire(pathlib.Path(sys.argv[2])); "
                "print('locked' if owner else 'busy', flush=True); time.sleep(30)")
        process = subprocess.Popen([sys.executable, "-c", code, source, str(self.path)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(process.stdout.readline().strip(), "locked")
            self.assertIsNone(windows_ipc._OwnershipLock.try_acquire(self.path))
        finally:
            process.terminate()
            process.communicate(timeout=5)
        self.acquire()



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

    def restore_metadata_after_close(self, payload):
        self.server.close()
        with os.fdopen(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
            stream.write(payload)

    def test_abandoned_lock_aware_metadata_needs_no_unreliable_tcp_probe(self):
        original = self.path.read_bytes()
        self.restore_metadata_after_close(original)
        with patch.object(windows_ipc, "_request", side_effect=TimeoutError("old port timed out")) as probe:
            replacement = windows_ipc.LoopbackServer(self.path, self.handler)
        self.addCleanup(replacement.close)
        probe.assert_not_called()
        self.assertNotEqual(self.path.read_bytes(), original)
        windows_ipc.send_command(self.path)

    def test_active_owner_is_preserved_even_when_network_would_time_out(self):
        original = self.path.read_bytes()
        with patch.object(windows_ipc, "_request", side_effect=TimeoutError("busy daemon")) as probe:
            with self.assertRaisesRegex(RuntimeError, "already running"):
                windows_ipc.LoopbackServer(self.path, Mock())
        probe.assert_not_called()
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(self.server.closed)

    def test_legacy_timeout_keeps_metadata_and_releases_failed_start_lock(self):
        legacy = json.loads(self.path.read_text())
        legacy.pop("ownership")
        original = json.dumps(legacy).encode()
        self.restore_metadata_after_close(original)
        with patch.object(windows_ipc, "_request", side_effect=TimeoutError("unknown legacy daemon")):
            with self.assertRaisesRegex(RuntimeError, "Cannot verify"):
                windows_ipc.LoopbackServer(self.path, Mock())
        self.assertEqual(self.path.read_bytes(), original)
        owner = windows_ipc._OwnershipLock.try_acquire(self.path)
        self.assertIsNotNone(owner)
        owner.close()

    def test_client_timeout_is_stale_only_with_proven_abandoned_ownership(self):
        original = self.path.read_bytes()
        with patch.object(windows_ipc, "_request", side_effect=TimeoutError("live owner")):
            with self.assertRaises(TimeoutError):
                windows_ipc.send_command(self.path)
        self.assertEqual(self.path.read_bytes(), original)
        self.restore_metadata_after_close(original)
        with patch.object(windows_ipc, "_request", side_effect=TimeoutError("abandoned owner")):
            with self.assertRaisesRegex(ConnectionRefusedError, "no longer owns"):
                windows_ipc.send_command(self.path)
        self.assertEqual(self.path.read_bytes(), original)

    def test_client_legacy_timeout_is_never_claimed_as_abandoned(self):
        legacy = json.loads(self.path.read_text())
        legacy.pop("ownership")
        self.restore_metadata_after_close(json.dumps(legacy).encode())
        with patch.object(windows_ipc, "_request", side_effect=TimeoutError("legacy timeout")):
            with self.assertRaises(TimeoutError):
                windows_ipc.send_command(self.path)

    def test_mismatched_lock_identity_cannot_reclaim_or_authorize_stale_timeout(self):
        original = json.loads(self.path.read_text())
        original["ownership"]["identity"][1] += 1
        payload = json.dumps(original).encode()
        self.restore_metadata_after_close(payload)
        with patch.object(windows_ipc, "_request", side_effect=TimeoutError("unknown owner")):
            with self.assertRaisesRegex(RuntimeError, "no longer matches"):
                windows_ipc.LoopbackServer(self.path, Mock())
            with self.assertRaises(TimeoutError):
                windows_ipc.send_command(self.path)
        self.assertEqual(self.path.read_bytes(), payload)

    def test_stale_metadata_change_during_reclaim_is_preserved(self):
        original = self.path.read_bytes()
        self.restore_metadata_after_close(original)
        read_endpoint = windows_ipc.read_endpoint
        count = 0

        def replace_on_second_read(path):
            nonlocal count
            count += 1
            if count == 2:
                data = json.loads(self.path.read_text())
                data["instance"] = "0" * 32
                self.path.write_text(json.dumps(data))
            return read_endpoint(path)

        with patch.object(windows_ipc, "read_endpoint", side_effect=replace_on_second_read):
            with self.assertRaisesRegex(RuntimeError, "changed during stale-file check"):
                windows_ipc.LoopbackServer(self.path, Mock())
        self.assertEqual(json.loads(self.path.read_text())["instance"], "0" * 32)

    def test_client_timeout_does_not_reclassify_changed_metadata(self):
        original = self.path.read_bytes()
        self.restore_metadata_after_close(original)

        def replace_then_timeout(*_args):
            data = json.loads(self.path.read_text())
            data["instance"] = "0" * 32
            self.path.write_text(json.dumps(data))
            raise TimeoutError("endpoint changed during request")

        with patch.object(windows_ipc, "_request", side_effect=replace_then_timeout):
            with self.assertRaises(TimeoutError):
                windows_ipc.send_command(self.path)
        self.assertEqual(json.loads(self.path.read_text())["instance"], "0" * 32)

    def test_missing_lock_cannot_prove_stale_timeout_or_create_client_sidecar(self):
        original = self.path.read_bytes()
        self.restore_metadata_after_close(original)
        lock_path = self.path.with_name(self.path.name + ".lock")
        lock_path.unlink()
        with patch.object(windows_ipc, "_request", side_effect=TimeoutError("owner unknown")):
            with self.assertRaises(TimeoutError):
                windows_ipc.send_command(self.path)
        self.assertFalse(lock_path.exists())
        self.assertEqual(self.path.read_bytes(), original)

    def test_failed_socket_start_releases_ownership_for_retry(self):
        self.server.close()
        with patch.object(windows_ipc.socket, "socket", side_effect=OSError("test socket failure")):
            with self.assertRaisesRegex(OSError, "test socket failure"):
                windows_ipc.LoopbackServer(self.path, Mock())
        replacement = windows_ipc.LoopbackServer(self.path, self.handler)
        self.addCleanup(replacement.close)
        windows_ipc.send_command(self.path)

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
