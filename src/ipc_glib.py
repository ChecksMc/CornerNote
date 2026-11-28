"""GLib event-loop adapter for CornerNote's local command server."""

from __future__ import annotations

import logging
import os
from typing import Any, Callable

from ipc_protocol import CommandServer


_LOG = logging.getLogger(__name__)


class GLibServer:
    """Own a GLib watch, its channel reference, and its command transport."""

    def __init__(self, server: CommandServer, glib: Any) -> None:
        self._server = server
        self._glib = glib
        self._channel: Any = None
        self._watch_id: int | None = None
        self._closed = False
        try:
            self._channel = glib.IOChannel.unix_new(server.fileno())
            # The transport owns the fd. Dropping the channel after removing
            # its watch releases GLib's resources without closing that fd twice.
            self._channel.set_close_on_unref(False)
            self._channel.set_encoding(None)
            self._channel.set_buffered(False)
            self._watch_id = glib.io_add_watch(
                self._channel, glib.PRIORITY_DEFAULT,
                glib.IO_IN | glib.IO_HUP | glib.IO_ERR | glib.IO_NVAL,
                self._accept_ready,
            )
        except BaseException:
            self.close()
            raise

    @property
    def closed(self) -> bool:
        return self._closed

    def _accept_ready(self, _channel: Any, condition: Any) -> bool:
        if self._closed:
            return self._glib.SOURCE_REMOVE
        if condition & (self._glib.IO_HUP | self._glib.IO_ERR | self._glib.IO_NVAL):
            # This callback's return removes the current source, so close()
            # must not try to remove the same source a second time.
            self._watch_id = None
            self.close()
            return self._glib.SOURCE_REMOVE
        try:
            self._server.handle_ready()
        except Exception:
            _LOG.exception("CornerNote IPC watch failed")
            self._watch_id = None
            self.close()
            return self._glib.SOURCE_REMOVE
        return self._glib.SOURCE_REMOVE if self._closed else self._glib.SOURCE_CONTINUE

    def close(self) -> None:
        """Remove callbacks before releasing the transport and owned endpoint."""
        if self._closed:
            return
        self._closed = True
        watch_id, self._watch_id = self._watch_id, None
        try:
            if watch_id is not None:
                self._glib.source_remove(watch_id)
        finally:
            self._channel = None
            self._server.close()


def start_server(
    socket_path: str | os.PathLike[str],
    on_toggle: Callable[[], None],
    *,
    on_show: Callable[[], None] | None = None,
    glib: Any = None,
    transport_factory: Callable[
        [str | os.PathLike[str], Callable[[], None]], CommandServer
    ] | None = None,
) -> GLibServer:
    """Register a command transport, lazily defaulting to UnixSocketServer.

    Alternate transports supply the same descriptor/readiness/close contract;
    the GLib adapter does not need their OS-specific implementation details.
    """
    if glib is None:
        from gi.repository import GLib
        glib = GLib
    if transport_factory is None:
        from ipc import UnixSocketServer
        transport_factory = UnixSocketServer
    server = (
        transport_factory(socket_path, on_toggle)
        if on_show is None else transport_factory(socket_path, on_toggle, on_show=on_show)
    )
    return GLibServer(server, glib)
