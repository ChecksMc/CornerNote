"""Draft data and the small, explicit interaction state machine."""

from dataclasses import dataclass
from enum import Enum, auto


class Mode(Enum):
    TITLE = auto()
    CONTENT = auto()
    DISCARD_CONFIRM = auto()


@dataclass(slots=True)
class Draft:
    """Keep note text and submission options together across tab changes."""

    title: str = ""
    content: str = ""
    date_tag: str = ""
    folder: str = ""
    append_mode: bool = False

    def has_content(self) -> bool:
        """Return whether any user-authored draft field is nonempty."""
        return bool(self.title.strip() or self.content.strip())

    def has_edits(self) -> bool:
        """Include unfinished options and whitespace even before a note is submittable."""
        return bool(self.title or self.content or self.date_tag or self.append_mode
                    or self.folder not in ("", "(root)"))

    def clear(self) -> None:
        """Erase all draft fields after commit or confirmed discard."""
        self.title = ""
        self.content = ""
        self.date_tag = ""
        self.folder = ""
        self.append_mode = False


class NoteState:
    """Represent note-editing transitions independently of frontend and host."""

    def __init__(self, drafts: list[Draft] | None = None, active: int = 0) -> None:
        self.drafts = drafts if drafts is not None else [Draft()]
        self.select_draft(active)
        self.forced_open = False

    @property
    def draft(self) -> Draft:
        """Expose the current draft to the shared submission service."""
        return self.drafts[self.active_index]

    @draft.setter
    def draft(self, value: Draft) -> None:
        self.drafts[self.active_index] = value

    def select_draft(self, index: int) -> None:
        if not 0 <= index < len(self.drafts):
            raise ValueError("Invalid active draft")
        self.active_index = index
        self.mode = Mode.CONTENT if self.draft.content else Mode.TITLE

    def new_draft(self) -> None:
        self.drafts.append(Draft())
        self.select_draft(len(self.drafts) - 1)

    def close_draft(self) -> None:
        """Remove only the active tab and always leave an editor available."""
        if len(self.drafts) == 1:
            self.draft.clear()
        else:
            self.drafts.pop(self.active_index)
        self.select_draft(min(self.active_index, len(self.drafts) - 1))

    def begin_content(self) -> None:
        """Move from title entry to content editing."""
        if self.mode != Mode.DISCARD_CONFIRM:
            self.mode = Mode.CONTENT

    def ask_discard(self) -> bool:
        """Enter confirmation mode; return whether confirmation is needed."""
        if not self.draft.has_edits():
            return False
        self.mode = Mode.DISCARD_CONFIRM
        return True

    def cancel_discard(self) -> None:
        """Return to the editing mode appropriate for the current draft."""
        self.mode = Mode.CONTENT if self.draft.content else Mode.TITLE

    def confirm_discard(self) -> None:
        """Clear the draft after the user confirms discard."""
        self.close_draft()

    def committed(self) -> None:
        """Reset draft state after successful persistence."""
        last_draft = len(self.drafts) == 1
        self.close_draft()
        if last_draft:
            self.forced_open = False
