"""Left panel section «Закладки»: the directories the user keeps.

The section owns the list and its store: adding, renaming and removing save
immediately, because a bookmark is user data and losing it on a crash would be
worse than an extra small write. Clicking a row navigates the active tab;
``follows_tab`` only keeps the current-directory mark fresh. The window owns
the editor star and the context menus; every change calls ``on_change`` so
those controls show the new state.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ..sections_base import LeftSection  # noqa: E402
from ..tab import DirectoryTab  # noqa: E402
from .model import BookmarkBook, BookmarkError  # noqa: E402
from .panel import BookmarksPanel  # noqa: E402
from .store import BookmarkStore  # noqa: E402


class BookmarksSection(LeftSection):
    """Directories the user keeps, shared by every tab."""

    follows_tab = True

    def __init__(
        self,
        book: BookmarkBook,
        store: BookmarkStore,
        current_path: Callable[[], Path | None],
        on_open_path: Callable[[Path], None],
        on_note: Callable[[str], None],
        on_error: Callable[[str], None],
        parent: Gtk.Window,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._book = book
        self._store = store
        self._current_path = current_path
        self._on_note = on_note
        self._on_error = on_error
        self._on_change = on_change or (lambda: None)
        self._current: Path | None = None
        self.panel = BookmarksPanel(parent, on_open_path, self._remove, self._rename)
        super().__init__("bookmarks", self.panel.widget)

    @property
    def book(self) -> BookmarkBook:
        return self._book

    def refresh(self, tab: DirectoryTab | None) -> None:
        self._current = tab.path if tab is not None else None
        self.panel.show(self._book.items, self._current)

    def add(self, path: Path) -> None:
        try:
            bookmark = self._book.add(path)
        except BookmarkError as exc:
            self._on_note(str(exc))
            return

        self._changed(_("Закладка добавлена: %(label)s") % {"label": bookmark.label})

    def toggle(self, path: Path) -> None:
        """Keep ``path`` or drop it when it is already kept."""
        if self._book.find(path) is None:
            self.add(path)
        else:
            self._remove(path)

    def rebase(self, old: Path, new: Path) -> None:
        """A directory was renamed: its bookmarks move and are saved.

        No status note on success: the rename already has its journal row, and
        the panel shows the new paths (design/decisions/files/rename.md).
        """
        if not self._book.rewrite_prefix(old, new):
            return

        if not self._store.save(self._book.items):
            self._on_error(_("Не удалось сохранить закладки"))
        self._current = self._current_path()
        self.panel.show(self._book.items, self._current)
        self._on_change()

    def close(self) -> None:
        self.panel.close()

    def _remove(self, path: Path) -> None:
        removed = self._book.remove(path)
        if removed is None:
            return

        self._changed(_("Закладка удалена: %(label)s") % {"label": removed.label})

    def _rename(self, path: Path, label: str) -> str | None:
        try:
            renamed = self._book.rename(path, label)
        except BookmarkError as exc:
            return str(exc)

        self._changed(_("Закладка переименована: %(label)s") % {"label": renamed.label})
        return None

    def _changed(self, note: str) -> None:
        """Show the new list at once; a failed write leaves it in memory."""
        if self._store.save(self._book.items):
            self._on_note(note)
        else:
            self._on_error(_("Не удалось сохранить закладки"))

        self._current = self._current_path()
        self.panel.show(self._book.items, self._current)
        self._on_change()
