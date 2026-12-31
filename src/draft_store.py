"""Private recovery snapshots for the full editor, independent of vault writes."""

from __future__ import annotations

from dataclasses import asdict, fields
from hashlib import sha256
import json
import os
from pathlib import Path

from config import CONFIG_PATH, write_json_atomic
from paths import default_paths
from state import Draft, NoteState


def recovery_path(config_path: Path) -> Path:
    """Give each custom configuration its own recovery file."""
    directory = default_paths().state_dir
    if config_path == CONFIG_PATH:
        return directory / "drafts.json"
    # Config overrides can live in a synced vault or a read-only checkout.
    # Keep note bodies in local state and only use the path as a profile key.
    profile = os.path.normcase(os.path.abspath(config_path))
    suffix = sha256(os.fsencode(profile)).hexdigest()[:16]
    return directory / f"drafts-{suffix}.json"


_DRAFT_FIELDS = {field.name for field in fields(Draft)}


def _read_draft(data: object) -> Draft:
    if not isinstance(data, dict) or data.keys() != _DRAFT_FIELDS:
        raise ValueError("Invalid draft fields")
    for key, value in data.items():
        if key == "append_mode":
            if not isinstance(value, bool):
                raise ValueError("Invalid append mode")
        elif not isinstance(value, str) or "\0" in value:
            raise ValueError(f"Invalid draft {key}")
        else:
            # JSON escapes can encode unpaired surrogates that GTK cannot display.
            value.encode("utf-8")
    return Draft(**data)


def load_drafts(path: Path) -> NoteState:
    """Validate the entire snapshot before exposing any of it to the editor."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return NoteState()
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise ValueError("Unsupported draft recovery format")
    if not isinstance(data.get("drafts"), list) or type(data.get("active")) is not int:
        raise ValueError("Invalid draft list or tab selection")
    return NoteState([_read_draft(row) for row in data["drafts"]], data["active"])


def save_drafts(path: Path, state: NoteState) -> None:
    """Persist all tabs in one atomic replacement, removing an empty session."""
    if len(state.drafts) == 1 and not state.draft.has_edits():
        path.unlink(missing_ok=True)
        return
    write_json_atomic(path, {
        "version": 1,
        "active": state.active_index,
        "drafts": [asdict(draft) for draft in state.drafts],
    })
