"""Submission behavior shared by all frontends, including failed writes."""

from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import note_service
from state import Draft, Mode, NoteState


def populated_state(*, append_mode=False):
    state = NoteState()
    state.draft = Draft(
        title="Meeting",
        content="# Source\n**Keep the Markdown**\n",
        date_tag="2024-06-15",
        folder="Work",
        append_mode=append_mode,
    )
    state.mode = Mode.CONTENT
    state.forced_open = True
    return state


def test_submit_regular_note_preserves_markdown_date_and_selected_folder(tmp_path):
    (tmp_path / "Work").mkdir()
    state = populated_state()
    config = {
        "default_vault_path": str(tmp_path),
        "note_filename": "{date}-{title}.md",
        "date_format": "%Y-%m-%d",
    }

    destination = note_service.submit(config, state)

    assert destination == tmp_path / "Work" / "2024-06-15-Meeting.md"
    assert destination.read_text() == "\n# 2024-06-15: Meeting\n# Source\n**Keep the Markdown**\n"
    assert state.draft == Draft()
    assert state.mode == Mode.TITLE
    assert state.forced_open is False


def test_submit_append_preserves_existing_file_and_no_date_choice(tmp_path):
    (tmp_path / "Work").mkdir()
    destination = tmp_path / "Work" / "Existing.md"
    destination.write_text("Previous entry\n")
    state = populated_state(append_mode=True)
    state.draft.title = "Existing.md"
    state.draft.date_tag = "none"

    result = note_service.submit({"default_vault_path": str(tmp_path)}, state)

    assert result == destination
    assert destination.read_text() == "Previous entry\n\n# Existing\n# Source\n**Keep the Markdown**\n"
    assert state.draft == Draft()


@pytest.mark.parametrize("append_mode", [False, True])
def test_submit_selects_one_writer_and_commits_once_after_success(append_mode):
    state = populated_state(append_mode=append_mode)
    snapshot = replace(state.draft)
    state.committed = Mock(wraps=state.committed)
    config = {"default_vault_path": "/vault"}
    destination = Path("/vault/result.md")

    def persist(*_args):
        assert state.draft == snapshot
        assert state.mode == Mode.CONTENT
        assert state.forced_open is True
        state.committed.assert_not_called()
        return destination

    chosen, unused = Mock(side_effect=persist), Mock()
    result = note_service.submit(
        config, state,
        write=unused if append_mode else chosen,
        append=chosen if append_mode else unused,
    )

    chosen.assert_called_once_with(
        config, snapshot.title, snapshot.content, snapshot.date_tag, snapshot.folder
    )
    unused.assert_not_called()
    state.committed.assert_called_once_with()
    assert result == destination
    assert state.draft == Draft()


@pytest.mark.parametrize("append_mode", [False, True])
@pytest.mark.parametrize("failure", [OSError("Disk unavailable"), ValueError("Bad path"), KeyError("default_vault_path")])
def test_failed_write_preserves_every_draft_and_interaction_field(append_mode, failure):
    state = populated_state(append_mode=append_mode)
    state.mode = Mode.DISCARD_CONFIRM
    snapshot = replace(state.draft)
    writer = Mock(side_effect=failure)
    state.committed = Mock(wraps=state.committed)

    with pytest.raises(type(failure)) as error:
        note_service.submit({}, state, write=writer, append=writer)

    assert error.value is failure
    assert state.draft == snapshot
    assert state.mode == Mode.DISCARD_CONFIRM
    assert state.forced_open is True
    state.committed.assert_not_called()


@pytest.mark.parametrize("title,content", [("", ""), (" \n ", "\t ")])
def test_empty_draft_does_not_write_or_reset_metadata(title, content):
    state = populated_state(append_mode=True)
    state.draft.title = title
    state.draft.content = content
    snapshot = replace(state.draft)
    writer = Mock()

    assert note_service.submit({}, state, write=writer, append=writer) is None

    writer.assert_not_called()
    assert state.draft == snapshot
    assert state.mode == Mode.CONTENT
    assert state.forced_open is True


@pytest.mark.parametrize("title,content,expected", [
    ("Only a title", "", "\n# Only a title\n"),
    ("", "Only a body", "\n# Quick note\nOnly a body\n"),
])
def test_title_or_body_alone_is_a_saveable_note(tmp_path, title, content, expected):
    state = NoteState()
    state.draft = Draft(title=title, content=content, date_tag="none", folder="(root)")

    destination = note_service.submit({"default_vault_path": str(tmp_path)}, state)

    assert destination.read_text() == expected


def test_absolute_append_destination_outside_vault_remains_allowed(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    destination = tmp_path / "outside.md"
    state = NoteState()
    state.draft = Draft(
        title=str(destination), content="Append outside", date_tag="none", append_mode=True
    )

    result = note_service.submit({"default_vault_path": str(vault)}, state)

    assert result == destination
    assert "Append outside" in destination.read_text()


@pytest.mark.parametrize("path", ["../outside.md", "notes.txt", "escape/outside.md"])
def test_append_path_protections_remain_in_effect_and_preserve_draft(tmp_path, path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "escape").symlink_to(tmp_path, target_is_directory=True)
    state = NoteState()
    state.draft = Draft(title=path, content="Keep this", append_mode=True)
    snapshot = replace(state.draft)

    with pytest.raises(ValueError):
        note_service.submit({"default_vault_path": str(vault)}, state)

    assert state.draft == snapshot
    assert not (tmp_path / "outside.md").exists()
