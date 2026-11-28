"""Startup commands persist preferences without contacting a live daemon."""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
loader = importlib.machinery.SourceFileLoader("cornernote_startup_cli", str(ROOT / "corner-note"))
spec = importlib.util.spec_from_loader(loader.name, loader)
cli = importlib.util.module_from_spec(spec)
loader.exec_module(cli)


def run_cli(arguments, manager, config_path):
    output, errors = io.StringIO(), io.StringIO()
    with patch.object(sys, "argv", ["corner-note", *arguments]), \
            patch.object(cli, "AutostartManager", return_value=manager), \
            patch.dict(cli.os.environ, {"CORNERNOTE_CONFIG": str(config_path)}), \
            patch.object(cli, "send_command") as send, \
            patch.object(cli, "launch") as launch, \
            contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        result = cli.main()
    send.assert_not_called()
    launch.assert_not_called()
    return result, output.getvalue(), errors.getvalue()


def test_status_works_without_loading_or_creating_config(tmp_path):
    manager = Mock()
    manager.get_status.return_value = SimpleNamespace(enabled=True, available=True, detail="Enabled at login.")
    path = tmp_path / "config.json"
    result, output, error = run_cli(["autostart", "status"], manager, path)
    assert result == 0 and not error
    assert "enabled" in output
    assert not path.exists()
    manager.set_enabled.assert_not_called()


@pytest.mark.parametrize("action,desired", [("enable", True), ("disable", False)])
def test_successful_change_preserves_config_and_records_preference(tmp_path, action, desired):
    manager = Mock()
    manager.set_enabled.return_value = SimpleNamespace(enabled=desired, available=True, detail="Changed for next login.")
    path = tmp_path / "config.json"
    path.write_text('{"note_filename":"Keep.md","future_option":7}', encoding="utf-8")
    result, _, error = run_cli(["autostart", action], manager, path)
    assert result == 0 and not error
    manager.set_enabled.assert_called_once_with(desired)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["autostart"] is desired
    assert saved["note_filename"] == "Keep.md"
    assert saved["future_option"] == 7


def test_failed_os_change_keeps_previous_preference(tmp_path):
    manager = Mock()
    manager.set_enabled.side_effect = RuntimeError("service could not be changed")
    path = tmp_path / "config.json"
    path.write_text('{"autostart":true}', encoding="utf-8")
    before = path.read_bytes()
    result, _, error = run_cli(["autostart", "disable"], manager, path)
    assert result == 1 and "could not be changed" in error
    assert path.read_bytes() == before


def test_persistence_error_reports_that_startup_already_changed(tmp_path):
    manager = Mock()
    manager.set_enabled.return_value = SimpleNamespace(enabled=False, available=True, detail="Disabled")
    with patch.object(cli, "save_config", side_effect=OSError("read-only config")):
        result, _, error = run_cli(["autostart", "disable"], manager, tmp_path / "config.json")
    assert result == 1
    assert "Startup changed" in error and "read-only config" in error
