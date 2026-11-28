"""Select host services without importing GTK in the command-line client."""

from __future__ import annotations

import os
import sys
from typing import Callable

from host_contract import Subscription


def send_command(endpoint: str | os.PathLike[str], command: str = "toggle") -> None:
    if sys.platform == "win32":
        from windows_ipc import send_command as send
    else:
        from ipc import send_command as send
    send(endpoint, command)


def start_server(
    endpoint: str | os.PathLike[str], on_toggle: Callable[[], None], *,
    on_show: Callable[[], None] | None = None,
) -> Subscription:
    if sys.platform == "win32":
        from windows_ipc import start_server as start
    else:
        from ipc_glib import start_server as start
    return start(endpoint, on_toggle, on_show=on_show)


def watch_suspend_resume(on_sleep_changed: Callable[[bool], None]) -> Subscription:
    if sys.platform == "win32":
        from windows_glib import watch_suspend_resume as watch
    else:
        from linux_glib import watch_suspend_resume as watch
    return watch(on_sleep_changed)


def install_shutdown_signals(callback: Callable[[], None]) -> Subscription:
    if sys.platform == "win32":
        from windows_glib import install_shutdown_signals as install
    else:
        from linux_glib import install_shutdown_signals as install
    return install(callback)


def startup_instructions() -> str:
    if sys.platform == "win32":
        return "Open CornerNote from the Start menu, or run corner-note launch."
    return "Run corner-note launch, or start your installed cornernote service."
