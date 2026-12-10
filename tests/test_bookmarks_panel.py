"""Widgets of the «Закладки» section: rows, empty state, menu and rename dialog."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")


@pytest.fixture(autouse=True)
def _collect_gtk_objects() -> Iterator[None]:
    """Free the widget cycles while the display is still alive.

    A test that closes its window leaves GTK signal handlers forming cycles;
    the session display fixture ends before the interpreter's final GC, and
    finalizing those wrappers against a dead display aborts the process. One
    collection after each test keeps the teardown deterministic.
    """
    yield

    import gc

    gc.collect()


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _pump(seconds: float = 0.15) -> None:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


class _PanelRig:
    def __init__(self) -> None:
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        from volna.bookmarks_panel import BookmarksPanel

        self.window = Gtk.Window()
        self.opened: list[Path] = []
        self.removed: list[Path] = []
        self.renamed: list[tuple[Path, str]] = []
        self.rename_error: str | None = None
        self.panel = BookmarksPanel(
            self.window, self.opened.append, self.removed.append, self._rename
        )
        self.window.set_child(self.panel.widget)
        self.window.present()
        _pump(0.1)

    def _rename(self, path: Path, label: str) -> str | None:
        self.renamed.append((path, label))
        return self.rename_error

    def close(self) -> None:
        self.panel.close()
        self.window.destroy()


def _rig() -> _PanelRig:
    return _PanelRig()


def test_rows_show_the_label_over_the_path(gtk_display, tmp_path: Path) -> None:
    from volna.bookmarks import Bookmark

    rig = _rig()
    try:
        rig.panel.show([Bookmark(tmp_path / "проект", "Проект")], None)
        _pump()

        assert [
            label.get_text()
            for label in _by_class(rig.panel.widget, "volna-bookmark-name")
        ] == ["Проект"]
        assert [
            label.get_text()
            for label in _by_class(rig.panel.widget, "volna-bookmark-path")
        ] == [str(tmp_path / "проект")]
    finally:
        rig.close()


def test_current_directory_is_marked(gtk_display, tmp_path: Path) -> None:
    from volna.bookmarks import Bookmark

    rig = _rig()
    try:
        rig.panel.show(
            [Bookmark(tmp_path / "a", "a"), Bookmark(tmp_path / "b", "b")],
            tmp_path / "b",
        )
        _pump()

        rows = _by_class(rig.panel.widget, "volna-bookmark-row")
        assert [row.has_css_class("is-current") for row in rows] == [False, True]
    finally:
        rig.close()


def test_empty_list_explains_where_a_bookmark_comes_from(
    gtk_display,
) -> None:
    rig = _rig()
    try:
        rig.panel.show((), None)
        _pump()

        assert not _by_class(rig.panel.widget, "volna-bookmark-row")
        titles = _by_class(rig.panel.widget, "volna-bookmark-empty-title")
        hints = _by_class(rig.panel.widget, "volna-bookmark-empty-hint")
        assert [label.get_text() for label in titles] == ["Закладок нет"]
        assert "тулбаре редактора" in hints[0].get_text()
    finally:
        rig.close()


def test_click_opens_the_bookmarked_directory(gtk_display, tmp_path: Path) -> None:
    from volna.bookmarks import Bookmark

    rig = _rig()
    try:
        rig.panel.show([Bookmark(tmp_path, tmp_path.name)], None)
        _pump()

        row = _by_class(rig.panel.widget, "volna-bookmark-row")[0]
        row.emit("clicked")

        assert rig.opened == [tmp_path]
    finally:
        rig.close()


def test_row_menu_offers_open_rename_and_remove(gtk_display, tmp_path: Path) -> None:
    from volna.bookmarks import Bookmark

    rig = _rig()
    try:
        bookmark = Bookmark(tmp_path, tmp_path.name)
        rig.panel.show([bookmark], None)
        _pump()
        row = _by_class(rig.panel.widget, "volna-bookmark-row")[0]

        rig.panel._open_menu(row, bookmark)
        _pump()

        items = _by_class(rig.window, "volna-menu-item")
        texts = [_by_class(item, "volna-menu-label")[0].get_text() for item in items]
        assert texts == ["Открыть", "Переименовать…", "Удалить"]

        items[2].emit("clicked")
        assert rig.removed == [tmp_path]
    finally:
        rig.close()


def test_menu_rename_opens_the_dialog(gtk_display, tmp_path: Path) -> None:
    from volna.bookmarks import Bookmark

    rig = _rig()
    try:
        bookmark = Bookmark(tmp_path, tmp_path.name)
        rig.panel.show([bookmark], None)
        _pump()
        row = _by_class(rig.panel.widget, "volna-bookmark-row")[0]

        rig.panel._open_menu(row, bookmark)
        _pump()
        items = _by_class(rig.window, "volna-menu-item")
        items[1].emit("clicked")
        _pump()

        assert rig.panel._rename_dialog.is_open
        assert rig.panel._rename_dialog._entry.get_text() == tmp_path.name
    finally:
        rig.close()


def test_rename_dialog_saves_the_typed_label(gtk_display, tmp_path: Path) -> None:
    from volna.bookmarks import Bookmark

    rig = _rig()
    try:
        bookmark = Bookmark(tmp_path, tmp_path.name)
        rig.panel._open_rename(bookmark)
        _pump()

        dialog = rig.panel._rename_dialog
        dialog._entry.set_text(" Проект ")
        dialog._save_button.emit("clicked")

        assert rig.renamed == [(tmp_path, " Проект ")]
        assert not dialog.is_open
    finally:
        rig.close()


def test_rename_dialog_keeps_open_and_explains_an_error(
    gtk_display, tmp_path: Path
) -> None:
    from volna.bookmarks import Bookmark

    rig = _rig()
    rig.rename_error = "Название не может быть пустым"
    try:
        rig.panel._open_rename(Bookmark(tmp_path, tmp_path.name))
        _pump()

        dialog = rig.panel._rename_dialog
        dialog._entry.set_text("   ")
        dialog._save_button.emit("clicked")

        assert dialog.is_open
        assert dialog._hint.get_visible()
        assert dialog._hint.get_text() == "Название не может быть пустым"
    finally:
        rig.close()
