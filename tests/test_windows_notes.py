"""Windows device names and file streams cannot silently swallow a draft."""

from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import note_service
import obsidian
import paths
from state import NoteState


@pytest.mark.parametrize("filename", [
    "CON.md", "NUL.md", "PRN.txt.md", "COM1.md", "LPT9.md", "COM¹.md",
    "CONIN$.md", "note.md:stream.md", "bad?.md", 'bad".md', "bad\x01.md",
])
@pytest.mark.parametrize("stdlib", [True, False])
def test_invalid_generated_filename_preserves_draft(tmp_path, filename, stdlib):
    state = NoteState()
    state.draft.title, state.draft.content = "Unsaved", "Keep this Markdown"
    before = replace(state.draft)
    config = {"default_vault_path": str(tmp_path), "note_filename": filename}
    reserved = getattr(paths.ntpath, "isreserved", None) if stdlib else None
    with patch.object(paths.sys, "platform", "win32"), \
            patch.object(paths.ntpath, "isreserved", reserved, create=True):
        with pytest.raises(ValueError):
            note_service.submit(config, state)
    assert state.draft == before
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("destination", ["NUL.md", "Existing.md:hidden.md", "dir./Note.md", "dir /Note.md"])
def test_append_validates_the_original_destination_before_resolving(tmp_path, destination):
    with patch.object(paths.sys, "platform", "win32"):
        with pytest.raises(ValueError, match="Invalid Windows"):
            obsidian.append_to_file({"default_vault_path": str(tmp_path)}, destination, "Keep me")
    assert list(tmp_path.iterdir()) == []


def test_windows_normal_unicode_note_and_absolute_append_work(tmp_path):
    with patch.object(paths.sys, "platform", "win32"):
        path = obsidian.write_note(
            {"default_vault_path": str(tmp_path), "note_filename": "Überblick note.v2.md"},
            "Meeting", "Original **Markdown**", "none",
        )
        result = obsidian.append_to_file(
            {"default_vault_path": str(tmp_path)}, str(path), "More text", "none",
        )
    assert result == path
    assert "Original **Markdown**" in path.read_text()
    assert "More text" in path.read_text()


def test_linux_destination_rules_are_unchanged():
    with patch.object(paths.sys, "platform", "linux"):
        obsidian._validate_windows_path("NUL.md:hidden.md")
