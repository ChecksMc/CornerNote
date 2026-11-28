"""Desktop launches can start a daemon without loading GTK or toggling it shut."""

from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import launcher


def test_launch_existing_daemon_shows_without_starting_another(tmp_path):
    with patch.object(launcher.runtime, "send_command") as send, \
            patch.object(launcher.subprocess, "Popen") as spawn:
        launcher.launch({"socket_path": "endpoint"}, tmp_path / "config.json")
    send.assert_called_once_with("endpoint", "show")
    spawn.assert_not_called()
    assert not (tmp_path / "daemon.log").exists()


def test_launch_starts_daemon_preserving_config_override_and_opens_it(tmp_path):
    destination = tmp_path / "config with spaces.json"
    with patch.object(launcher.runtime, "send_command", side_effect=[FileNotFoundError(), None]) as send, \
            patch.object(launcher.subprocess, "Popen") as spawn, \
            patch.object(launcher.sys, "platform", "linux"):
        launcher.launch({"socket_path": "endpoint"}, destination)
    assert send.call_args_list[1].args == ("endpoint", "show")
    spawn.assert_called_once()
    options = spawn.call_args.kwargs
    assert options["env"]["CORNERNOTE_CONFIG"] == str(destination)
    assert options["start_new_session"] is True
    assert options["stdin"] == subprocess.DEVNULL
    assert spawn.call_args.args[0][-1].endswith("main.py")
    assert (tmp_path / "daemon.log").is_file()


def test_windows_launch_uses_windowed_interpreter_and_no_console(tmp_path):
    python = tmp_path / "python.exe"
    pythonw = tmp_path / "pythonw.exe"
    pythonw.touch()
    with patch.object(launcher.sys, "platform", "win32"), \
            patch.object(launcher.sys, "executable", str(python)), \
            patch.object(launcher.runtime, "send_command", side_effect=[ConnectionRefusedError(), None]), \
            patch.object(launcher.subprocess, "Popen") as spawn:
        launcher.launch({"socket_path": "endpoint"}, tmp_path / "config.json")
    assert spawn.call_args.args[0][0] == str(pythonw)
    assert spawn.call_args.kwargs["creationflags"] != 0
    assert "start_new_session" not in spawn.call_args.kwargs


def test_protocol_or_auth_errors_do_not_spawn_a_second_daemon(tmp_path):
    with patch.object(launcher.runtime, "send_command", side_effect=RuntimeError("authentication failed")), \
            patch.object(launcher.subprocess, "Popen") as spawn:
        with pytest.raises(RuntimeError, match="authentication failed"):
            launcher.launch({"socket_path": "endpoint"}, tmp_path / "config.json")
    spawn.assert_not_called()


@pytest.mark.parametrize("failure", [PermissionError("private endpoint"), TimeoutError("busy daemon")])
def test_access_errors_or_a_busy_daemon_do_not_trigger_another_process(tmp_path, failure):
    with patch.object(launcher.runtime, "send_command", side_effect=failure), \
            patch.object(launcher.subprocess, "Popen") as spawn:
        with pytest.raises(type(failure)):
            launcher.launch({"socket_path": "endpoint"}, tmp_path / "config.json")
    spawn.assert_not_called()


def test_failed_daemon_reports_log_location_without_killing_another_instance(tmp_path):
    process = Mock()
    process.poll.return_value = 1
    with patch.object(launcher.runtime, "send_command", side_effect=ConnectionRefusedError()), \
            patch.object(launcher.subprocess, "Popen", return_value=process), \
            patch.object(launcher.time, "monotonic", side_effect=[0, 0.6, 0.6]):
        with pytest.raises(RuntimeError, match="daemon.log"):
            launcher.launch({"socket_path": "endpoint"}, tmp_path / "config.json")
    process.terminate.assert_not_called()


def test_unresponsive_daemon_times_out_without_terminating_it(tmp_path):
    process = Mock()
    process.poll.return_value = None
    with patch.object(launcher.runtime, "send_command", side_effect=ConnectionRefusedError()), \
            patch.object(launcher.subprocess, "Popen", return_value=process), \
            patch.object(launcher.time, "monotonic", side_effect=[0, 10]):
        with pytest.raises(RuntimeError, match="did not become ready"):
            launcher.launch({"socket_path": "endpoint"}, tmp_path / "config.json")
    process.terminate.assert_not_called()
