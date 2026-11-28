"""Login integration changes use isolated paths and never control a live daemon."""

import base64
import configparser
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import autostart


def result(code=0, output="", error=""):
    return SimpleNamespace(returncode=code, stdout=output, stderr=error)


@pytest.fixture
def linux(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart.shutil, "which", lambda *_args, **_kwargs: None)
    runner = Mock(side_effect=AssertionError("Unexpected native process"))
    manager = autostart.AutostartManager(
        platform="linux", environ={"PATH": "", "XDG_CONFIG_HOME": str(tmp_path / "config")},
        home=tmp_path / "home", run=runner,
    )
    return manager, runner


def put_entry(manager, *, hidden=False):
    manager.entry.parent.mkdir(parents=True, exist_ok=True)
    content = (
        '# Preserve this comment\r\n[Desktop Entry]\r\nType=Application\r\n'
        'Name=CornerNote daemon\r\nExec="/installed source/daemon with spaces" --existing\r\n'
        f"Hidden={'true' if hidden else 'false'}\r\n"
        '[Other Section]\r\nKeep=this value\r\n'
    ).encode()
    manager.entry.write_bytes(content)
    return content


def is_hidden(manager):
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(manager.entry.read_text())
    return parser.getboolean("Desktop Entry", "Hidden", fallback=False)


def add_service(manager, monkeypatch, *, enabled=False, failure=None):
    manager.unit.parent.mkdir(parents=True, exist_ok=True)
    manager.unit.write_text("[Unit]\nDescription=CornerNote\n[Install]\nWantedBy=graphical-session.target\n")
    monkeypatch.setattr(autostart.shutil, "which", lambda name, **_kwargs: "/fake/systemctl" if name == "systemctl" else None)
    state = {"enabled": enabled}
    calls = []

    def run(arguments, **options):
        calls.append((arguments, options))
        assert options["timeout"] == 8
        assert not any(argument in {"--now", "start", "stop", "restart", "try-restart"} for argument in arguments)
        if "is-enabled" in arguments:
            return result(0 if state["enabled"] else 1, "enabled\n" if state["enabled"] else "disabled\n")
        operation = arguments[-2]
        assert operation in {"enable", "disable"}
        assert "--no-reload" in arguments
        if operation == "enable" and manager.entry.exists():
            assert is_hidden(manager), "Desktop autostart must be disabled before changing service startup"
        if failure:
            return result(1, error=failure)
        state["enabled"] = operation == "enable"
        return result()

    manager._run = run
    return state, calls


def test_status_reads_login_entry_and_disable_preserves_its_command(linux):
    manager, runner = linux
    original = put_entry(manager)
    assert manager.get_status().enabled

    status = manager.set_enabled(False)

    assert not status.enabled
    assert status.available
    content = manager.entry.read_bytes()
    assert b'Exec="/installed source/daemon with spaces" --existing\r\n' in content
    assert b"# Preserve this comment\r\n" in content
    assert b"[Other Section]\r\nKeep=this value\r\n" in content
    assert content == original.replace(b"Hidden=false", b"Hidden=true")
    runner.assert_not_called()
    manager.set_enabled(True)
    assert manager.entry.read_bytes() == original


def test_status_follows_actual_entry_changes_instead_of_saved_preference(linux):
    manager, _ = linux
    put_entry(manager, hidden=True)
    assert not manager.get_status().enabled
    manager.entry.write_bytes(manager.entry.read_bytes().replace(b"Hidden=true", b"Hidden=false"))
    assert manager.get_status().enabled


def test_service_enable_uses_existing_disabled_unit_when_no_xdg_route_exists(linux, monkeypatch):
    manager, _ = linux
    state, calls = add_service(manager, monkeypatch)

    status = manager.set_enabled(True)

    assert status.enabled and status.available
    assert state["enabled"]
    assert not manager.entry.exists()
    commands = [arguments for arguments, _ in calls if "is-enabled" not in arguments]
    assert commands == [["/fake/systemctl", "--user", "--no-reload", "enable", "cornernote.service"]]


def test_existing_xdg_route_is_retained_instead_of_a_disabled_old_service(linux, monkeypatch):
    manager, _ = linux
    original = put_entry(manager, hidden=True)
    state, calls = add_service(manager, monkeypatch, enabled=False)

    status = manager.set_enabled(True)

    assert status.enabled and status.available
    assert not state["enabled"]
    assert not is_hidden(manager)
    assert manager.entry.read_bytes() == original.replace(b"Hidden=true", b"Hidden=false")
    assert not any("enable" in arguments for arguments, _ in calls)


def test_enabling_active_service_hides_duplicate_xdg_entry(linux, monkeypatch):
    manager, _ = linux
    put_entry(manager)
    state, _ = add_service(manager, monkeypatch, enabled=True)

    assert manager.set_enabled(True).enabled
    assert state["enabled"]
    assert is_hidden(manager)


def test_disable_turns_off_both_installed_mechanisms_without_stopping_daemon(linux, monkeypatch):
    manager, _ = linux
    put_entry(manager)
    state, calls = add_service(manager, monkeypatch, enabled=True)

    status = manager.set_enabled(False)

    assert not status.enabled
    assert not state["enabled"]
    assert is_hidden(manager)
    assert any("disable" in arguments for arguments, _ in calls)


@pytest.mark.parametrize("enable", [False, True])
def test_systemctl_failure_restores_original_entry_and_reports_error(linux, monkeypatch, enable):
    manager, _ = linux
    original = put_entry(manager, hidden=False)
    state, _ = add_service(manager, monkeypatch, enabled=True, failure="permission denied")

    with pytest.raises(autostart.AutostartError, match="permission denied"):
        manager.set_enabled(enable)

    assert manager.entry.read_bytes() == original
    assert state["enabled"]
    assert not list(manager.entry.parent.glob(".cornernote-autostart-*"))


def test_missing_user_manager_does_not_prevent_xdg_management(linux):
    manager, _ = linux
    put_entry(manager)
    manager._run = Mock(side_effect=subprocess.TimeoutExpired("systemctl", 8))
    assert manager.set_enabled(False).enabled is False
    assert manager.set_enabled(True).enabled is True


def test_missing_systemctl_refuses_to_claim_enabled_service_was_disabled(linux):
    manager, _ = linux
    put_entry(manager)
    link = manager.unit.parent / "graphical-session.target.wants" / manager.unit.name
    link.parent.mkdir(parents=True)
    # A regular unit in a .wants directory is also a systemd dependency.
    link.write_text("[Service]\nExecStart=/installed/daemon\n")
    before = manager.entry.read_bytes()
    status = manager.get_status()
    assert status.enabled and not status.available

    with pytest.raises(autostart.AutostartError, match="systemctl"):
        manager.set_enabled(False)

    assert manager.entry.read_bytes() == before


def test_xdg_can_be_created_from_installed_launcher_with_literal_special_paths(linux):
    manager, runner = linux
    manager.daemon = manager.home / ".local/bin/CornerNote $notes %stuff% `name`"
    manager.daemon.parent.mkdir(parents=True)
    manager.daemon.touch()

    assert manager.set_enabled(True).enabled

    text = manager.entry.read_text()
    assert '\\$notes' in text
    assert '%%stuff%%' in text
    assert '\\`name\\`' in text
    assert 'Exec="' in text
    runner.assert_not_called()


def test_gnome_disabled_flag_is_restored_without_modifying_exec(linux):
    manager, _ = linux
    put_entry(manager)
    manager.entry.write_bytes(manager.entry.read_bytes().replace(b"Hidden=false", b"X-GNOME-Autostart-enabled=false"))
    assert not manager.get_status().enabled
    assert manager.set_enabled(True).enabled
    assert b"X-GNOME-Autostart-enabled=true" in manager.entry.read_bytes()


def test_failed_atomic_write_preserves_entry_and_removes_tempfile(linux, monkeypatch):
    manager, _ = linux
    original = put_entry(manager)
    monkeypatch.setattr(autostart.os, "replace", Mock(side_effect=OSError("disk unavailable")))

    with pytest.raises(autostart.AutostartError, match="disk unavailable"):
        manager.set_enabled(False)

    assert manager.entry.read_bytes() == original
    entries = list(manager.entry.parent.iterdir())
    assert len(entries) == 1
    assert os.path.samefile(entries[0], manager.entry)


def test_missing_installation_is_actionable_and_does_not_edit_wm_configuration(linux):
    manager, runner = linux
    wm_config = manager.config_home / "sway/config"
    wm_config.parent.mkdir(parents=True)
    wm_config.write_text("exec cornernote-daemon\n")
    status = manager.get_status()
    assert not status.enabled and not status.available
    assert "install.sh" in status.detail

    with pytest.raises(autostart.AutostartError, match="install.sh"):
        manager.set_enabled(True)

    assert wm_config.read_text() == "exec cornernote-daemon\n"
    assert not manager.entry.exists()
    runner.assert_not_called()


@pytest.fixture
def windows(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart.shutil, "which", lambda name, **_kwargs: "/fake/powershell.exe" if name == "powershell.exe" else None)
    runner = Mock()
    manager = autostart.AutostartManager(
        platform="win32", environ={"APPDATA": str(tmp_path / "Roaming"), "LOCALAPPDATA": str(tmp_path / "Local"), "PATH": ""},
        home=tmp_path / "home", run=runner,
    )
    repository = tmp_path / "source ' & % spaces"
    (repository / "src").mkdir(parents=True)
    (repository / "src/main.py").touch()
    runtime = tmp_path / "MSYS2 runtime/ucrt64/bin"
    runtime.mkdir(parents=True)
    (runtime / "pythonw.exe").touch()
    payload = base64.b64encode(json.dumps({"repository": str(repository), "ucrt_bin": str(runtime)}).encode()).decode()
    manager.bootstrap.parent.mkdir(parents=True)
    manager.bootstrap.write_text(f'import base64\nsettings = base64.b64decode("{payload}")\n')
    return manager, runner, repository, runtime


def test_windows_enables_daemon_shortcut_using_installed_runtime_and_literal_paths(windows):
    manager, runner, repository, runtime = windows

    def create(arguments, **options):
        assert options["timeout"] == 8
        assert arguments[:4] == ["/fake/powershell.exe", "-NoProfile", "-NonInteractive", "-Command"]
        script = arguments[4]
        environment = options["env"]
        assert '" --daemon' in script
        assert " launch" not in script
        assert str(repository) not in script
        assert environment["CORNERNOTE_AUTOSTART_REPOSITORY"] == str(repository)
        assert environment["CORNERNOTE_AUTOSTART_TARGET"] == str(runtime / "pythonw.exe")
        assert environment["CORNERNOTE_AUTOSTART_BOOTSTRAP"] == str(manager.bootstrap)
        manager.startup.parent.mkdir(parents=True)
        manager.startup.write_text("fake shortcut")
        return result()

    runner.side_effect = create
    assert not manager.get_status().enabled
    status = manager.set_enabled(True)
    assert status.enabled and status.available
    runner.assert_called_once()


def test_windows_disable_removes_only_own_shortcut_without_powershell(windows, monkeypatch):
    manager, runner, _, _ = windows
    manager.startup.parent.mkdir(parents=True)
    manager.startup.write_text("CornerNote")
    other = manager.startup.with_name("Other program.lnk")
    other.write_text("Keep")
    monkeypatch.setattr(autostart.shutil, "which", lambda *_args, **_kwargs: None)

    assert manager.set_enabled(False).enabled is False
    assert manager.set_enabled(False).enabled is False

    assert other.read_text() == "Keep"
    assert manager.bootstrap.exists()
    runner.assert_not_called()


def test_windows_missing_installation_cannot_be_reported_as_enabled(windows):
    manager, runner, _, runtime = windows
    (runtime / "pythonw.exe").unlink()
    status = manager.get_status()
    assert not status.available
    assert "install-windows.ps1" in status.detail
    with pytest.raises(autostart.AutostartError, match="install-windows.ps1"):
        manager.set_enabled(True)
    runner.assert_not_called()
    assert not manager.startup.exists()


def test_windows_shortcut_failure_is_reported_before_preference_can_be_saved(windows):
    manager, runner, _, _ = windows
    runner.return_value = result(1, error="shortcut access denied")
    with pytest.raises(autostart.AutostartError, match="shortcut access denied"):
        manager.set_enabled(True)
    assert not manager.get_status().enabled


def test_unsupported_platform_has_no_side_effects(tmp_path):
    runner = Mock()
    manager = autostart.AutostartManager(platform="unsupported", environ={}, home=tmp_path, run=runner)
    assert not manager.get_status().available
    with pytest.raises(autostart.AutostartError, match="unavailable"):
        manager.set_enabled(True)
    runner.assert_not_called()


def test_setting_requires_an_explicit_boolean(linux):
    manager, _ = linux
    with pytest.raises(TypeError, match="boolean"):
        manager.set_enabled("false")
