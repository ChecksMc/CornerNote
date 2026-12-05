"""JSON bridge from the GNOME Shell popup to the shared note core.

Each invocation is short-lived and independent of the GTK daemon. The Shell
frontend sends a draft over stdin and clears its controls only when ``ok`` is
true. No note text is interpolated into a command or shell expression.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import TextIO

from config import CONFIG_PATH, load_config
from note_service import submit
from state import Draft, NoteState

MAX_INPUT_BYTES = 1024 * 1024
_TEXT_FIELDS = ("title", "content", "date_tag", "folder")
_DRAFT_FIELDS = {*_TEXT_FIELDS, "append_mode"}


def _read_draft(stream: TextIO) -> Draft:
    # A character limit also bounds memory for injected text streams; the
    # encoded-size check enforces the same limit for non-ASCII Markdown.
    raw = stream.read(MAX_INPUT_BYTES + 1)
    if len(raw.encode("utf-8")) > MAX_INPUT_BYTES:
        raise ValueError("The note exceeds the 1 MiB submission limit")
    request = json.loads(raw)
    if not isinstance(request, dict):
        raise ValueError("The draft must be a JSON object")
    if request.keys() - _DRAFT_FIELDS:
        raise ValueError("The draft contains unsupported fields")
    for field in _TEXT_FIELDS:
        if not isinstance(request.get(field, ""), str):
            raise ValueError(f"{field} must be a string")
    if not isinstance(request.get("append_mode", False), bool):
        raise ValueError("append_mode must be a boolean")
    draft = Draft(**request)
    # Match the GTK frontend's automatic filepath-title mode.
    expanded_title = os.path.expandvars(os.path.expanduser(draft.title.strip()))
    draft.append_mode = draft.append_mode or Path(expanded_title).suffix.lower() == ".md"
    if not draft.has_content():
        raise ValueError("Enter a title or note before saving")
    return draft


def main(
    action: str = "status",
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    config_path: str | Path | None = None,
) -> int:
    """Handle ``status`` or ``submit``, emitting one JSON result and exit code."""
    output = sys.stdout if stdout is None else stdout
    try:
        if action not in ("status", "submit"):
            raise ValueError("Shell action must be status or submit")
        path = config_path or os.environ.get("CORNERNOTE_CONFIG", CONFIG_PATH)
        config = load_config(path)
        if action == "status":
            result = {
                "ok": True,
                "vault": config["default_vault_path"],
                "note_filename": config["note_filename"],
            }
        else:
            state = NoteState()
            state.draft = _read_draft(sys.stdin if stdin is None else stdin)
            destination = submit(config, state)
            result = {"ok": True, "path": str(destination)}
        code = 0
    except (OSError, ValueError, TypeError, KeyError, OverflowError) as exc:
        result = {"ok": False, "error": str(exc)}
        code = 1
    # ASCII escaping keeps the wire format valid even with a non-UTF-8 terminal.
    output.write(json.dumps(result, ensure_ascii=True) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "status"))
