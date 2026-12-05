"""The Shell bridge shares persistence without importing a GUI toolkit."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import shell_bridge


@pytest.fixture
def configured_vault(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "default_vault_path": str(vault),
        "note_filename": "{title}.md",
    }), encoding="utf-8")
    return vault, config


def invoke(action, config, request=None):
    output = io.StringIO()
    source = io.StringIO(json.dumps(request) if request is not None else "")
    code = shell_bridge.main(action, stdin=source, stdout=output, config_path=config)
    return code, json.loads(output.getvalue())


def test_status_reads_explicit_config_without_consuming_stdin(configured_vault):
    vault, config = configured_vault

    class Unreadable:
        def read(self, *_args):
            raise AssertionError("status must not read stdin")

    output = io.StringIO()
    assert shell_bridge.main("status", stdin=Unreadable(), stdout=output, config_path=config) == 0
    assert json.loads(output.getvalue()) == {
        "ok": True, "vault": str(vault), "note_filename": "{title}.md",
    }
    assert list(vault.iterdir()) == []


def test_submit_preserves_unicode_markdown_date_and_folder(configured_vault):
    vault, config = configured_vault
    (vault / "Work").mkdir()
    code, response = invoke("submit", config, {
        "title": "Überblick", "content": "**Notiz**\n日本語 ☕\n",
        "date_tag": "2026-12-05", "folder": "Work", "append_mode": False,
    })

    destination = vault / "Work" / "Überblick.md"
    assert code == 0
    assert response == {"ok": True, "path": str(destination)}
    assert destination.read_text(encoding="utf-8") == "\n# 2026-12-05: Überblick\n**Notiz**\n日本語 ☕\n"


def test_md_title_auto_appends_without_overwriting(configured_vault):
    vault, config = configured_vault
    destination = vault / "Existing.MD"
    destination.write_text("Earlier content\n", encoding="utf-8")

    code, response = invoke("submit", config, {
        "title": " Existing.MD ", "content": "New content", "date_tag": "none",
    })

    assert code == 0
    assert response["path"] == str(destination)
    assert destination.read_text(encoding="utf-8") == "Earlier content\n\n# Existing\nNew content\n"


@pytest.mark.parametrize("payload", [
    [], None, "text", {}, {"title": " \n", "content": "\t"},
    {"title": 1}, {"content": None}, {"date_tag": []}, {"folder": False},
    {"append_mode": 1}, {"append_mode": "false"},
    {"title": "Note", "unexpected": "value"},
])
def test_invalid_drafts_return_json_error_without_writing(configured_vault, payload):
    vault, config = configured_vault
    code, response = invoke("submit", config, payload)

    assert code == 1
    assert response["ok"] is False
    assert response["error"]
    assert list(vault.iterdir()) == []


@pytest.mark.parametrize("raw", ["{broken", "{} {}", "x" * (shell_bridge.MAX_INPUT_BYTES + 1),
                                      json.dumps({"content": "☕" * (shell_bridge.MAX_INPUT_BYTES // 3 + 1)}, ensure_ascii=False)])
def test_malformed_and_oversized_input_return_json_error(configured_vault, raw):
    vault, config = configured_vault
    output = io.StringIO()

    assert shell_bridge.main("submit", stdin=io.StringIO(raw), stdout=output, config_path=config) == 1
    assert json.loads(output.getvalue())["ok"] is False
    assert list(vault.iterdir()) == []


@pytest.mark.parametrize("title", ["../escape.md", "folder/missing.md"])
def test_append_path_errors_do_not_create_note_files(configured_vault, title):
    vault, config = configured_vault
    code, response = invoke("submit", config, {"title": title, "content": "Keep draft"})

    assert code == 1
    assert response["ok"] is False
    assert not (vault.parent / "escape.md").exists()
    assert list(vault.iterdir()) == []


def test_write_failure_returns_json_without_echoing_draft(configured_vault):
    vault, config = configured_vault
    vault.rmdir()
    code, response = invoke("submit", config, {"title": "Private", "content": "unsaved body"})

    assert code == 1
    assert response["ok"] is False
    assert "does not exist" in response["error"]
    assert "unsaved body" not in response["error"]


def test_invalid_configuration_returns_json_error(configured_vault):
    _vault, config = configured_vault
    config.write_text("[]", encoding="utf-8")

    code, response = invoke("status", config)

    assert code == 1
    assert response["ok"] is False


def test_standalone_bridge_uses_config_override_and_imports_no_gtk(configured_vault):
    vault, config = configured_vault
    environment = dict(os.environ, CORNERNOTE_CONFIG=str(config))
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); import shell_bridge; "
        "assert 'gi' not in sys.modules; raise SystemExit(shell_bridge.main('submit'))"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script, str(ROOT / "src")],
        input=json.dumps({"title": "CLI", "content": "From Shell", "date_tag": "none"}),
        capture_output=True, text=True, env=environment, check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {"ok": True, "path": str(vault / "CLI.md")}
    assert completed.stderr == ""
    assert (vault / "CLI.md").read_text(encoding="utf-8") == "\n# CLI\nFrom Shell\n"


def run_cli(config, arguments, payload=""):
    return subprocess.run(
        [sys.executable, str(ROOT / "corner-note"), *arguments],
        input=payload, capture_output=True, text=True, timeout=10,
        env=dict(os.environ, CORNERNOTE_CONFIG=str(config)), check=False,
    )


@pytest.mark.parametrize("arguments", [["shell"], ["shell", "status"]])
def test_cli_shell_status_and_default_action_use_config_override(configured_vault, arguments):
    vault, config = configured_vault

    completed = run_cli(config, arguments)

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {
        "ok": True, "vault": str(vault), "note_filename": "{title}.md",
    }
    assert completed.stderr == ""
    assert list(vault.iterdir()) == []
    assert not (config.parent / "daemon.log").exists()


def test_cli_submit_saves_unicode_markdown_to_configured_vault(configured_vault):
    vault, config = configured_vault
    completed = run_cli(config, ["shell", "submit"], json.dumps({
        "title": "Shell Notiz", "content": "**Überblick**\n日本語", "date_tag": "none",
    }))

    destination = vault / "Shell-Notiz.md"
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {"ok": True, "path": str(destination)}
    assert completed.stderr == ""
    assert destination.read_text(encoding="utf-8") == "\n# Shell Notiz\n**Überblick**\n日本語\n"
    assert not (config.parent / "daemon.log").exists()


def test_cli_invalid_draft_returns_json_error_without_writing(configured_vault):
    vault, config = configured_vault

    completed = run_cli(config, ["shell", "submit"], '{"content": false}')

    assert completed.returncode == 1
    assert json.loads(completed.stdout) == {"ok": False, "error": "content must be a string"}
    assert completed.stderr == ""
    assert list(vault.iterdir()) == []


@pytest.mark.parametrize("arguments", [
    ["shell", "invalid"], ["shell", "submit", "extra"],
    ["launch", "submit"], ["toggle", "submit"], ["show", "submit"],
    ["update", "submit"], ["check-update", "submit"], ["autostart", "submit"],
])
def test_cli_rejects_misplaced_actions_before_any_work(configured_vault, arguments):
    vault, config = configured_vault
    original_config = config.read_bytes()

    completed = run_cli(config, arguments, json.dumps({"title": "Must not save"}))

    assert completed.returncode == 2
    assert completed.stdout == ""
    assert "error:" in completed.stderr
    assert config.read_bytes() == original_config
    assert list(vault.iterdir()) == []
    assert not (config.parent / "daemon.log").exists()


@pytest.mark.parametrize("action", ["status", "submit"])
def test_cli_shell_actions_do_not_import_gui_or_start_or_contact_daemon(configured_vault, action):
    vault, config = configured_vault
    # Execute the real entry point while trapping calls to daemon integration.
    # The separate subprocesses above cover normal executable invocation.
    script = """
import runpy
import sys
sys.path.insert(0, sys.argv[1])
import launcher
import runtime
def forbidden(*args, **kwargs):
    raise AssertionError('The shell bridge must not start or contact a daemon')
launcher.launch = forbidden
runtime.send_command = forbidden
entry, action = sys.argv[2:]
sys.argv = [entry, 'shell', action]
try:
    runpy.run_path(entry, run_name='__main__')
except SystemExit as result:
    assert result.code == 0, result.code
assert not {'gi', 'main', 'desktop', 'linux_glib', 'windows_glib'} & sys.modules.keys()
"""
    completed = subprocess.run(
        [sys.executable, "-c", script, str(ROOT / "src"), str(ROOT / "corner-note"), action],
        input=json.dumps({"title": "No daemon", "content": "Independent bridge"}),
        capture_output=True, text=True, timeout=10,
        env=dict(os.environ, CORNERNOTE_CONFIG=str(config)), check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["ok"] is True
    assert completed.stderr == ""
    assert not (config.parent / "daemon.log").exists()
    assert bool(list(vault.iterdir())) is (action == "submit")
