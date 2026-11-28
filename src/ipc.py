"""Local command protocol and Unix socket transport, independent of a UI loop.

The GTK integration lives in ``ipc_glib``. Other event loops can watch a
``CommandServer`` descriptor and call ``handle_ready`` without importing GTK
or GLib. Other OS transports can import ``ipc_protocol`` directly; the public
protocol names remain re-exported here for compatibility.
"""

from __future__ import annotations

import errno
import logging
import os
import socket
import stat
from pathlib import Path
from typing import Callable

from ipc_protocol import CommandServer, MAX_COMMAND_BYTES, dispatch_command


_LOG = logging.getLogger(__name__)


def _socket_info(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise RuntimeError(f"Refusing to replace unsafe socket path: {path}")
    return info


def _same_endpoint(info: os.stat_result, expected: os.stat_result) -> bool:
    return (info.st_dev, info.st_ino, info.st_uid, stat.S_IFMT(info.st_mode)) == (
        expected.st_dev, expected.st_ino, expected.st_uid, stat.S_IFMT(expected.st_mode)
    )


def _remove_stale_endpoint(path: Path) -> None:
    """Replace only a refused, same-user socket; keep any live daemon intact."""
    info = _socket_info(path)
    if info is None:
        return
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.2)
        try:
            probe.connect(os.fspath(path))
        except OSError as exc:
            if exc.errno not in (errno.ECONNREFUSED, errno.ENOENT):
                raise RuntimeError(f"Cannot verify existing daemon socket: {path}: {exc}") from exc
        else:
            raise RuntimeError(f"CornerNote is already running at {path}")
    current = _socket_info(path)
    if current is None:
        return
    if not _same_endpoint(current, info):
        raise RuntimeError(f"Socket path changed while checking it: {path}")
    path.unlink()


class UnixSocketServer:
    """Private Unix socket with explicit descriptor and endpoint ownership."""

    def __init__(
        self, socket_path: str | os.PathLike[str], on_toggle: Callable[[], None],
        *, on_show: Callable[[], None] | None = None,
    ) -> None:
        self.path = Path(socket_path)
        self._on_toggle = on_toggle
        self._on_show = on_show
        self._socket: socket.socket | None = None
        self._endpoint: os.stat_result | None = None
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _remove_stale_endpoint(self.path)
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._socket.setblocking(False)
            self._socket.bind(os.fspath(self.path))
            self._endpoint = _socket_info(self.path)
            if self._endpoint is None:
                raise RuntimeError(f"Socket path disappeared after binding: {self.path}")
            os.chmod(self.path, 0o600, follow_symlinks=False)
            current = _socket_info(self.path)
            if current is None or not _same_endpoint(current, self._endpoint):
                raise RuntimeError(f"Socket path changed after binding: {self.path}")
            self._socket.listen(8)
        except BaseException:
            self.close()
            raise

    @property
    def closed(self) -> bool:
        return self._socket is None

    def fileno(self) -> int:
        return self._socket.fileno() if self._socket is not None else -1

    def handle_ready(self) -> None:
        """Handle one local command with bounded read time and response size."""
        if self._socket is None:
            return
        try:
            connection, _ = self._socket.accept()
        except BlockingIOError:
            return
        try:
            connection.settimeout(0.2)
            payload = connection.recv(MAX_COMMAND_BYTES + 1)
            try:
                response = dispatch_command(payload, self._on_toggle, self._on_show)
            except Exception:
                _LOG.exception("CornerNote IPC command failed")
                response = b"error: command failed\n"
            connection.sendall(response)
        except OSError:
            # A disconnected or stalled client must not remove the daemon watch.
            pass
        finally:
            connection.close()

    def close(self) -> None:
        """Close once, removing the pathname only while it is still ours."""
        server, self._socket = self._socket, None
        try:
            if server is not None:
                server.close()
        finally:
            endpoint, self._endpoint = self._endpoint, None
            if endpoint is not None:
                try:
                    current = self.path.lstat()
                    if _same_endpoint(current, endpoint):
                        self.path.unlink()
                except FileNotFoundError:
                    pass


def send_command(socket_path: str | os.PathLike[str], command: str = "toggle") -> None:
    """Send a command and raise when the daemon is unavailable or rejects it."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(1.5)
        client.connect(os.fspath(socket_path))
        client.sendall((command + "\n").encode("utf-8"))
        response = client.recv(MAX_COMMAND_BYTES).decode("utf-8", "replace").strip()
        if response != "ok":
            raise RuntimeError(response or "daemon did not acknowledge command")
