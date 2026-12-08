"""Validate Windows scripts and execute the generated launcher without Windows."""

import base64
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
from unittest.mock import patch

import pytest

from windows_install_support import shortcut_launch_arguments

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("shortcut_path", [
    r"D:\a\_temp\Local & ! ü\CornerNote\bin\cornernote-bootstrap.pyw",
    "D:/a/_temp/Local & ! ü/CornerNote/bin/cornernote-bootstrap.pyw",
    r"d:\A\_temp/Local & ! ü\CornerNote/bin\cornernote-bootstrap.pyw",
])
def test_native_shortcut_accepts_msys2_and_wscript_path_spellings(shortcut_path):
    bootstrap = PureWindowsPath("D:/a/_temp/Local & ! ü/CornerNote/bin/cornernote-bootstrap.pyw")
    assert shortcut_launch_arguments(f'"{shortcut_path}" launch', bootstrap) == [shortcut_path, "launch"]


@pytest.mark.parametrize("arguments", [
    '"D:/other/cornernote-bootstrap.pyw" launch',
    '"E:/CornerNote/bin/cornernote-bootstrap.pyw" launch',
    'D:/CornerNote/bin/cornernote-bootstrap.pyw launch',
    '"D:/CornerNote/bin/cornernote-bootstrap.pyw" toggle',
    '"D:/CornerNote/bin/cornernote-bootstrap.pyw" LAUNCH',
    '"D:/CornerNote/bin/cornernote-bootstrap.pyw" launch extra',
])
def test_native_shortcut_still_rejects_wrong_targets_commands_or_quoting(arguments):
    bootstrap = PureWindowsPath("D:/CornerNote/bin/cornernote-bootstrap.pyw")
    with pytest.raises(AssertionError):
        shortcut_launch_arguments(arguments, bootstrap)


@pytest.mark.parametrize("filename", [
    "install-windows.ps1", "uninstall-windows.ps1",
    "packaging/windows/install.ps1", "packaging/windows/uninstall.ps1",
])
def test_powershell_scripts_parse_when_parser_is_available(filename):
    powershell = shutil.which("pwsh") or shutil.which("powershell")
    if powershell is None:
        pytest.skip("PowerShell parser is unavailable on this host")
    source = """
$tokens = $null
$errors = $null
[System.Management.Automation.Language.Parser]::ParseFile($env:CORNERNOTE_PARSE_SCRIPT, [ref]$tokens, [ref]$errors) | Out-Null
if ($errors.Count) { $errors | ForEach-Object { Write-Output $_.Message }; exit 1 }
"""
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", source],
        env=dict(os.environ, CORNERNOTE_PARSE_SCRIPT=str(ROOT / filename)),
        capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def bootstrap_template():
    source = (ROOT / "packaging/windows/install.ps1").read_text(encoding="utf-8")
    match = re.search(r"\$Bootstrap = @'\n(.*?)\n'@", source, flags=re.DOTALL)
    assert match is not None, "Installer must provide its Python launcher"
    return match.group(1)


def startup_preference_script():
    source = (ROOT / "packaging/windows/install.ps1").read_text(encoding="utf-8")
    match = re.search(r"\$StartupPreference = @'\n(.*?)\n'@", source, flags=re.DOTALL)
    assert match is not None, "Installer must provide its executable preference helper"
    return match.group(1)


def setup_executable_script():
    return (ROOT / "packaging/windows/CornerNote.iss").read_text(encoding="utf-8")


def test_windows_setup_is_per_user_executable_and_reuses_install_contract():
    source = setup_executable_script()
    assert '#define MyAppVersion "2.1.0-rc1"' in source
    assert "VersionInfoVersion=2.1.0.0" in source
    assert "PrivilegesRequired=lowest" in source
    assert r"DefaultDirName={localappdata}\Programs\CornerNote" in source
    assert "OutputBaseFilename=CornerNote-Setup" in source
    assert r'Source: "..\..\src\*"' in source
    assert 'Excludes: "__pycache__,*.pyc,*.pyo"' in source
    assert r"{app}\install-windows.ps1" in source
    assert r"{app}\uninstall-windows.ps1" in source
    assert r'Source: "..\..\packaging\windows\install.ps1"' in source
    assert r'Source: "..\..\packaging\windows\uninstall.ps1"' in source
    assert "ExpandConstant('{app}\\install-windows.ps1')" in source
    assert "-Msys2Root" in source
    assert "RuntimeIsValid" in source
    assert "CurStep <> ssPostInstall" in source
    assert "{param:MSYS2ROOT|}" in source
    assert "{param:AUTOSTART|keep}" in source
    assert "Invalid /AUTOSTART value" in source


def test_windows_setup_validation_dialogs_honor_suppressmsgboxes():
    source = setup_executable_script()
    # Inno simulates NextButtonClick during silent installs too. Returning
    # False exits setup, but an ordinary MsgBox first blocks unattended CI.
    assert re.search(r"(?<!\w)MsgBox\s*\(", source) is None
    assert re.search(r"SuppressibleMsgBox\(.*?mbError,\s*MB_OK,\s*IDOK\);", source, re.DOTALL)
    validation = source.split("function NextButtonClick", 1)[1].split("function PrepareToInstall", 1)[0]
    assert "Result := False;" in validation


@pytest.mark.parametrize("saved,existing,requested,expected", [
    (None, False, "keep", False), (None, True, "keep", True),
    (False, True, "keep", False), (True, False, "keep", True),
    (False, False, "true", True), (True, True, "false", False),
])
def test_windows_installer_uses_saved_preferences_and_legacy_startup(
    tmp_path, saved, existing, requested, expected,
):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"autostart": saved, "unknown": {"value": "ü"}}), encoding="utf-8")
    before = path.read_bytes()
    result = subprocess.run(
        [sys.executable, "-c", startup_preference_script(), "read", str(path),
         requested, "true" if existing else "false"],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == ("true" if expected else "false")
    assert path.read_bytes() == before


def test_windows_installer_persists_only_explicit_preference_and_keeps_unknown_settings(tmp_path):
    path = tmp_path / "config.json"
    settings = {"autostart": None, "unknown": {"value": "ü"}, "default_vault_path": "kept"}
    path.write_text(json.dumps(settings), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-c", startup_preference_script(), "write", str(path), "false"],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(path.read_text(encoding="utf-8")) == dict(settings, autostart=False)
    assert [entry.name for entry in tmp_path.iterdir()] == [path.name]


def test_windows_preference_atomic_failure_preserves_config(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"autostart": true, "unknown": "keep"}', encoding="utf-8")
    before = path.read_bytes()
    with patch.object(sys, "argv", ["preference", "write", str(path), "false"]), \
         patch.object(os, "replace", side_effect=OSError("disk unavailable")):
        with pytest.raises(OSError, match="disk unavailable"):
            exec(compile(startup_preference_script(), "<installer preference>", "exec"), {})
    assert path.read_bytes() == before
    assert [entry.name for entry in tmp_path.iterdir()] == [path.name]


@pytest.mark.parametrize("arguments,target,expected", [
    (["launch"], "corner-note", ["launch"]),
    (["toggle"], "corner-note", ["toggle"]),
    (["--daemon"], "src/main.py", []),
])
@pytest.mark.parametrize("emulate_windows", [False, True])
def test_generated_bootstrap_selects_entrypoint_and_preserves_literal_paths(tmp_path, arguments, target, expected, emulate_windows):
    # The installer embeds these paths as base64 JSON, rather than interpolating
    # them as Python or shell source. Test both routing and inherited DLL setup.
    repository = tmp_path / "CornerNote spaces ' & % ! ü"
    (repository / "src").mkdir(parents=True)
    runtime_bin = tmp_path / "MSYS2 runtime" / "ucrt64" / "bin"
    runtime_bin.mkdir(parents=True)
    output = tmp_path / "launched.json"
    entrypoint = """
import json
import os
from pathlib import Path
import sys
Path(os.environ['CORNERNOTE_LAUNCH_RESULT']).write_text(json.dumps({
    'script': __file__, 'arguments': sys.argv[1:],
    'dll': os.environ['PYGI_DLL_PATH'], 'path': os.environ['PATH'],
    'typelibs': os.environ['GI_TYPELIB_PATH'],
    'schemas': os.environ['GSETTINGS_SCHEMA_DIR'],
    'backend': os.environ.get('GDK_BACKEND'),
    'config_override': os.environ.get('CORNERNOTE_CONFIG'),
}), encoding='utf-8')
"""
    (repository / "corner-note").write_text(entrypoint, encoding="utf-8")
    (repository / "src/main.py").write_text(entrypoint, encoding="utf-8")
    payload = json.dumps({"repository": str(repository), "ucrt_bin": str(runtime_bin)}).encode()
    source = bootstrap_template().replace("__CORNERNOTE_BOOTSTRAP_CONFIG__", base64.b64encode(payload).decode())
    if emulate_windows and sys.platform != "win32":
        # Exercise Win32 backend selection even on Linux; the fake scripts
        # above deliberately import no GTK or native Windows modules.
        source = "import sys\nsys.platform = 'win32'\n" + source
    bootstrap = tmp_path / "bootstrap.pyw"
    bootstrap.write_text(source, encoding="utf-8")
    config_override = str(tmp_path / "chosen settings.json")

    result = subprocess.run(
        [sys.executable, str(bootstrap), *arguments],
        env=dict(os.environ, CORNERNOTE_LAUNCH_RESULT=str(output), CORNERNOTE_CONFIG=config_override,
                 GDK_BACKEND="x11"),
        capture_output=True, text=True, timeout=10,
    )

    assert result.returncode == 0, result.stderr
    launched = json.loads(output.read_text(encoding="utf-8"))
    assert Path(launched["script"]) == repository / target
    assert launched["arguments"] == expected
    assert launched["dll"] == str(runtime_bin)
    assert launched["path"].split(os.pathsep)[0] == str(runtime_bin)
    assert Path(launched["typelibs"]) == runtime_bin.parent / "lib/girepository-1.0"
    assert Path(launched["schemas"]) == runtime_bin.parent / "share/glib-2.0/schemas"
    assert launched["config_override"] == config_override
    assert launched["backend"] == ("win32" if sys.platform == "win32" or emulate_windows else "x11")


def test_dependency_probe_survives_legacy_powershell_argument_passing():
    script = (ROOT / "packaging/windows/install.ps1").read_text(encoding="utf-8")
    probe = re.search(r'^\s*\$Probe = "([^"$`\n]+)"$', script, re.MULTILINE)
    assert probe, "Use single quotes inside the Python passed to python.exe -c"
    compile(probe[1], "<dependency probe>", "exec")
