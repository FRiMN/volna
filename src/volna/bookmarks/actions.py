"""The bookmark controls the window owns: the editor star and the tab menu.

The list itself — adding, renaming, removing and the store — belongs to
:class:`volna.bookmarks.section.BookmarksSection`. This module is the other
half of the feature: the star in the editor header, the tab's context menu,
the «Добавить в закладки» action, and the one rule they share — the virtual
trash has no local path to keep.

The window keeps navigation and the «Места» group; this module reports
through :class:`BookmarkHost`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk  # noqa: E402

from ..glyph import icon  # noqa: E402
from ..journal import Journal, Level  # noqa: E402
from ..size import px  # noqa: E402
from ..tab import DirectoryTab  # noqa: E402
from ..trash import is_trash_location  # noqa: E402
from ..widgets import dismiss_on_outside_click, label, vbox  # noqa: E402
from .model import BookmarkBook  # noqa: E402
from .section import BookmarksSection  # noqa: E402
from .store import BookmarkStore  # noqa: E402


class BookmarkHost(Protocol):
    """What the bookmark controls need from the window that owns them."""

    @property
    def closing(self) -> bool:
        """True once the window has started to close; no UI updates then."""
        ...

    def note(self, text: str) -> None:
        """Show a short status-bar note."""
        ...

    def current_path(self) -> Path | None:
        """The active tab's directory, or ``None`` for the trash."""
        ...

    def active_tab(self) -> DirectoryTab | None:
        """The tab the user is looking at."""
        ...

    def navigate(self, path: Path) -> None:
        """Open a directory from the bookmark list."""
        ...

    def bookmarks_changed(self) -> None:
        """The bookmark set changed: refresh the «Места» group."""
        ...


class BookmarkActions:
    """The editor star and the tab menu over one :class:`BookmarkBook`."""

    def __init__(
        self,
        host: BookmarkHost,
        *,
        parent: Gtk.Window,
        book: BookmarkBook,
        store: BookmarkStore,
        journal: Journal,
    ) -> None:
        self._host = host
        self.book = book
        self._journal = journal
        self.star: Gtk.Button | None = None
        self.menu: Gtk.Popover | None = None
        self.section = BookmarksSection(
            book,
            store,
            host.current_path,
            host.navigate,
            host.note,
            self._error,
            parent,
            on_change=self._changed,
        )

    def attach_star(self, button: Gtk.Button) -> None:
        """Take the editor-header star once the window has built it."""
        self.star = button
        button.connect("clicked", lambda _button: self.toggle_active())
        self.refresh()

    def refresh(self) -> None:
        """Paint the active directory's star; the trash has no local path."""
        button = self.star
        if button is None:
            return

        tab = self._host.active_tab()
        if tab is None or is_trash_location(tab.path):
            button.set_visible(False)
            return

        button.set_visible(True)
        marked = self.is_bookmarked(tab.path)
        button.set_child(icon("star-filled" if marked else "star", px(16)))
        text = _("Удалить из закладок") if marked else _("Добавить в закладки")
        button.set_tooltip_text(text)
        button.update_property([Gtk.AccessibleProperty.LABEL], [text])
        if marked:
            button.add_css_class("is-marked")
        else:
            button.remove_css_class("is-marked")

    def is_bookmarked(self, path: Path) -> bool:
        return self.book.find(path) is not None

    def toggle(self, path: Path) -> None:
        """Add or remove ``path``; the section refreshes the panel and the star."""
        self.section.toggle(path)

    def rebase(self, old: Path, new: Path) -> None:
        """Move the bookmarks under a renamed directory to its new path."""
        self.section.rebase(old, new)

    def toggle_active(self) -> None:
        tab = self._host.active_tab()
        if tab is not None and not is_trash_location(tab.path):
            self.toggle(tab.path)

    def add_current(self) -> None:
        """The «Добавить в закладки» action: keep the active directory."""
        path = self._host.current_path()
        if path is not None:
            self.section.add(path)

    def open_tab_menu(
        self, tab: DirectoryTab, widget: Gtk.Widget, x: float, y: float
    ) -> None:
        """The tab's context menu: one bookmark action."""
        self.close_menu()
        # The trash has no local path to keep, so its menu would have no action.
        if is_trash_location(tab.path):
            return

        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)
        dismiss_on_outside_click(popover)
        popover.set_parent(widget)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)

        menu = vbox(px(2))
        menu.add_css_class("volna-menu-box")
        marked = self.is_bookmarked(tab.path)
        text = _("Удалить из закладок") if marked else _("Добавить в закладки")
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.set_child(label(text, "volna-menu-label"))
        button.connect("clicked", lambda _button: self._activate_menu(tab))
        menu.append(button)
        popover.set_child(menu)
        popover.connect("closed", self._on_menu_closed)

        self.menu = popover
        popover.popup()

    def close_menu(self) -> None:
        popover = self.menu
        if popover is None:
            return

        self.menu = None
        popover.popdown()
        if popover.get_parent() is not None:
            popover.unparent()

    def close(self) -> None:
        self.close_menu()
        self.section.close()

    def _activate_menu(self, tab: DirectoryTab) -> None:
        self.close_menu()
        self.toggle(tab.path)

    def _on_menu_closed(self, popover: Gtk.Popover) -> None:
        if popover is self.menu:
            self.menu = None
        if popover.get_parent() is not None:
            popover.unparent()

    def _changed(self) -> None:
        """Repaint the editor star and the bookmark group after a change."""
        self.refresh()
        self._host.bookmarks_changed()

    def _error(self, text: str) -> None:
        """A bookmark change that only reached memory: say so and keep the trace."""
        self._journal.record(
            Level.WARNING,
            "bookmarks",
            text,
            _("изменения останутся только в памяти"),
        )
        self._host.note(text)
