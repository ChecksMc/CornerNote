"""Experimental Windows IPC using authenticated, local-only TCP.

The endpoint file contains a fresh secret for one daemon instance. Windows
creates that file with a protected current-user DACL; portable integration
checks use a 0600 file. Blocking network work stays outside the GTK thread.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import socket
import stat
import struct
import sys
import threading
import time
from typing import Any, Callable

from ipc_protocol import MAX_COMMAND_BYTES


_LOG = logging.getLogger(__name__)
_PROTOCOL = "cornernote-loopback-v1"
_MAX_METADATA_BYTES = 4096
_MAX_FRAME_BYTES = 65 + MAX_COMMAND_BYTES
_TIMEOUT = 1.5
_SERVER_TIMEOUT = 0.5


@dataclass(frozen=True)
class Endpoint:
    port: int
    token: str = field(repr=False)
    instance: str
    pid: int

    def serialize(self) -> bytes:
        return json.dumps({"protocol": _PROTOCOL, "port": self.port,
                           "token": self.token, "instance": self.instance,
                           "pid": self.pid}, separators=(",", ":")).encode("utf-8")


def _win_private_file(path: Path) -> int:
    """Create a file with a protected DACL granting only this token's user.

    See Microsoft CreateFileW / Creating a DACL documentation. Fail closed
    when the filesystem cannot persist ACLs instead of publishing a secret.
    The returned CRT descriptor owns the Win32 handle.
    """
    import msvcrt
    from ctypes import wintypes

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    pointer = ctypes.c_void_p
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [pointer]
    kernel.LocalFree.restype = pointer
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                        ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                           pointer, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD)]
    advapi.GetTokenInformation.restype = wintypes.BOOL
    advapi.ConvertSidToStringSidW.argtypes = [pointer, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(pointer), pointer
    ]
    advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    kernel.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetVolumePathNameW.restype = wintypes.BOOL
    kernel.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR,
                                            wintypes.DWORD, pointer, pointer,
                                            ctypes.POINTER(wintypes.DWORD),
                                            wintypes.LPWSTR, wintypes.DWORD]
    kernel.GetVolumeInformationW.restype = wintypes.BOOL

    volume = ctypes.create_unicode_buffer(32768)
    flags = wintypes.DWORD()
    if not kernel.GetVolumePathNameW(str(path.resolve()), volume, len(volume)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.GetVolumeInformationW(volume.value, None, 0, None, None,
                                         ctypes.byref(flags), None, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    if not flags.value & 0x00000008:  # FILE_PERSISTENT_ACLS
        raise RuntimeError("CornerNote IPC needs a local filesystem with persistent Windows ACLs")

    class SidAndAttributes(ctypes.Structure):
        _fields_ = [("Sid", pointer), ("Attributes", wintypes.DWORD)]

    class TokenUser(ctypes.Structure):
        _fields_ = [("User", SidAndAttributes)]

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", pointer),
                    ("bInheritHandle", wintypes.BOOL)]

    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.POINTER(SecurityAttributes), wintypes.DWORD,
                                   wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    token = wintypes.HANDLE()
    sid_string = wintypes.LPWSTR()
    descriptor = pointer()
    try:
        if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            raise ctypes.WinError(ctypes.get_last_error())
        needed = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))  # TokenUser
        if not needed.value:
            raise ctypes.WinError(ctypes.get_last_error())
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, 1, buffer, needed, ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.cast(buffer, ctypes.POINTER(TokenUser)).contents.User.Sid
        if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(sid_string)):
            raise ctypes.WinError(ctypes.get_last_error())
        # P disables inherited ACEs. Only this specific user receives access.
        sddl = "D:P(A;;FA;;;" + sid_string.value + ")"
        if not advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(descriptor), None
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        handle = kernel.CreateFileW(str(path), 0x40000000, 0, ctypes.byref(attributes),
                                    1, 0x00000080, None)  # GENERIC_WRITE, CREATE_NEW
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
        except BaseException:
            kernel.CloseHandle(handle)
            raise
    finally:
        if descriptor:
            kernel.LocalFree(descriptor)
        if sid_string:
            kernel.LocalFree(ctypes.cast(sid_string, pointer))
        if token:
            kernel.CloseHandle(token)


def _create_private_file(path: Path) -> int:
    if sys.platform == "win32":
        return _win_private_file(path)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _safe_file_info(path: Path) -> os.stat_result:
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & 0x400
    if not stat.S_ISREG(info.st_mode) or reparse:
        raise RuntimeError(f"Refusing unsafe CornerNote endpoint file: {path}")
    if sys.platform != "win32":
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise RuntimeError(f"CornerNote endpoint file is not private to this user: {path}")
    return info


def read_endpoint(path: str | os.PathLike[str]) -> tuple[Endpoint, os.stat_result]:
    """Read bounded metadata; malformed or unsafe files are never replaced."""
    path = Path(path)
    info = _safe_file_info(path)
    with path.open("rb") as stream:
        if _identity(os.fstat(stream.fileno())) != _identity(info):
            raise RuntimeError(f"CornerNote endpoint changed while opening it: {path}")
        raw = stream.read(_MAX_METADATA_BYTES + 1)
    try:
        if len(raw) > _MAX_METADATA_BYTES:
            raise ValueError("endpoint metadata is too large")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("protocol") != _PROTOCOL:
            raise ValueError("unsupported endpoint protocol")
        port, token = data.get("port"), data.get("token")
        instance, pid = data.get("instance"), data.get("pid")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("invalid local port")
        if type(pid) is not int or pid < 1:
            raise ValueError("invalid daemon PID")
        if not isinstance(token, str) or len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
            raise ValueError("invalid authentication secret")
        if not isinstance(instance, str) or len(instance) != 32 or any(c not in "0123456789abcdef" for c in instance):
            raise ValueError("invalid daemon instance")
    except (ValueError, UnicodeError, TypeError) as exc:
        raise RuntimeError(f"Cannot read CornerNote endpoint {path}: {exc}") from exc
    return Endpoint(port, token, instance, pid), info


def _recv_exact(connection: socket.socket, length: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < length:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("CornerNote IPC read timed out")
        connection.settimeout(remaining)
        chunk = connection.recv(length - len(data))
        if not chunk:
            raise ConnectionError("CornerNote IPC connection closed before a complete response")
        data.extend(chunk)
    return bytes(data)


def _recv_frame(connection: socket.socket, maximum: int, timeout: float) -> bytes:
    deadline = time.monotonic() + timeout
    length = struct.unpack("!I", _recv_exact(connection, 4, deadline))[0]
    if length > maximum:
        raise ValueError("CornerNote IPC frame is too large")
    return _recv_exact(connection, length, deadline)


def _send_frame(connection: socket.socket, payload: bytes) -> None:
    connection.sendall(struct.pack("!I", len(payload)) + payload)


def _request(endpoint: Endpoint, payload: bytes) -> bytes:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(_TIMEOUT)
        client.connect(("127.0.0.1", endpoint.port))
        _send_frame(client, endpoint.token.encode("ascii") + b" " + payload)
        try:
            return _recv_frame(client, MAX_COMMAND_BYTES, _TIMEOUT)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc


def _remove_stale_endpoint(path: Path) -> None:
    try:
        endpoint, info = read_endpoint(path)
    except FileNotFoundError:
        return
    try:
        response = _request(endpoint, b"ping\n")
    except ConnectionRefusedError:
        current = _safe_file_info(path)
        if _identity(current) != _identity(info):
            raise RuntimeError(f"CornerNote endpoint changed during stale-file check: {path}")
        path.unlink()
        return
    except OSError as exc:
        raise RuntimeError(f"Cannot verify existing CornerNote daemon: {exc}") from exc
    if response == b"pong\n":
        raise RuntimeError(f"CornerNote is already running at {path}")
    raise RuntimeError("Existing CornerNote endpoint could not be authenticated; refusing to replace it")


class LoopbackServer:
    """Authenticated blocking transport; ``handler`` runs on its worker thread."""

    def __init__(self, endpoint_path: str | os.PathLike[str], handler: Callable[[bytes], bytes]) -> None:
        self.path = Path(endpoint_path)
        self._handler = handler
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._active: socket.socket | None = None
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._owned_file: os.stat_result | None = None
        self.endpoint: Endpoint | None = None
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _remove_stale_endpoint(self.path)
        staging = self.path.with_name(self.path.name + "." + secrets.token_hex(16) + ".tmp")
        try:
            listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._listener = listener
            if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("127.0.0.1", 0))
            listener.settimeout(0.2)
            listener.listen(8)
            self.endpoint = Endpoint(listener.getsockname()[1], secrets.token_hex(32),
                                     secrets.token_hex(16), os.getpid())
            descriptor = _create_private_file(staging)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(self.endpoint.serialize())
                stream.flush()
                os.fsync(stream.fileno())
            try:
                # A hard link publishes a complete file atomically and refuses
                # an existing destination on both NTFS and POSIX filesystems.
                os.link(staging, self.path)
            except FileExistsError as exc:
                raise RuntimeError(f"Another CornerNote daemon owns {self.path}") from exc
            self._owned_file = self.path.lstat()
            staging.unlink()
            self._thread = threading.Thread(target=self._serve, name="CornerNote IPC", daemon=True)
            self._thread.start()
        except BaseException:
            self.close()
            try:
                staging.unlink()
            except FileNotFoundError:
                pass
            raise

    @property
    def closed(self) -> bool:
        return self._stop.is_set()

    def _serve(self) -> None:
        listener = self._listener
        if listener is None:
            return
        while not self._stop.is_set():
            try:
                connection, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._lock:
                if self._stop.is_set():
                    connection.close()
                    break
                self._active = connection
            try:
                connection.settimeout(_SERVER_TIMEOUT)
                frame = _recv_frame(connection, _MAX_FRAME_BYTES, _SERVER_TIMEOUT)
                expected = self.endpoint.token.encode("ascii") if self.endpoint else b""
                token, separator, payload = frame.partition(b" ")
                if not separator or not hmac.compare_digest(token, expected):
                    response = b"error: authentication failed\n"
                elif payload == b"ping\n":
                    response = b"pong\n"
                elif self._stop.is_set():
                    response = b"error: daemon is closing\n"
                else:
                    try:
                        response = self._handler(payload)
                    except Exception:
                        _LOG.exception("CornerNote local command failed")
                        response = b"error: command failed\n"
                    if not isinstance(response, bytes):
                        response = b"error: invalid command response\n"
                connection.settimeout(_SERVER_TIMEOUT)
                _send_frame(connection, response[:MAX_COMMAND_BYTES])
            except (OSError, ValueError):
                pass
            finally:
                with self._lock:
                    if self._active is connection:
                        self._active = None
                connection.close()

    def close(self) -> None:
        """Cancel IO and remove only this instance's endpoint metadata."""
        if self._stop.is_set():
            return
        self._stop.set()
        with self._lock:
            active, self._active = self._active, None
        for connection in (active, self._listener):
            if connection is not None:
                try:
                    connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                connection.close()
        self._listener = None
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        owned, self._owned_file = self._owned_file, None
        if owned is not None:
            try:
                endpoint, info = read_endpoint(self.path)
                if _identity(info) == _identity(owned) and endpoint == self.endpoint:
                    self.path.unlink()
            except FileNotFoundError:
                pass
            except RuntimeError:
                # Preserve replacements, including an unrelated regular file.
                pass


def send_command(endpoint_path: str | os.PathLike[str], command: str = "toggle") -> None:
    """Authenticate against a private endpoint and send a bounded command."""
    payload = (command + "\n").encode("utf-8")
    if len(payload) > MAX_COMMAND_BYTES:
        raise ValueError("CornerNote IPC command is too large")
    endpoint, _info = read_endpoint(endpoint_path)
    response = _request(endpoint, payload)
    if response != b"ok\n":
        raise RuntimeError(response.decode("utf-8", "replace").strip() or "daemon did not acknowledge command")


def start_server(
    endpoint_path: str | os.PathLike[str], on_toggle: Callable[[], None], *,
    on_show: Callable[[], None] | None = None, glib: Any = None,
) -> Any:
    """Create the GTK adapter without importing GLib in CLI clients."""
    from windows_glib import start_server as start_glib_server
    return start_glib_server(endpoint_path, on_toggle, on_show=on_show, glib=glib)
