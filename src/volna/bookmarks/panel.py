"""Left panel section «Закладки»: the directories the user keeps.

A renderer for the :class:`~volna.bookmarks.BookmarkBook` the section owns:
the panel draws the rows and reports an open, a remove or a rename; the book
and its store stay in :mod:`volna.sections`. The empty list explains where a
bookmark comes from, because the section has no content of its own to show.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from ..dialogs import dialog_button, dialog_card, escape_cancels  # noqa: E402
from ..glyph import icon  # noqa: E402
from ..naming import location_label, tab_icon  # noqa: E402
from ..size import px  # noqa: E402
from ..transfer_dnd import DragSession, install_fixed_zone  # noqa: E402
from ..widgets import dismiss_on_outside_click  # noqa: E402
from .model import MAX_LABEL_LENGTH, Bookmark  # noqa: E402

_MENU_HINT = _("Правый клик — переименовать или удалить")


class BookmarksPanel:
    """Rows of bookmarked directories with the current one marked.

    ``on_open`` gets the directory of a clicked row, ``on_remove`` its path
    and ``on_rename`` a path with the new label (returning an error text keeps
    the rename dialog open). Navigation and persistence are the section's
    decisions; this module only turns them into widgets.
    """

    def __init__(
        self,
        parent: Gtk.Window,
        on_open: Callable[[Path], None],
        on_remove: Callable[[Path], None],
        on_rename: Callable[[Path, str], str | None],
    ) -> None:
        self._on_open = on_open
        self._on_remove = on_remove
        self._on_rename = on_rename
        self._menu: Gtk.Popover | None = None
        self._dnd: DragSession | None = None

        self._rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._rows.add_css_class("volna-bookmark-rows")

        self.widget = Gtk.ScrolledWindow()
        self.widget.add_css_class("volna-bookmark")
        self.widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.widget.set_vexpand(True)
        self.widget.set_child(self._rows)

        self._rename_dialog = _RenameDialog(parent)

    def accept_drops(self, session: DragSession) -> None:
        """Let listing drags be dropped on bookmark rows."""
        self._dnd = session
        child = self._rows.get_first_child()
        while child is not None:
            path = getattr(child, "volna_drop_path", None)
            if isinstance(path, Path):
                install_fixed_zone(child, session, path)
            child = child.get_next_sibling()

    def show(self, bookmarks: Sequence[Bookmark], current: Path | None) -> None:
        """Render ``bookmarks`` in their kept order, marking ``current``."""
        # A rebuild while a row menu is open would leave the popover anchored
        # to a row that is no longer in the list.
        self._close_menu()
        self._clear()
        if not bookmarks:
            self._rows.append(self._empty_state())
            return

        for bookmark in bookmarks:
            self._rows.append(self._row(bookmark, current=bookmark.path == current))

    def close(self) -> None:
        self._close_menu()
        self._rename_dialog.destroy()

    def _clear(self) -> None:
        child = self._rows.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._rows.remove(child)
            child = following

    def _row(self, bookmark: Bookmark, *, current: bool) -> Gtk.Button:
        path = bookmark.path
        row = Gtk.Button()
        row.add_css_class("volna-bookmark-row")
        row.set_halign(Gtk.Align.FILL)
        shown_path = _one_line(location_label(path))
        row.set_tooltip_text(f"{shown_path}\n{_MENU_HINT}")
        if current:
            row.add_css_class("is-current")
        accessible = _("Открыть закладку: %(label)s, %(path)s") % {
            "label": bookmark.label,
            "path": shown_path,
        }
        if current:
            accessible += _(" (текущий каталог)")
        row.update_property([Gtk.AccessibleProperty.LABEL], [accessible])

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        content.set_hexpand(True)
        content.append(icon(tab_icon(path), px(16)))

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(1))
        text.set_hexpand(True)
        name = Gtk.Label(label=bookmark.label, xalign=0.0)
        name.add_css_class("volna-bookmark-name")
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_hexpand(True)
        text.append(name)

        location = Gtk.Label(label=shown_path, xalign=0.0)
        location.add_css_class("volna-bookmark-path")
        location.set_ellipsize(Pango.EllipsizeMode.END)
        location.set_hexpand(True)
        text.append(location)
        content.append(text)

        row.set_child(content)
        row.connect("clicked", self._on_row_clicked, path)
        gesture = Gtk.GestureClick()
        gesture.set_button(3)
        gesture.connect("pressed", self._on_right_click, row, bookmark)
        row.add_controller(gesture)
        row.volna_drop_path = path
        if self._dnd is not None:
            install_fixed_zone(row, self._dnd, path)

        return row

    def _empty_state(self) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        box.add_css_class("volna-bookmark-empty")
        box.set_valign(Gtk.Align.CENTER)
        box.set_vexpand(True)

        heading = Gtk.Label(label=_("Закладок нет"))
        heading.add_css_class("volna-bookmark-empty-title")
        heading.set_halign(Gtk.Align.CENTER)
        box.append(heading)

        hint = Gtk.Label(
            label=(
                _(
                    "Звезда в тулбаре редактора добавляет каталог в закладки "
                    "и убирает его. Добавить можно и по Ctrl+B."
                )
            )
        )
        hint.add_css_class("volna-bookmark-empty-hint")
        hint.set_halign(Gtk.Align.CENTER)
        hint.set_wrap(True)
        hint.set_justify(Gtk.Justification.CENTER)
        box.append(hint)

        return box

    def _on_row_clicked(self, _row: Gtk.Button, path: Path) -> None:
        self._on_open(path)

    def _on_right_click(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
        row: Gtk.Widget,
        bookmark: Bookmark,
    ) -> None:
        del n_press
        # Claim the press: the row button would otherwise open the bookmark.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._open_menu(row, bookmark, x, y)

    def _open_menu(
        self, row: Gtk.Widget, bookmark: Bookmark, x: float = 0.0, y: float = 0.0
    ) -> None:
        self._close_menu()
        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)
        dismiss_on_outside_click(popover)
        popover.set_parent(row)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)

        items = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        items.add_css_class("volna-menu-box")
        items.append(
            self._menu_item(_("Открыть"), lambda: self._on_open(bookmark.path))
        )
        items.append(
            self._menu_item(_("Переименовать…"), lambda: self._open_rename(bookmark))
        )
        items.append(self._menu_item(_("Удалить"), lambda: self._remove(bookmark)))
        popover.set_child(items)
        popover.connect("closed", self._on_menu_closed)

        self._menu = popover
        popover.popup()

    def _menu_item(self, text: str, callback: Callable[[], None]) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.set_child(_menu_label(text))
        button.connect("clicked", lambda _button: self._activate_menu(callback))

        return button

    def _activate_menu(self, callback: Callable[[], None]) -> None:
        self._close_menu()
        callback()

    def _on_menu_closed(self, popover: Gtk.Popover) -> None:
        if popover is self._menu:
            self._menu = None
        if popover.get_parent() is not None:
            popover.unparent()

    def _close_menu(self) -> None:
        popover = self._menu
        if popover is None:
            return

        self._menu = None
        popover.popdown()
        if popover.get_parent() is not None:
            popover.unparent()

    def _open_rename(self, bookmark: Bookmark) -> None:
        self._rename_dialog.open(
            bookmark.label,
            on_save=lambda label: self._on_rename(bookmark.path, label),
        )

    def _remove(self, bookmark: Bookmark) -> None:
        self._on_remove(bookmark.path)


def _one_line(text: str) -> str:
    """A path or a tooltip line: a newline would add a second UI line."""
    return " ".join(text.split())


def _menu_label(text: str) -> Gtk.Label:
    """A menu item caption with the menu's own label class."""
    label = Gtk.Label(label=text)
    label.add_css_class("volna-menu-label")

    return label


class _RenameDialog:
    """Small modal window that collects a bookmark label.

    The dialog only collects text: ``on_save`` returns an error message, which
    keeps the dialog open, so validation stays in :mod:`volna.bookmarks`.
    """

    def __init__(self, parent: Gtk.Window) -> None:
        self._on_save: Callable[[str], str | None] | None = None
        self._destroyed = False
        self._root, card = dialog_card(parent)

        heading = Gtk.Label(label=_("Переименовать закладку"))
        heading.set_halign(Gtk.Align.START)
        heading.add_css_class("volna-preset-dialog-title")
        card.append(heading)

        caption = Gtk.Label(label=_("Название закладки"))
        caption.set_halign(Gtk.Align.START)
        caption.add_css_class("volna-preset-dialog-label")
        card.append(caption)

        self._entry = Gtk.Entry()
        self._entry.add_css_class("volna-preset-dialog-entry")
        self._entry.set_max_length(MAX_LABEL_LENGTH)
        self._entry.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Название закладки")]
        )
        self._entry.connect("activate", lambda _entry: self._confirm())
        escape_cancels(self._entry, self.cancel)
        card.append(self._entry)

        self._hint = Gtk.Label()
        self._hint.set_halign(Gtk.Align.START)
        self._hint.set_wrap(True)
        self._hint.add_css_class("volna-preset-hint")
        self._hint.add_css_class("is-warning")
        self._hint.set_visible(False)
        card.append(self._hint)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        buttons.set_halign(Gtk.Align.END)
        cancel = dialog_button(_("Отмена"), "is-cancel")
        cancel.connect("clicked", lambda _button: self.cancel())
        self._save_button = dialog_button(_("Сохранить"), "is-primary")
        self._save_button.connect("clicked", lambda _button: self._confirm())
        buttons.append(cancel)
        buttons.append(self._save_button)
        card.append(buttons)

        escape_cancels(card, self.cancel)
        escape_cancels(self._root, self.cancel)

    @property
    def is_open(self) -> bool:
        return self._root.get_visible()

    def open(self, label: str, on_save: Callable[[str], str | None]) -> None:
        self._on_save = on_save
        self._entry.set_text(label)
        self._hint.set_visible(False)
        self._root.present()
        GLib.idle_add(lambda: self._entry.grab_focus() and False)
        self._entry.select_region(0, -1)

    def _confirm(self) -> None:
        callback = self._on_save
        if callback is None:
            return

        error = callback(self._entry.get_text())
        if error is not None:
            self._hint.set_text(error)
            self._hint.set_visible(True)
            return

        self.close()

    def close(self) -> None:
        if not self._root.get_visible():
            return

        self._on_save = None
        self._root.set_visible(False)

    def destroy(self) -> None:
        """Release the dialog window with the section that owns it."""
        self._on_save = None
        if self._destroyed:
            return

        self._destroyed = True
        self._root.destroy()

    def cancel(self) -> None:
        self.close()
