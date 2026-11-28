"""Experimental Windows GTK lifecycle and main-thread IPC dispatch.

Blocking socket work is owned by windows_ipc. Workers enqueue GLib idle work;
only the GUI thread invokes editor callbacks. Windows power notifications are
not implemented, so the suspend subscription intentionally reports no events.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
import signal
import threading
from typing import Any, Callable

from ipc_protocol import dispatch_command


_LOG = logging.getLogger(__name__)
_DISPATCH_TIMEOUT = 1.0


@dataclass
class _Pending:
    payload: bytes
    event: threading.Event = field(default_factory=threading.Event)
    response: bytes = b"error: daemon is closing\n"
    source: int | None = None


class WindowsServer:
    """Own the authenticated transport and all queued GUI commands."""

    def __init__(
        self, endpoint_path: str | os.PathLike[str], on_toggle: Callable[[], None],
        glib: Any, *, on_show: Callable[[], None] | None = None,
        transport_factory: Any = None,
    ) -> None:
        self._glib = glib
        self._on_toggle = on_toggle
        self._on_show = on_show
        self._lock = threading.RLock()
        self._pending: dict[int, _Pending] = {}
        self._sequence = 0
        self._closed = False
        self._transport: Any = None
        if transport_factory is None:
            from windows_ipc import LoopbackServer
            transport_factory = LoopbackServer
        try:
            self._transport = transport_factory(endpoint_path, self._dispatch)
        except BaseException:
            self.close()
            raise

    @property
    def closed(self) -> bool:
        return self._closed

    def _dispatch(self, payload: bytes) -> bytes:
        job = _Pending(payload)
        with self._lock:
            if self._closed:
                return job.response
            self._sequence += 1
            sequence = self._sequence
            self._pending[sequence] = job
            try:
                job.source = self._glib.idle_add(self._run_command, sequence)
            except Exception:
                self._pending.pop(sequence, None)
                _LOG.exception("Cannot schedule CornerNote Windows IPC command")
                return b"error: command scheduling failed\n"
        if not job.event.wait(_DISPATCH_TIMEOUT):
            with self._lock:
                if not job.event.is_set():
                    self._pending.pop(sequence, None)
                    if job.source is not None:
                        self._glib.source_remove(job.source)
                    job.response = b"error: command timed out\n"
                    job.event.set()
        return job.response

    def _run_command(self, sequence: int) -> bool:
        with self._lock:
            job = self._pending.get(sequence)
            if job is None:
                return self._glib.SOURCE_REMOVE
            job.source = None
            if self._closed:
                self._pending.pop(sequence, None)
                job.event.set()
                return self._glib.SOURCE_REMOVE
        try:
            response = dispatch_command(job.payload, self._on_toggle, self._on_show)
        except Exception:
            _LOG.exception("CornerNote Windows IPC command failed")
            response = b"error: command failed\n"
        finally:
            with self._lock:
                self._pending.pop(sequence, None)
                # A timeout or close may already have released the worker
                # while a slow UI callback was executing. Preserve that reply.
                if not job.event.is_set():
                    job.response = response
                    job.event.set()
        return self._glib.SOURCE_REMOVE

    def close(self) -> None:
        """Remove GUI callbacks, release waiting clients, then stop transport."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            pending, self._pending = self._pending, {}
            for job in pending.values():
                if job.source is not None:
                    self._glib.source_remove(job.source)
                job.event.set()
        transport, self._transport = self._transport, None
        if transport is not None:
            transport.close()


def start_server(
    endpoint_path: str | os.PathLike[str], on_toggle: Callable[[], None], *,
    on_show: Callable[[], None] | None = None, glib: Any = None,
) -> WindowsServer:
    if glib is None:
        from gi.repository import GLib
        glib = GLib
    return WindowsServer(endpoint_path, on_toggle, glib, on_show=on_show)


class SleepMonitor:
    """No-op subscription until native Windows power events are implemented."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


def watch_suspend_resume(
    on_sleep_changed: Callable[[bool], None], **_options: Any
) -> SleepMonitor:
    return SleepMonitor()


class ShutdownSignals:
    """Bridge supported Python signals to one main-loop shutdown callback."""

    def __init__(self, callback: Callable[[], None], glib: Any) -> None:
        self._callback: Callable[[], None] | None = callback
        self._glib = glib
        self._closed = False
        self._pending = False
        self._previous: dict[int, Any] = {}
        self._source: int | None = None

        def received(_signum: int, _frame: Any) -> None:
            # Python signal handlers must not acquire a thread lock or call GTK.
            if not self._closed:
                self._pending = True

        self._signal_handler = received
        try:
            signums = {signal.SIGINT, signal.SIGTERM}
            if hasattr(signal, "SIGBREAK"):
                signums.add(signal.SIGBREAK)
            for signum in signums:
                self._previous[signum] = signal.signal(signum, received)
            # Returning to Python periodically lets it execute pending Windows
            # signal handlers even while GTK spends its time in native code.
            self._source = glib.timeout_add(200, self._poll)
        except BaseException:
            self.close()
            raise

    @property
    def closed(self) -> bool:
        return self._closed

    def _poll(self) -> bool:
        if self._closed:
            return self._glib.SOURCE_REMOVE
        if not self._pending:
            return self._glib.SOURCE_CONTINUE
        self._source = None  # This callback removes its own executing source.
        callback = self._callback
        self.close()
        if callback is not None:
            callback()
        return self._glib.SOURCE_REMOVE

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        source, self._source = self._source, None
        self._callback = None
        if source is not None:
            self._glib.source_remove(source)
        previous, self._previous = self._previous, {}
        for signum, handler in previous.items():
            if signal.getsignal(signum) is self._signal_handler:
                signal.signal(signum, handler)


def install_shutdown_signals(
    callback: Callable[[], None], *, glib: Any = None
) -> ShutdownSignals:
    if glib is None:
        from gi.repository import GLib
        glib = GLib
    return ShutdownSignals(callback, glib)
