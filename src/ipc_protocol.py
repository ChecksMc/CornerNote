"""CornerNote command protocol and server contract without OS or UI imports."""

from __future__ import annotations

from typing import Callable, Protocol


MAX_COMMAND_BYTES = 128


class CommandServer(Protocol):
    """Readiness-driven server contract owned by its event-loop adapter."""

    @property
    def closed(self) -> bool: ...

    def fileno(self) -> int: ...

    def handle_ready(self) -> None: ...

    def close(self) -> None: ...


def dispatch_command(
    payload: bytes, on_toggle: Callable[[], None], on_show: Callable[[], None] | None = None,
) -> bytes:
    """Dispatch one bounded command and return its wire-format acknowledgement."""
    command = payload.decode("utf-8", "replace").strip()
    handler = on_toggle if command == "toggle" else on_show if command == "show" else None
    if len(payload) <= MAX_COMMAND_BYTES and handler is not None:
        handler()
        return b"ok\n"
    return b"error: unsupported command\n"
