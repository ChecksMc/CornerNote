"""Headless coverage of draft navigation and local recovery on both hosts."""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import draft_store
import paths
from draft_store import load_drafts, recovery_path, save_drafts
import note_service
from state import Draft, Mode, NoteState


def test_snapshot_round_trip_keeps_order_selection_and_submission_options(tmp_path):
    path = tmp_path / "private state" / "drafts.json"
    first = Draft("Work/Über.md", "# Topic\n\n- **α**\n", "none", "Work", True)
    second = Draft(title="Personal", date_tag="tomorrow")
    state = NoteState([first, second, Draft()], 1)
    save_drafts(path, state)
    restored = load_drafts(path)
    assert restored.drafts == state.drafts
    assert restored.active_index == 1
    assert restored.mode == Mode.TITLE
    restored.select_draft(0)
    assert restored.mode == Mode.CONTENT
    assert restored.draft == first
    assert not restored.forced_open
    assert list(tmp_path.rglob("*.md")) == []
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0


def test_failed_write_preserves_order_and_submit_retires_only_the_active_draft(tmp_path):
    state = NoteState([Draft(title="First"), Draft(title="Submit"), Draft(title="Third")], 1)
    state.forced_open = True
    def fail(*args):
        raise OSError("offline")

    with pytest.raises(OSError, match="offline"):
        note_service.submit({}, state, write=fail)
    assert [draft.title for draft in state.drafts] == ["First", "Submit", "Third"]
    assert state.active_index == 1
    destination = tmp_path / "note.md"
    assert note_service.submit({}, state, write=lambda *args: destination) == destination
    assert [draft.title for draft in state.drafts] == ["First", "Third"]
    assert state.draft.title == "Third"
    assert state.forced_open
    state.confirm_discard()
    assert state.draft.title == "First"
    state.confirm_discard()
    assert state.drafts == [Draft()]
    assert state.active_index == 0


@pytest.mark.parametrize("draft", [
    Draft(content="  "), Draft(folder="Work"), Draft(date_tag="tomorrow"), Draft(append_mode=True),
])
def test_unfinished_options_require_confirmation_and_survive_recovery(draft, tmp_path):
    path = tmp_path / "drafts.json"
    state = NoteState([draft])
    assert not draft.has_content()
    assert state.ask_discard()
    state.cancel_discard()
    save_drafts(path, state)
    assert load_drafts(path).draft == draft
    state.confirm_discard()
    save_drafts(path, state)
    assert not path.exists()
    assert load_drafts(path).draft == Draft()


def test_failed_snapshot_replacement_keeps_last_complete_session(tmp_path):
    path = tmp_path / "drafts.json"
    state = NoteState()
    state.draft.title = "Original"
    save_drafts(path, state)
    state.new_draft()
    state.draft.content = "Unsynced"
    with patch("os.replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            save_drafts(path, state)
    assert os.listdir(tmp_path) == [path.name]
    assert load_drafts(path).draft.title == "Original"
    assert state.draft.content == "Unsynced"
    save_drafts(path, state)
    assert load_drafts(path).drafts == state.drafts


@pytest.mark.parametrize("change", [
    {"version": 2}, {"active": -1}, {"active": 1}, {"active": False}, {"drafts": []},
    {"drafts": [None]}, {"drafts": [{"title": "partial"}]}, {"drafts": "not a list"},
])
def test_bad_recovery_data_never_silently_opens_a_partial_session(tmp_path, change):
    path = tmp_path / "drafts.json"
    save_drafts(path, NoteState([Draft(title="Preserved")]))
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(change)
    raw = json.dumps(data)
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(ValueError):
        load_drafts(path)
    assert path.read_text(encoding="utf-8") == raw


@pytest.mark.parametrize(("key", "value"), [
    ("append_mode", 1), ("content", ["text"]), ("date_tag", None),
    ("title", "a\x00b"), ("folder", "\ud800"),
])
def test_invalid_draft_values_are_rejected_before_display(tmp_path, key, value):
    path = tmp_path / "drafts.json"
    save_drafts(path, NoteState([Draft(title="Good"), Draft(title="Also good")]))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["drafts"][1][key] = value
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        load_drafts(path)


def test_recovery_profiles_are_separate_from_settings_and_vault(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    with patch.object(paths.sys, "platform", "linux"):
        assert recovery_path(draft_store.CONFIG_PATH) == tmp_path / "state/cornernote/drafts.json"
    with patch.object(paths.sys, "platform", "win32"):
        assert recovery_path(draft_store.CONFIG_PATH) == tmp_path / "local/CornerNote/drafts.json"
    first = tmp_path / "one.json"
    second = tmp_path / "two.json"
    first.write_text("{}", encoding="utf-8")
    save_drafts(recovery_path(first), NoteState([Draft(title="Private")]))
    assert first.read_text(encoding="utf-8") == "{}"
    assert recovery_path(first).parent == paths.default_paths().state_dir
    assert not recovery_path(second).exists()
