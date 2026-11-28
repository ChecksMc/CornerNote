"""Validate Windows scripts and execute the generated launcher without Windows."""

import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("filename", ["install-windows.ps1", "uninstall-windows.ps1"])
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
    source = (ROOT / "install-windows.ps1").read_text(encoding="utf-8")
    match = re.search(r"\$Bootstrap = @'\n(.*?)\n'@", source, flags=re.DOTALL)
    assert match is not None, "Installer must provide its Python launcher"
    return match.group(1)


@pytest.mark.parametrize("arguments,target,expected", [
    (["launch"], "corner-note", ["launch"]),
    (["toggle"], "corner-note", ["toggle"]),
    (["--daemon"], "src/main.py", []),
])
def test_generated_bootstrap_selects_entrypoint_and_preserves_literal_paths(tmp_path, arguments, target, expected):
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
    'config_override': os.environ.get('CORNERNOTE_CONFIG'),
}), encoding='utf-8')
"""
    (repository / "corner-note").write_text(entrypoint, encoding="utf-8")
    (repository / "src/main.py").write_text(entrypoint, encoding="utf-8")
    payload = json.dumps({"repository": str(repository), "ucrt_bin": str(runtime_bin)}).encode()
    source = bootstrap_template().replace("__CORNERNOTE_BOOTSTRAP_CONFIG__", base64.b64encode(payload).decode())
    bootstrap = tmp_path / "bootstrap.pyw"
    bootstrap.write_text(source, encoding="utf-8")
    config_override = str(tmp_path / "chosen settings.json")

    result = subprocess.run(
        [sys.executable, str(bootstrap), *arguments],
        env=dict(os.environ, CORNERNOTE_LAUNCH_RESULT=str(output), CORNERNOTE_CONFIG=config_override),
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
