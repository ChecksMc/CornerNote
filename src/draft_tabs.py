"""Scrollable GTK draft tabs sharing the main window's editor controls."""

from __future__ import annotations

from typing import Callable

from gi.repository import Gtk, Pango

from state import Draft, NoteState


class DraftPage(Gtk.Box):
    """Retain the view state of a tab while another draft uses the editor."""

    def __init__(self) -> None:
        super().__init__()
        self.preview = False
        self.selection: tuple[int, int] | None = None


class DraftTabs(Gtk.Notebook):
    """Show the active draft and keep new/close actions outside the scrolling area."""

    def __init__(
        self, state: NoteState, switch: Callable[[int], None],
        create: Callable[[], None], close: Callable[[], None],
    ) -> None:
        super().__init__()
        self.set_scrollable(True)
        self.set_show_border(False)
        self.get_style_context().add_class("cn-drafts")
        actions = Gtk.Box(spacing=2)
        for label, tooltip, action in (
            ("+", "New draft · Ctrl+T", create),
            ("×", "Close current draft · Ctrl+W", close),
        ):
            button = Gtk.Button(label=label)
            button.set_tooltip_text(tooltip)
            button.get_accessible().set_name(tooltip.split(" · ")[0])
            button.connect("clicked", lambda _button, callback=action: callback())
            actions.pack_start(button, False, False, 0)
        self.set_action_widget(actions, Gtk.PackType.END)
        actions.show_all()
        for draft in state.drafts:
            self.add_draft(draft)
        self.set_current_page(state.active_index)
        self.connect_after("switch-page", lambda _book, _page, index: switch(index))

    def add_draft(self, draft: Draft) -> None:
        page = DraftPage()
        label = Gtk.Label()
        label.set_ellipsize(Pango.EllipsizeMode.END)
        # A scrollable GtkNotebook allocates each tab its minimum width.
        label.set_width_chars(10)
        label.set_max_width_chars(10)
        self.append_page(page, label)
        page.show()
        self.rename(self.page_num(page), draft)

    def rename(self, index: int, draft: Draft) -> None:
        label = self.get_tab_label(self.get_nth_page(index))
        title = draft.title.strip() or draft.content.lstrip()[:80].split("\n", 1)[0].strip()
        name = title or f"Draft {index + 1}"
        label.set_text(name)
        label.set_tooltip_text(name)

    def remember(self, index: int, buffer: Gtk.TextBuffer, preview: bool) -> None:
        page = self.get_nth_page(index)
        page.preview = preview
        page.selection = (
            buffer.get_iter_at_mark(buffer.get_insert()).get_offset(),
            buffer.get_iter_at_mark(buffer.get_selection_bound()).get_offset(),
        )

    def restore(self, buffer: Gtk.TextBuffer, preview: Gtk.ToggleButton) -> None:
        page = self.get_nth_page(self.get_current_page())
        if page.selection is not None:
            buffer.select_range(*(buffer.get_iter_at_offset(i) for i in page.selection))
        preview.set_active(page.preview)
