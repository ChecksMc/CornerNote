"""The CLI and GTK frontend select the same native host services."""

from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import runtime


@pytest.mark.parametrize("platform,transport,lifecycle", [
    ("win32", "windows_ipc", "windows_glib"),
    ("linux", "ipc_glib", "linux_glib"),
])
def test_native_services_share_endpoint_callbacks_and_lifecycle(platform, transport, lifecycle):
    ipc_service = SimpleNamespace(start_server=Mock(), send_command=Mock())
    events = SimpleNamespace(watch_suspend_resume=Mock(), install_shutdown_signals=Mock())
    modules = {transport: ipc_service, lifecycle: events}
    if platform == "linux":
        modules["ipc"] = ipc_service
    toggle, show, sleep, shutdown = Mock(), Mock(), Mock(), Mock()
    with patch.object(runtime.sys, "platform", platform), patch.dict(sys.modules, modules):
        runtime.send_command("endpoint", "show")
        runtime.start_server("endpoint", toggle, on_show=show)
        runtime.watch_suspend_resume(sleep)
        runtime.install_shutdown_signals(shutdown)
    ipc_service.send_command.assert_called_once_with("endpoint", "show")
    ipc_service.start_server.assert_called_once_with("endpoint", toggle, on_show=show)
    events.watch_suspend_resume.assert_called_once_with(sleep)
    events.install_shutdown_signals.assert_called_once_with(shutdown)
