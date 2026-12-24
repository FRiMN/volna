"""The bottom panel's «Выделение» tab: selected objects, sorted, from two.

The tab is permanent, like «Операции» and «Журнал»: it lists the active tab's
selected objects from two of them (folders included) in the panel's own order
and explains itself below that. The order is the panel's session state — name
ascending by default, with a menu carrying the key and the direction in words
— and it does not follow the listing's sort. Hiding entries from the listing
(«Скрытые файлы» off, a collapsed group) keeps them selected and keeps them in
this list; the filter and a vanished object take a path out.

GTK and ``volna`` modules are imported inside the tests: importing them at
module level would initialise GDK before the session Xvfb fixture sets DISPLAY
(see tests/conftest.py).
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")


@pytest.fixture(autouse=True)
def _collect_gtk_objects() -> Iterator[None]:
    """Free the widget cycles while the display is still alive."""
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


def _pump(seconds: float = 0.05) -> None:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)


def _pump_until(condition, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        _pump(0.02)

    return False


def _files(root: Path, *, sizes: dict[str, int] | None = None) -> Path:
    for name in ("alpha.txt", "beta.txt", "gamma.txt", "delta.txt"):
        size = (sizes or {}).get(name, 1)
        (root / name).write_bytes(b"x" * size)
    (root / "Папка").mkdir()
    (root / ".hidden").write_text("x", encoding="utf-8")
    return root


def _window(path: Path):
    from volna.display import MemoryViewSettingsStore
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    window = MainWindow(
        snapshot=WindowSnapshot(start_path=path),
        services=WindowServices(settings_store=MemoryViewSettingsStore()),
    )
    window.present()
    return window


def _close(window: object) -> None:
    window._on_close_request()
    window.destroy()


def _title(path: Path, name: str) -> str:
    return str(path / name)


def _all_names() -> tuple[str, ...]:
    return ("alpha.txt", "beta.txt", "gamma.txt", "delta.txt", "Папка")


def _await_listing(window: object, root: Path) -> bool:
    from volna.core import ScanState

    tab = window._active_tab
    names = (
        _all_names() + (".hidden",) if tab.view_settings.show_hidden else _all_names()
    )
    expected = {_title(root, name) for name in names}

    return _pump_until(
        lambda: (
            tab.model.state is ScanState.READY and set(tab.visible_paths()) == expected
        )
    )


def _marked(root: object, path: str) -> object | None:
    stack = [root]
    while stack:
        widget = stack.pop()
        item = getattr(widget, "volna_item", None)
        if item is not None and item.path == path:
            return widget
        child = widget.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return None


class _Gesture:
    def __init__(self, ctrl: bool = False) -> None:
        from gi.repository import Gdk

        self._state = Gdk.ModifierType(0)
        if ctrl:
            self._state |= Gdk.ModifierType.CONTROL_MASK

    def get_current_event_state(self):
        return self._state

    def set_state(self, _state) -> None:
        pass


def _press(view: object, path: str, *, ctrl: bool = False) -> None:
    """Click the widget showing ``path``, as the listing's press routing does."""
    import gi

    gi.require_version("Graphene", "1.0")
    from gi.repository import Graphene

    assert _pump_until(
        lambda: (
            (found := _marked(view.widget, path)) is not None
            and found.get_mapped()
            and found.get_width() > 0
        )
    ), f"no widget shows {path}"
    _pump(0.05)

    widget = _marked(view.widget, path)
    assert widget is not None
    ok, rect = widget.compute_bounds(view.widget)
    assert ok
    middle = Graphene.Point().init(
        rect.origin.x + rect.size.width / 2, rect.origin.y + rect.size.height / 2
    )
    ok, point = view.widget.compute_point(view._click_root, middle)
    assert ok

    view._handle_group_press(1, point.x, point.y, _Gesture(ctrl=ctrl))
    # A click ends with a release: a plain press on a selected member waits for
    # it, so a drag can still carry the whole set.
    view._on_group_released(None, 1, point.x, point.y)


def _select(window: object, *names: str) -> None:
    """Select the named files in the active tab, first one plain, rest Ctrl."""
    tab = window._active_tab
    view = tab._views[tab.view_mode]
    for index, name in enumerate(names):
        _press(view, _title(tab.path, name), ctrl=index > 0)
    _pump(0.05)


def _rows(window: object) -> list[str]:
    return [item.name for item in window._selection_panel.rows]


def _selection_tab(window: object):
    return window._bottom.tab_buttons["selection"]


def _page(window: object) -> str:
    return window._selection_panel.widget.get_visible_child_name()


def _sort_option(window: object, text: str):
    menu = window._selection_panel._sort_menu
    for button in _by_class(menu.get_popover(), "volna-check"):
        if button.get_label() == text:
            return button
    raise AssertionError(f"no sort option {text!r}")


def _sort_caption(window: object) -> str:
    labels = _by_class(window._selection_panel.controls, "volna-sel-sort-caption")
    assert labels, "the sort control has no caption"
    return labels[0].get_text()


def _click_tab(window: object, name: str) -> None:
    window._bottom.tab_buttons[name].emit("clicked")
    _pump()


def _painted(window: object, name: str) -> bool:
    """Whether the listing row showing ``name`` carries the selection fill."""
    tab = window._active_tab
    view = tab._views[tab.view_mode]
    widget = _marked(view.widget, _title(tab.path, name))
    assert widget is not None, f"no listing widget shows {name}"

    return any(
        node.has_css_class("volna-selected") for node in _ancestors(widget, view.widget)
    )


def _ancestors(widget: object, stop: object) -> list[object]:
    nodes: list[object] = []
    node: object = widget
    while node is not None and node is not stop:
        nodes.append(node)
        node = node.get_parent()
    return nodes


def _row_widget(window: object, name: str) -> object:
    """The rendered list row for ``name`` in the «Выделение» tab."""
    for widget in _by_class(window._selection_panel.widget, "volna-sel-row"):
        row = getattr(widget, "_volna_row", None)
        if row is not None and row.name == name:
            return widget
    raise AssertionError(f"the list shows no row for {name}")


def _right_click(pointer, widget: object) -> None:
    x, y = pointer.origin(widget)
    pointer.move(x + 20, y + widget.get_height() // 2)
    pointer.press(3)
    pointer.release(3)
    _pump(0.1)


def _menu_button(window: object):
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    popover = window._selection_panel._context_menu.popover
    assert popover is not None, "the row menu is not open"
    box = popover.get_child()
    assert isinstance(box, Gtk.Box)
    button = box.get_first_child()
    assert isinstance(button, Gtk.Button)
    return button


# -- the tab and its threshold ------------------------------------------------


def test_the_tab_is_always_there_and_lists_from_two(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = _selection_tab(window)
        assert tab.get_visible(), "the tab is hidden"
        assert tab.get_label() == "Выделение"
        assert _page(window) == "empty", "an empty selection shows a list"
        assert _rows(window) == []

        _select(window, "alpha.txt")
        assert tab.get_label() == "Выделение"
        assert _page(window) == "empty", "one object is read from the listing"

        _select(window, "alpha.txt", "beta.txt")
        assert tab.get_label() == "Выделение (2)"
        assert _page(window) == "list"
        assert _rows(window) == ["alpha.txt", "beta.txt"]

        _select(window, "alpha.txt", "beta.txt", "gamma.txt")
        assert tab.get_label() == "Выделение (3)"
        assert len(_rows(window)) == 3

        _click_tab(window, "selection")
        assert window._bottom.stack.get_visible_child_name() == "selection"
    finally:
        _close(window)


def test_the_list_empties_when_the_selection_drops_below_two(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())
        tab = _selection_tab(window)
        _click_tab(window, "selection")
        assert tab.get_label() == "Выделение (5)"

        view = window._active_tab._views[window._active_tab.view_mode]
        for name in ("alpha.txt", "beta.txt", "gamma.txt"):
            _press(view, _title(tmp_path, name), ctrl=True)
        _pump(0.05)
        assert tab.get_label() == "Выделение (2)"
        assert _rows(window) == ["delta.txt", "Папка"]

        _press(view, _title(tmp_path, "delta.txt"), ctrl=True)
        _pump(0.05)
        assert tab.get_visible(), "the tab left the header"
        assert tab.get_label() == "Выделение"
        assert _page(window) == "empty"
        assert _rows(window) == []
        assert window._bottom.stack.get_visible_child_name() == "selection"
    finally:
        _close(window)


@pytest.mark.parametrize("mode", ["details", "icons", "columns"])
def test_a_listing_right_click_on_an_unselected_row_replaces_the_selection(
    mode: str, gtk_display, pointer, tmp_path: Path
) -> None:
    """The explicit single selection reaches the bottom «Выделение» tab."""
    from volna.display import ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode(mode))
        assert _pump_until(lambda: tab.view_mode is ViewMode(mode))
        _select(window, "alpha.txt", "beta.txt")
        _click_tab(window, "selection")
        assert _selection_tab(window).get_label() == "Выделение (2)"
        assert _rows(window) == ["alpha.txt", "beta.txt"]
        view = tab._views[tab.view_mode]
        gamma = _title(tmp_path, "gamma.txt")
        widget = _marked(view.widget, gamma)
        assert widget is not None
        assert _pump_until(lambda: widget.get_mapped() and widget.get_width() > 0), mode

        _right_click(pointer, widget)

        assert tab.selected_paths == frozenset({gamma})
        assert _selection_tab(window).get_label() == "Выделение"
        assert _page(window) == "empty"
        assert _rows(window) == []
        tab._popdown_item_menu()
    finally:
        _close(window)


def test_choosing_the_selection_tab_opens_a_collapsed_panel(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        window._bottom.toggle.emit("clicked")
        _pump()
        assert not window._bottom.open

        _click_tab(window, "selection")
        assert window._bottom.open
        assert window._bottom.stack.get_visible_child_name() == "selection"
    finally:
        _close(window)


def test_the_list_follows_the_active_tab(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        first = window._active_tab
        _select(window, "alpha.txt", "beta.txt")
        tab = _selection_tab(window)
        assert tab.get_label() == "Выделение (2)"
        assert _rows(window) == ["alpha.txt", "beta.txt"]

        window.activate_action("win.new-tab", None)
        assert _pump_until(lambda: window._active_tab is not first)
        assert _pump_until(lambda: _page(window) == "empty")
        assert tab.get_visible()
        assert tab.get_label() == "Выделение"
        assert _rows(window) == []

        window._activate(first)
        _pump()
        assert tab.get_label() == "Выделение (2)"
        assert _rows(window) == ["alpha.txt", "beta.txt"]
    finally:
        _close(window)


# -- what the list shows ------------------------------------------------------


def test_rows_are_all_selected_objects_in_name_order(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())

        panel = window._selection_panel
        rows = panel.rows
        assert [item.name for item in rows] == sorted(_all_names(), key=str.casefold)
        folder = next(item for item in rows if item.name == "Папка")
        assert folder.size_text == "—", "a folder has no size in the list"
        assert folder.date_text != "—", "a folder still shows its date"
        plain = next(item for item in rows if item.name == "alpha.txt")
        assert plain.size_text == "1 Б"
        assert plain.date_text != "—"

        # The list actually renders the rows: the factory binds the recycled
        # widgets to the sorted store, not only the store holds them.
        _click_tab(window, "selection")
        assert _pump_until(
            lambda: (
                [
                    label.get_text()
                    for label in _by_class(panel.widget, "volna-sel-name")
                ]
                == sorted(_all_names(), key=str.casefold)
            )
        )
        sizes = [
            label.get_text() for label in _by_class(panel.widget, "volna-sel-size")
        ]
        assert "—" in sizes, "the folder's size cell is not rendered"
        assert "1 Б" in sizes
    finally:
        _close(window)


def test_the_list_is_sorted_by_size_with_valueless_rows_last(
    gtk_display, tmp_path: Path
) -> None:
    _files(
        tmp_path,
        sizes={"alpha.txt": 10, "beta.txt": 300, "gamma.txt": 40, "delta.txt": 2000},
    )
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())
        panel = window._selection_panel

        _sort_option(window, "Размер").set_active(True)
        _pump()
        assert panel.sort_key.value == "size"
        assert _rows(window) == [
            "alpha.txt",
            "gamma.txt",
            "beta.txt",
            "delta.txt",
            "Папка",
        ], "a folder has no size, so it goes last"

        _sort_option(window, "По убыванию").set_active(True)
        _pump()
        assert panel.reverse
        assert _rows(window) == [
            "delta.txt",
            "beta.txt",
            "gamma.txt",
            "alpha.txt",
            "Папка",
        ], "the valueless folder stays last in both directions"
    finally:
        _close(window)


def test_the_list_is_sorted_by_change_time(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    # Distinct modification times, oldest first: gamma, alpha, delta, beta.
    stamps = {
        "gamma.txt": 1_700_000_000,
        "alpha.txt": 1_700_100_000,
        "delta.txt": 1_700_200_000,
        "beta.txt": 1_700_300_000,
    }
    for name, stamp in stamps.items():
        os.utime(tmp_path / name, (stamp, stamp))
    os.utime(tmp_path / "Папка", (1_699_900_000, 1_699_900_000))

    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())

        _sort_option(window, "Изменён").set_active(True)
        _pump()
        assert _rows(window) == [
            "Папка",
            "gamma.txt",
            "alpha.txt",
            "delta.txt",
            "beta.txt",
        ]
    finally:
        _close(window)


def test_the_menu_names_the_chosen_order_in_words(gtk_display, tmp_path: Path) -> None:
    """No arrow glyph for the direction: the caption says it in words."""
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, "alpha.txt", "beta.txt")
        assert _sort_caption(window) == "Имя · по возрастанию"

        _sort_option(window, "Размер").set_active(True)
        _sort_option(window, "По убыванию").set_active(True)
        _pump()
        assert _sort_caption(window) == "Размер · по убыванию"

        _sort_option(window, "По возрастанию").set_active(True)
        _pump()
        assert _sort_caption(window) == "Размер · по возрастанию"
    finally:
        _close(window)


def test_the_filter_leaves_the_list_and_the_count_alone(
    gtk_display, tmp_path: Path
) -> None:
    """A query hides rows in the listing; the set and this list stay whole."""
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        _select(window, *_all_names())
        assert len(_rows(window)) == 5

        # «a» matches alpha, beta, gamma and delta, but not «Папка».
        tab.set_filter(text="a")
        assert _pump_until(lambda: len(tab.visible_paths()) == 4)
        _pump(0.2)

        assert tab.selected_paths == frozenset(
            _title(tmp_path, name) for name in _all_names()
        )
        assert len(_rows(window)) == 5
        assert "Папка" in _rows(window), "the filter removed an object from the list"
        assert _selection_tab(window).get_label() == "Выделение (5)"

        tab.set_filter(text="")
        assert _pump_until(lambda: len(tab.visible_paths()) == 5)
        assert len(_rows(window)) == 5
        assert _selection_tab(window).get_label() == "Выделение (5)"
    finally:
        _close(window)


def test_hidden_files_stay_selected_and_in_the_list(
    gtk_display, tmp_path: Path
) -> None:
    """«Скрытые файлы» off hides entries from the listing, not from the set."""
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        tab = window._active_tab
        tab.update_view_settings(show_hidden=True)
        assert _await_listing(window, tmp_path)
        _select(window, "alpha.txt", "beta.txt", ".hidden")
        assert _selection_tab(window).get_label() == "Выделение (3)"
        assert ".hidden" in _rows(window)

        tab.update_view_settings(show_hidden=False)
        assert _pump_until(
            lambda: _title(tmp_path, ".hidden") not in tab.visible_paths()
        )
        _pump(0.2)
        assert tab.selected_paths == frozenset(
            {
                _title(tmp_path, "alpha.txt"),
                _title(tmp_path, "beta.txt"),
                _title(tmp_path, ".hidden"),
            }
        )
        assert ".hidden" in _rows(window), "hiding the file removed it from the list"
        assert _selection_tab(window).get_label() == "Выделение (3)"

        tab.update_view_settings(show_hidden=True)
        assert _pump_until(lambda: _title(tmp_path, ".hidden") in tab.visible_paths())
        assert ".hidden" in _rows(window)
    finally:
        _close(window)


def test_a_collapsed_group_keeps_its_objects_in_the_list(
    gtk_display, tmp_path: Path
) -> None:
    from volna.display import Grouping, ViewMode
    from volna.display.grouping import DateGrouping

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode.ICONS, grouping=Grouping.DATE)
        assert _await_listing(window, tmp_path)
        _select(window, "alpha.txt", "beta.txt", "gamma.txt")
        assert _selection_tab(window).get_label() == "Выделение (3)"

        groups = DateGrouping().groups(tab._filtered_entries(), now=time.time())
        group = next(entry for entry in groups if entry.entries and entry.key)
        tab._collapsed_groups.add(group.key)
        tab._schedule_refresh()
        assert _pump_until(lambda: tab._active_view._rows.get_n_items() > 0)
        _pump(0.2)

        assert tab.selected_paths == frozenset(
            {
                _title(tmp_path, "alpha.txt"),
                _title(tmp_path, "beta.txt"),
                _title(tmp_path, "gamma.txt"),
            }
        )
        assert len(_rows(window)) == 3
        assert _selection_tab(window).get_label() == "Выделение (3)"
    finally:
        _close(window)


def test_navigating_away_empties_the_list(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, "alpha.txt", "beta.txt", "gamma.txt")
        _click_tab(window, "selection")
        assert _rows(window)

        sub = tmp_path / "sub"
        sub.mkdir()
        window._active_tab.navigate(sub)
        assert _pump_until(lambda: _page(window) == "empty")
        assert _rows(window) == []
        assert _selection_tab(window).get_visible()
        assert _selection_tab(window).get_label() == "Выделение"
        assert window._bottom.stack.get_visible_child_name() == "selection"
    finally:
        _close(window)


# -- the row menu -------------------------------------------------------------


def test_the_row_menu_removes_one_object_and_syncs_the_rest(
    gtk_display, pointer, tmp_path: Path
) -> None:
    """«Убрать из выделения» drops one path; set, list, label and outline follow."""
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        _select(window, "alpha.txt", "beta.txt", "gamma.txt", "delta.txt")
        _click_tab(window, "selection")
        assert _selection_tab(window).get_label() == "Выделение (4)"
        before = tab.selected_paths

        _right_click(pointer, _row_widget(window, "beta.txt"))
        assert window._selection_panel._context_menu.is_open
        assert tab.selected_paths == before, "opening the menu changed the set"
        button = _menu_button(window)
        label = button.get_child()
        assert label.get_text() == "Убрать из выделения"

        button.emit("clicked")
        _pump(0.1)

        assert not window._selection_panel._context_menu.is_open
        beta = _title(tmp_path, "beta.txt")
        assert beta not in tab.selected_paths
        assert tab.selected_paths == frozenset(
            {
                _title(tmp_path, "alpha.txt"),
                _title(tmp_path, "gamma.txt"),
                _title(tmp_path, "delta.txt"),
            }
        )
        assert _rows(window) == ["alpha.txt", "delta.txt", "gamma.txt"]
        assert _selection_tab(window).get_label() == "Выделение (3)"
        assert not _painted(window, "beta.txt"), "the row kept its fill"
        assert _painted(window, "alpha.txt")
        assert beta in tab.visible_paths(), (
            "the object is no longer hidden, only unselected"
        )
    finally:
        _close(window)


def test_the_row_menu_drops_the_list_to_the_hint_at_one(
    gtk_display, pointer, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        _select(window, "alpha.txt", "beta.txt")
        _click_tab(window, "selection")
        assert _rows(window) == ["alpha.txt", "beta.txt"]

        _right_click(pointer, _row_widget(window, "beta.txt"))
        _menu_button(window).emit("clicked")
        _pump(0.1)

        assert tab.selected_paths == frozenset({_title(tmp_path, "alpha.txt")})
        assert _rows(window) == []
        assert _page(window) == "empty"
        assert _selection_tab(window).get_visible()
        assert _selection_tab(window).get_label() == "Выделение"
        assert _painted(window, "alpha.txt")
        assert not _painted(window, "beta.txt")
    finally:
        _close(window)


def test_a_right_click_alone_leaves_the_selection_alone(
    gtk_display, pointer, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        _select(window, "alpha.txt", "beta.txt", "gamma.txt")
        _click_tab(window, "selection")
        before = tab.selected_paths

        _right_click(pointer, _row_widget(window, "gamma.txt"))
        assert window._selection_panel._context_menu.is_open
        assert tab.selected_paths == before
        window._selection_panel._context_menu.close()
        assert not window._selection_panel._context_menu.is_open
        assert tab.selected_paths == before
    finally:
        _close(window)


# -- header actions -----------------------------------------------------------


def test_the_sort_controls_belong_to_the_selection_tab(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())
        controls = window._selection_panel.controls
        clear = window._bottom.clear_button

        _click_tab(window, "ops")
        assert not controls.get_visible()
        assert clear.get_visible()

        _click_tab(window, "selection")
        assert controls.get_visible()
        assert not clear.get_visible()
        assert not window._journal_panel.controls.get_visible()

        _click_tab(window, "journal")
        assert not controls.get_visible()
        assert window._journal_panel.controls.get_visible()
    finally:
        _close(window)


def test_the_summary_precedes_the_sort_menu_and_is_always_shown(
    gtk_display, tmp_path: Path
) -> None:
    """Folders, files and the files' total size sit before the sort controls."""
    _files(
        tmp_path,
        sizes={"alpha.txt": 10, "beta.txt": 300, "gamma.txt": 40, "delta.txt": 2000},
    )
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        panel = window._selection_panel
        summary = _by_class(panel.controls, "volna-sel-summary")[0]
        assert summary.get_next_sibling() is panel._sort_menu

        assert summary.get_visible()
        assert summary.get_text() == "0 папок · 0 файлов (0 Б)"

        _select(window, *_all_names())
        assert summary.get_text() == "1 папок · 4 файлов (2,3 КиБ)"

        _select(window, "Папка")
        assert summary.get_text() == "1 папок · 0 файлов (0 Б)"
    finally:
        _close(window)


def test_the_summary_includes_measured_folder_sizes(
    gtk_display, tmp_path: Path
) -> None:
    _files(
        tmp_path,
        sizes={"alpha.txt": 10, "beta.txt": 300, "gamma.txt": 40, "delta.txt": 2000},
    )
    (tmp_path / "Папка" / "inside.bin").write_bytes(b"x" * 100)
    (tmp_path / "Папка" / "nested" / "deeper").mkdir(parents=True)
    (tmp_path / "Папка" / "nested" / "deeper" / "deep.bin").write_bytes(b"x" * 200)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())
        panel = window._selection_panel
        summary = _by_class(panel.controls, "volna-sel-summary")[0]
        assert summary.get_text() == "1 папок · 4 файлов (2,3 КиБ)"

        tab = window._active_tab
        tab.apply_folder_size_settings(enabled=True, depth=1)

        assert _pump_until(
            lambda: summary.get_text() == "1 папок · 4 файлов (~2,4 КиБ)"
        )
    finally:
        _close(window)


def test_the_sort_choice_survives_a_new_selection(gtk_display, tmp_path: Path) -> None:
    """The order is the panel's session state, not a property of one set."""
    _files(
        tmp_path,
        sizes={"alpha.txt": 10, "beta.txt": 300, "gamma.txt": 40, "delta.txt": 2000},
    )
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, "alpha.txt", "beta.txt", "gamma.txt")
        _sort_option(window, "Размер").set_active(True)
        _sort_option(window, "По убыванию").set_active(True)
        _pump()
        assert _rows(window) == ["beta.txt", "gamma.txt", "alpha.txt"]

        # Another set arrives — the chosen order still applies to it.
        _select(window, "alpha.txt", "beta.txt", "gamma.txt", "delta.txt")
        _pump()
        assert _rows(window) == ["delta.txt", "beta.txt", "gamma.txt", "alpha.txt"]
    finally:
        _close(window)


def test_selected_folders_show_their_measured_size(gtk_display, tmp_path: Path) -> None:
    """The selection list follows folder sizes when the optional layer is on."""
    _files(tmp_path)
    (tmp_path / "Папка" / "inside.bin").write_bytes(b"x" * 100)
    (tmp_path / "Папка" / "nested" / "deeper").mkdir(parents=True)
    (tmp_path / "Папка" / "nested" / "deeper" / "deep.bin").write_bytes(b"x" * 200)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())
        panel = window._selection_panel
        folder = next(item for item in panel.rows if item.name == "Папка")
        assert folder.size_text == "—"

        tab = window._active_tab
        tab.apply_folder_size_settings(enabled=True, depth=1)

        assert _pump_until(
            lambda: (
                next(item for item in panel.rows if item.name == "Папка").size_text
                == "~100 Б"
            )
        )
    finally:
        _close(window)


def test_selection_size_sort_uses_measured_folder_sizes(
    gtk_display, tmp_path: Path
) -> None:
    _files(
        tmp_path,
        sizes={"alpha.txt": 10, "beta.txt": 300, "gamma.txt": 40, "delta.txt": 2000},
    )
    (tmp_path / "Папка" / "inside.bin").write_bytes(b"x" * 150)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())
        panel = window._selection_panel
        tab = window._active_tab
        tab.apply_folder_size_settings(enabled=True, depth=3)
        assert _pump_until(
            lambda: (
                next(item for item in panel.rows if item.name == "Папка").size_text
                == "150 Б"
            )
        )

        _sort_option(window, "Размер").set_active(True)
        _pump()
        assert _rows(window) == [
            "alpha.txt",
            "gamma.txt",
            "Папка",
            "beta.txt",
            "delta.txt",
        ]

        _sort_option(window, "По убыванию").set_active(True)
        _pump()
        assert _rows(window) == [
            "delta.txt",
            "beta.txt",
            "Папка",
            "gamma.txt",
            "alpha.txt",
        ]
    finally:
        _close(window)
