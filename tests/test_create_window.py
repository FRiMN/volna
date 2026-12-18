"""Creating a new empty file or directory from the file manager.

The window tests drive the real listing, dialog and filesystem: the entry
point opens the dialog, the dialog collects a name, and the result appears in
the listing without a rescan.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _pump_until(condition, timeout: float = 5.0) -> bool:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if condition():
            return True
        time.sleep(0.01)
    return False


def _pump_seconds(seconds: float) -> None:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)


def _window(path: Path, *, journal=None, trash_uri=None):
    from volna.display import MemoryViewSettingsStore
    from volna.trash import TRASH_URI
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    return MainWindow(
        snapshot=WindowSnapshot(start_path=path),
        services=WindowServices(
            settings_store=MemoryViewSettingsStore(),
            journal=journal,
            trash_uri=TRASH_URI if trash_uri is None else trash_uri,
        ),
    )


def _close(window: object) -> None:
    window._on_close_request()
    window.destroy()


def _ready_tab(window: object):
    from volna.core import ScanState

    tab = window._active_tab
    assert tab is not None
    assert _pump_until(lambda: tab.model.state is ScanState.READY)
    return tab


def _status_text(window: object) -> str:
    return _by_class(window, "volna-status")[0].get_text()


def _menu_labels(tab: object) -> list[str]:
    assert tab._context_popover is not None
    assert _pump_until(lambda: tab._context_popover.get_visible())
    return [
        button.get_child().get_text()
        for button in _by_class(tab._context_popover, "volna-menu-item")
    ]


def _dialog(window: object):
    return window._creates.dialog


def _dialog_title(window: object) -> str:
    return _by_class(_dialog(window).widget, "volna-preset-dialog-title")[0].get_text()


def _dialog_entry(window: object):
    return _by_class(_dialog(window).widget, "volna-preset-dialog-entry")[0]


def _dialog_hint(window: object):
    return _by_class(_dialog(window).widget, "volna-preset-hint")[0]


def _dialog_button(window: object, label: str):
    for widget in _walk(_dialog(window).widget):
        if widget.has_css_class("volna-preset-dialog-button") and (
            widget.get_label() == label
        ):
            return widget
    raise AssertionError(f"dialog button {label!r} not found")


def _open_empty_menu(tab: object) -> None:
    assert tab._on_empty_context(10.0, 10.0)
    assert _menu_labels(tab) == ["Создать файл", "Создать папку", "Вставить"]


def _submit_name(window: object, name: str) -> None:
    entry = _dialog_entry(window)
    entry.set_text(name)
    _dialog_button(window, "Создать").emit("clicked")
    _pump_seconds(0.05)


class _Gesture:
    """The parts of a click gesture the view routing reads."""

    def __init__(self) -> None:
        from gi.repository import Gdk

        self._state = Gdk.ModifierType(0)

    def get_current_event_state(self):
        return self._state

    def set_state(self, _state) -> None:
        pass


def test_the_empty_area_has_actions_to_create_a_file_and_a_folder(
    gtk_display, tmp_path: Path
) -> None:
    window = _window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)

        _open_empty_menu(tab)
    finally:
        _close(window)


def test_creating_a_file_adds_it_to_the_listing_without_a_rescan(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import Event, ScanState
    from volna.journal import Journal, MemoryJournalStore

    (tmp_path / "existing.txt").write_text("x", encoding="utf-8")
    journal = Journal(MemoryJournalStore())
    window = _window(tmp_path, journal=journal)
    try:
        window.present()
        tab = _ready_tab(window)
        states: list[object] = []
        tab.model.subscribe(Event.SCAN_STATE, lambda state, _gen: states.append(state))

        _open_empty_menu(tab)
        _by_class(tab._context_popover, "volna-menu-item")[0].emit("clicked")
        assert _pump_until(lambda: _dialog(window).is_open)

        assert _dialog_title(window) == "Создать файл"
        assert _dialog_entry(window).get_text() == "Новый файл"
        _submit_name(window, "note.txt")

        assert _pump_until(lambda: not _dialog(window).is_open)
        assert (tmp_path / "note.txt").is_file()
        assert (tmp_path / "note.txt").read_bytes() == b""
        assert "note.txt" in {entry.name for entry in tab.model.entries()}
        assert _pump_until(
            lambda: str(tmp_path / "note.txt") in tab._active_view.visible_paths()
        )
        assert tab.selected_paths == frozenset({str(tmp_path / "note.txt")})
        assert ScanState.SCANNING not in states
        assert _pump_until(lambda: _status_text(window) == "Создан файл: note.txt")
        assert any(
            event.source == "files" and event.message == "Создан файл: note.txt"
            for event in journal.events()
        )
    finally:
        _close(window)


def test_the_main_menu_creates_an_empty_folder(gtk_display, tmp_path: Path) -> None:
    window = _window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)

        labels = [
            item.get_child()
            for item in _by_class(window, "volna-menu-item")
            if item.get_action_name() == "win.create-folder"
        ]
        assert labels, "the main menu has no «Создать папку» item"
        assert _by_class(labels[0], "volna-menu-label")[0].get_text() == "Создать папку"

        assert window.activate_action("win.create-folder", None) is True
        assert _pump_until(lambda: _dialog(window).is_open)
        assert _dialog_title(window) == "Создать папку"
        assert _dialog_entry(window).get_text() == "Новая папка"
        _submit_name(window, "docs")

        assert _pump_until(lambda: not _dialog(window).is_open)
        docs = tmp_path / "docs"
        assert docs.is_dir()
        assert list(docs.iterdir()) == []
        assert "docs" in {entry.name for entry in tab.model.entries()}
        assert _pump_until(lambda: _status_text(window) == "Создана папка: docs")
    finally:
        _close(window)


def test_an_existing_name_stays_in_the_dialog_and_is_not_overwritten(
    gtk_display, tmp_path: Path
) -> None:
    existing = tmp_path / "note.txt"
    existing.write_text("keep", encoding="utf-8")
    window = _window(tmp_path)
    try:
        window.present()
        _ready_tab(window)

        assert window.activate_action("win.create-file", None) is True
        assert _pump_until(lambda: _dialog(window).is_open)
        _submit_name(window, "note.txt")

        assert _dialog(window).is_open
        hint = _dialog_hint(window)
        assert hint.get_visible()
        assert hint.get_text() == "Объект с таким именем уже существует"
        assert existing.read_text(encoding="utf-8") == "keep"

        _submit_name(window, "fresh.txt")
        assert not _dialog(window).is_open
        assert (tmp_path / "fresh.txt").is_file()
    finally:
        _close(window)


def test_an_invalid_name_keeps_the_dialog_open_until_it_is_fixed(
    gtk_display, tmp_path: Path
) -> None:
    window = _window(tmp_path)
    try:
        window.present()
        _ready_tab(window)

        assert window.activate_action("win.create-file", None) is True
        assert _pump_until(lambda: _dialog(window).is_open)

        for name, error in (
            ("", "Введите имя"),
            ("a/b", "Недопустимое имя"),
            ("..", "Недопустимое имя"),
        ):
            _submit_name(window, name)
            assert _dialog(window).is_open
            hint = _dialog_hint(window)
            assert hint.get_visible()
            assert hint.get_text() == error

        assert list(tmp_path.iterdir()) == []
    finally:
        _close(window)


def test_cancelling_the_create_dialog_creates_nothing(
    gtk_display, tmp_path: Path
) -> None:
    window = _window(tmp_path)
    try:
        window.present()
        _ready_tab(window)

        assert window.activate_action("win.create-file", None) is True
        assert _pump_until(lambda: _dialog(window).is_open)
        _dialog_button(window, "Отмена").emit("clicked")
        _pump_seconds(0.05)

        assert not _dialog(window).is_open
        assert list(tmp_path.iterdir()) == []
    finally:
        _close(window)


def test_right_click_on_empty_space_reaches_the_empty_context(
    gtk_display,
) -> None:
    from gi.repository import Gtk

    from volna.display import ViewSettings
    from volna.views.base import Section
    from volna.views.columns import ColumnsView
    from volna.views.details import DetailsView
    from volna.views.icons import IconsView
    from volna.views.item import ListingItem

    item = ListingItem("a.txt", "/d/a.txt", "1 Б", "01.01.2026 10:00", False)
    for view_class in (DetailsView, IconsView, ColumnsView):
        seen: list[tuple[float, float]] = []
        view = view_class(
            on_activate=lambda _item: None,
            on_empty_context=lambda x, y, seen=seen: seen.append((x, y)) or True,
        )
        view.apply(ViewSettings())
        view.render((Section(items=(item,)),))

        window = Gtk.Window()
        window.set_child(view.widget)
        window.set_default_size(800, 600)
        try:
            window.present()
            _pump_seconds(0.3)
            height = view.widget.get_height()

            assert view._handle_group_press(3, 20, height - 4, _Gesture()), (
                view_class.__name__
            )
            assert len(seen) == 1, view_class.__name__
        finally:
            window.destroy()


def test_create_is_not_offered_in_the_trash(gtk_display, tmp_path: Path) -> None:
    from volna.trash import TRASH_LOCATION

    start = tmp_path / "start"
    start.mkdir()
    trash = tmp_path / "trash"
    trash.mkdir()
    window = _window(start, trash_uri=trash.as_uri())
    try:
        window.present()
        _ready_tab(window)
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None and tab.path == TRASH_LOCATION
        assert _pump_until(lambda: tab.model.state.name == "READY")

        assert not window.lookup_action("create-file").get_enabled()
        assert not window.lookup_action("create-folder").get_enabled()
        assert not tab._on_empty_context(10.0, 10.0)
        assert tab._context_popover is None
    finally:
        _close(window)


def test_a_new_entry_appears_in_every_tab_of_the_directory(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState

    window = _window(tmp_path)
    try:
        window.present()
        first = _ready_tab(window)
        second = window._open_tab(tmp_path)
        assert _pump_until(
            lambda: all(tab.model.state is ScanState.READY for tab in window._tabs)
        )

        assert window.activate_action("win.create-file", None) is True
        assert _pump_until(lambda: _dialog(window).is_open)
        _submit_name(window, "both.txt")

        assert _pump_until(lambda: not _dialog(window).is_open)
        for tab in (first, second):
            assert "both.txt" in {entry.name for entry in tab.model.entries()}
    finally:
        _close(window)
