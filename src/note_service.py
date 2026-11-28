"""Submit note drafts without depending on a UI toolkit or desktop backend."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from obsidian import append_to_file, write_note
from state import NoteState

NoteWriter = Callable[[dict[str, Any], str, str, str, str], Path]


def submit(
    config: dict[str, Any],
    state: NoteState,
    *,
    write: NoteWriter | None = None,
    append: NoteWriter | None = None,
) -> Path | None:
    """Synchronously persist a draft, then reset it only after a successful write.

    An empty title and body return ``None`` without touching state. Persistence
    errors propagate to the caller with all draft and interaction state intact.
    Each frontend is responsible for copying its controls into ``state`` before
    submission and refreshing those controls after success.

    The copied draft contains only immutable scalar fields. Pass its Markdown,
    date, folder, and destination directly to the existing writers so their
    formatting and path protections remain shared across frontends. Optional
    writers let callers provide another synchronous persistence implementation.
    """
    draft = replace(state.draft)
    if not draft.has_content():
        return None

    if draft.append_mode:
        writer = append if append is not None else append_to_file
    else:
        writer = write if write is not None else write_note
    destination = writer(
        config,
        draft.title,
        draft.content,
        draft.date_tag,
        draft.folder,
    )
    state.committed()
    return destination
