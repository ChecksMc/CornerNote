"""Opt-in install/launch/remove smoke test for disposable native Windows CI.

This test runs the real PowerShell installer and real GTK Win32 daemon. It
isolates configuration, launchers, vault, and IPC in a temporary directory.
Windows' special-folder API still resolves the real user's Start menu, so
the two CornerNote shortcuts there are backed up and restored. Only enable
CORNERNOTE_WINDOWS_INSTALL_TESTS=1 on a disposable Windows test account.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

from windows_install_support import shortcut_launch_arguments


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("CORNERNOTE_WINDOWS_INSTALL_TESTS") != "1",
    reason="requires opt-in disposable Windows test account and MSYS2 UCRT64 GTK",
)


@pytest.mark.parametrize("installer", ["helper", "setup"])
def test_native_install_launch_reinstall_and_uninstall_preserve_user_data(tmp_path, installer):
    setup = os.environ.get("CORNERNOTE_WINDOWS_SETUP")
    if installer == "setup" and not setup:
        pytest.skip("set CORNERNOTE_WINDOWS_SETUP to test the built setup executable")
    setup = Path(setup).resolve() if setup else None
    powershell = shutil.which("powershell.exe")
    assert powershell is not None, "Windows PowerShell is needed by the setup executable"
    runtime_bin = Path(sys.executable).parent
    assert runtime_bin.parent.name.lower() == "ucrt64", "Use the MSYS2 UCRT64 Python"
    runtime_root = runtime_bin.parent.parent
    repository = tmp_path / "CornerNote source ' & %PATH% ! ü"
    repository.mkdir()
    if installer == "helper":
        for filename in ("corner-note", "config.example.json", "install-windows.ps1", "uninstall-windows.ps1"):
            shutil.copy2(ROOT / filename, repository / filename)
        shutil.copytree(ROOT / "src", repository / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copytree(ROOT / "packaging/windows", repository / "packaging/windows")

    roaming = tmp_path / "Roaming & %PATH% ! ü"
    # The bootstrap preserves literal percent pairs in the source/config
    # paths. A .cmd's own invocation path is parsed by cmd.exe before that
    # file runs, so keep its parent free of percent expansion expressions.
    local = tmp_path / "Local & ! ü"
    vault = tmp_path / "vault"
    vault.mkdir()
    saved_note = vault / "Existing.md"
    saved_note.write_text("Keep my vault note\n", encoding="utf-8")
    config_dir = roaming / "CornerNote"
    config_dir.mkdir(parents=True)
    config_path = config_dir / "config.json"
    endpoint = local / "CornerNote" / "cornernote.sock"
    settings = {
        "default_vault_path": str(vault), "socket_path": str(endpoint),
        "autostart": False, "theme_source": "fallback", "unknown": {"keep": "Ünicode"},
    }
    config_path.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
    environment = dict(
        os.environ, APPDATA=str(roaming), LOCALAPPDATA=str(local),
        CORNERNOTE_CONFIG=str(config_path), PYTHONUTF8="1",
        # Deliberately inherit an unsuitable shell environment. Installed
        # launchers must select GTK's Windows display backend themselves.
        GDK_BACKEND="x11",
    )

    def run_ps(*arguments):
        if arguments[0] == "-Command":
            # Windows PowerShell 5.1 otherwise emits JSON using the legacy
            # console code page, corrupting non-ASCII shortcut paths here.
            arguments = ("-Command", "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); " + arguments[1])
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *arguments],
            env=environment, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout.strip()

    def setup_log():
        return (tmp_path / "setup.log").read_text(encoding="utf-8-sig", errors="replace")

    def run_setup(startup="keep", msys2=runtime_root, timeout=120):
        return subprocess.run([
            str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-",
            f"/DIR={repository}", f"/MSYS2ROOT={msys2}", f"/AUTOSTART={startup}",
            f"/LOG={tmp_path / 'setup.log'}",
        ], env=environment, timeout=timeout)

    def install(startup="keep"):
        if installer == "helper":
            switches = {"keep": [], "enable": ["-Autostart"], "disable": ["-NoAutostart"]}[startup]
            run_ps("-File", str(repository / "install-windows.ps1"), "-Msys2Root", str(runtime_root), *switches)
        else:
            result = run_setup(startup)
            assert result.returncode == 0, setup_log()

    # Query the same special folders as the installer; APPDATA does not
    # redirect GetFolderPath. Backups prevent an opt-in run from losing them.
    folders = json.loads(run_ps("-Command", "@{ programs = [Environment]::GetFolderPath('Programs'); startup = [Environment]::GetFolderPath('Startup') } | ConvertTo-Json -Compress"))
    shortcuts = [Path(folders[key]) / "CornerNote.lnk" for key in ("programs", "startup")]
    backups = {path: path.read_bytes() if path.exists() else None for path in shortcuts}
    pid = None
    try:
        if installer == "setup":
            before_invalid = config_path.read_bytes()
            assert run_setup("invalid", timeout=30).returncode != 0, setup_log()
            assert "Invalid /AUTOSTART value" in setup_log()
            assert run_setup(msys2=tmp_path / "missing-runtime", timeout=30).returncode != 0, setup_log()
            assert r"does not contain ucrt64\bin\python.exe and pythonw.exe" in setup_log()
            assert not (repository / "src" / "main.py").exists()
            assert config_path.read_bytes() == before_invalid
        install("enable")
        bootstrap = local / "CornerNote" / "bin" / "cornernote-bootstrap.pyw"
        wrapper = bootstrap.with_name("corner-note.cmd")
        assert bootstrap.is_file() and wrapper.is_file()
        assert all(path.is_file() for path in shortcuts)
        assert json.loads(config_path.read_text(encoding="utf-8")) == dict(settings, autostart=True)
        environment["CORNERNOTE_TEST_SHORTCUT"] = str(shortcuts[0])
        shortcut = json.loads(run_ps("-Command", "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:CORNERNOTE_TEST_SHORTCUT); @{ target = $s.TargetPath; arguments = $s.Arguments; directory = $s.WorkingDirectory } | ConvertTo-Json -Compress"))
        assert Path(shortcut["target"]) == runtime_bin / "pythonw.exe"
        launch_arguments = shortcut_launch_arguments(shortcut["arguments"], bootstrap)
        assert Path(shortcut["directory"]) == repository

        # Execute the checked Start-menu target with its literal arguments.
        # launch must start a real GTK daemon and receive show acknowledgement.
        result = subprocess.run(
            [shortcut["target"], *launch_arguments], env=environment,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
        )
        assert result.returncode == 0, "Windowless launch failed; inspect the captured daemon/bootstrap logs"
        metadata = json.loads(endpoint.read_text(encoding="utf-8"))
        pid = metadata["pid"]
        assert pid != os.getpid()

        # Exercise the generated .cmd from Windows PowerShell as users do.
        environment["CORNERNOTE_TEST_WRAPPER"] = str(wrapper)
        run_ps("-Command", "& $env:CORNERNOTE_TEST_WRAPPER toggle; if ($LASTEXITCODE) { exit $LASTEXITCODE }")
        run_ps("-Command", "& $env:CORNERNOTE_TEST_WRAPPER show; if ($LASTEXITCODE) { exit $LASTEXITCODE }")
        before_reinstall = config_path.read_bytes()
        install()
        assert config_path.read_bytes() == before_reinstall
        assert json.loads(endpoint.read_text(encoding="utf-8"))["pid"] == pid
        run_ps("-Command", "& $env:CORNERNOTE_TEST_WRAPPER show; if ($LASTEXITCODE) { exit $LASTEXITCODE }")

        install("disable")
        assert not shortcuts[1].exists()
        assert json.loads(config_path.read_text(encoding="utf-8")) == settings
        if installer == "helper":
            run_ps("-File", str(repository / "uninstall-windows.ps1"))
        else:
            uninstallers = list((repository / "uninstall").glob("unins*.exe"))
            assert len(uninstallers) == 1
            result = subprocess.run([
                str(uninstallers[0]), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                f"/LOG={tmp_path / 'uninstall.log'}",
            ], env=environment, timeout=60)
            assert result.returncode == 0
        assert not bootstrap.exists() and not wrapper.exists()
        assert not any(path.exists() for path in shortcuts)
        assert json.loads(config_path.read_text(encoding="utf-8")) == settings
        assert saved_note.read_text(encoding="utf-8") == "Keep my vault note\n"
        # Uninstall must leave the already-running daemon available.
        sys.path.insert(0, str(ROOT / "src"))
        from windows_ipc import send_command
        send_command(endpoint, "show")
    finally:
        if sys.exc_info()[0] is not None:
            for path in (config_dir / "daemon.log", local / "CornerNote" / "cornernote.log", tmp_path / "setup.log", tmp_path / "uninstall.log"):
                if path.is_file():
                    print(f"\n{path.name}:\n{path.read_text(encoding='utf-8-sig', errors='replace')[-16000:]}")
        if pid is None and endpoint.exists():
            # Also clean up when launch failed after publishing its endpoint.
            pid = json.loads(endpoint.read_text(encoding="utf-8"))["pid"]
        if pid is not None:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for path, content in backups.items():
            if content is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(content)
