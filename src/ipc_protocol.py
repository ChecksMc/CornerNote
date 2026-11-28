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


def dispatch_command(payload: bytes, on_toggle: Callable[[], None]) -> bytes:
    """Dispatch one bounded command and return its wire-format acknowledgement."""
    if len(payload) <= MAX_COMMAND_BYTES and payload.decode("utf-8", "replace").strip() == "toggle":
        on_toggle()
        return b"ok\n"
    return b"error: unsupported command\n"
