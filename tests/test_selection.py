"""Selection of listing items: the model, its lifecycle and Ctrl+A.

The selection is a tab's session state, not a GTK selection model: in «Значки»
one row holds several tiles and in «Подробности» a group caption sits between
items, so a model row is not an item (design/decisions/view/listing-selection.md).
The tests here keep its contract honest: click, Ctrl+click, Shift+click across
a range, select-all, and the pruning that keeps a hidden or vanished path out
for good.

GTK and ``volna`` modules are imported inside the tests: importing them at
module level would initialise GDK before the session Xvfb fixture sets DISPLAY
(see tests/conftest.py).
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.selection import Selection  # noqa: E402


def test_a_renamed_object_keeps_its_place_in_the_selection() -> None:
    selection = Selection().clicked("/d/a.txt").toggled("/d/b.txt")

    moved = selection.rewritten("/d/a.txt", "/d/c.txt")

    assert moved.paths == frozenset({"/d/c.txt", "/d/b.txt"})
    assert moved.current == "/d/b.txt"


def test_a_renamed_directory_moves_the_selected_paths_inside_it() -> None:
    selection = Selection(
        frozenset({"/d/photos/2026/a.jpg", "/d/notes.txt"}),
        "/d/photos/2026/a.jpg",
        "/d/notes.txt",
    )

    moved = selection.rewritten("/d/photos", "/d/pictures")

    assert moved.paths == frozenset({"/d/pictures/2026/a.jpg", "/d/notes.txt"})
    assert moved.anchor == "/d/pictures/2026/a.jpg"
    assert moved.current == "/d/notes.txt"


def test_a_renamed_directory_moves_its_own_path_in_the_selection() -> None:
    selection = Selection().clicked("/d/photos")

    moved = selection.rewritten("/d/photos", "/d/pictures")

    assert moved.paths == frozenset({"/d/pictures"})
    assert moved.current == "/d/pictures"


def test_a_rename_leaves_a_selection_elsewhere_alone() -> None:
    selection = Selection().clicked("/d/a.txt")

    assert selection.rewritten("/d/b.txt", "/d/c.txt") is selection


# -- the model -----------------------------------------------------------------


def test_a_click_selects_exactly_one_item() -> None:
    selection = Selection().clicked("/d/a")

    assert selection.paths == frozenset({"/d/a"})
    assert selection.anchor == "/d/a"
    assert selection.current == "/d/a"


def test_a_repeated_click_keeps_the_item_selected() -> None:
    """A second click is not a toggle: the item must stay selected."""
    selection = Selection().clicked("/d/a").clicked("/d/a")

    assert selection.paths == frozenset({"/d/a"})
    assert selection.current == "/d/a"


def test_ctrl_click_toggles_and_keeps_the_rest() -> None:
    selection = Selection().clicked("/d/a").toggled("/d/b")

    assert selection.paths == frozenset({"/d/a", "/d/b"})
    assert selection.current == "/d/b"

    dropped = selection.toggled("/d/a")

    assert dropped.paths == frozenset({"/d/b"})
    assert dropped.anchor == "/d/a", "the next range starts at the last click"
    assert dropped.current == "/d/b", "dropping another item keeps the outline"


def test_ctrl_click_off_the_current_item_drops_the_outline() -> None:
    selection = Selection().clicked("/d/a").toggled("/d/a")

    assert selection.paths == frozenset()
    assert selection.current is None


def test_a_range_covers_the_clicked_span_and_keeps_the_anchor() -> None:
    selection = Selection().clicked("/d/b").ranged(("/d/a", "/d/b", "/d/c"), "/d/c")

    assert selection.paths == frozenset({"/d/a", "/d/b", "/d/c"})
    assert selection.anchor == "/d/b", "the far end of a range is not the anchor"
    assert selection.current == "/d/c"


def test_a_range_without_an_anchor_is_a_single_click() -> None:
    selection = Selection().ranged(("/d/a",), "/d/a")

    assert selection.paths == frozenset({"/d/a"})
    assert selection.anchor == "/d/a"


def test_shift_after_select_all_keeps_the_range_anchor() -> None:
    selection = Selection().clicked("/d/b").all_of(("/d/a", "/d/b", "/d/c"))

    assert selection.paths == frozenset({"/d/a", "/d/b", "/d/c"})
    assert selection.anchor == "/d/b"
    assert selection.current == "/d/b"


def test_a_band_takes_exactly_what_it_covered() -> None:
    selection = Selection().clicked("/d/a").banded({"/d/a", "/d/b", "/d/c"})

    assert selection.paths == frozenset({"/d/a", "/d/b", "/d/c"})
    assert selection.anchor is None
    assert selection.current is None


def test_removing_one_object_keeps_the_rest_and_its_marks() -> None:
    selection = (
        Selection().clicked("/d/a").toggled("/d/b").toggled("/d/c").toggled("/d/a")
    )

    after = selection.removed("/d/b")

    assert after.paths == frozenset({"/d/c"})
    assert after.anchor == "/d/a", "an anchor that is still selected stays"
    assert after.current == "/d/c", "the outline stays on the current item"
    assert selection.removed("/d/missing") is selection


def test_removing_the_current_object_drops_the_outline_and_anchor() -> None:
    selection = Selection().clicked("/d/a").toggled("/d/b")

    after = selection.removed("/d/b")

    assert after.paths == frozenset({"/d/a"})
    assert after.current is None
    assert after.anchor is None, "a range cannot start at a removed object"


def test_an_empty_click_clears_the_set_and_the_anchor() -> None:
    selection = Selection().clicked("/d/a").cleared()

    assert selection.paths == frozenset()
    assert selection.anchor is None
    assert selection.current is None


def test_pruning_drops_paths_gone_from_the_directory_for_good() -> None:
    """A path the directory no longer has leaves the set and never comes back."""
    selection = Selection().clicked("/d/a").toggled("/d/b").toggled("/d/c")

    kept = selection.retained({"/d/a", "/d/c"})

    assert kept.paths == frozenset({"/d/a", "/d/c"})
    assert kept.retained({"/d/a", "/d/b", "/d/c"}).paths == frozenset({"/d/a", "/d/c"})


def test_pruning_keeps_an_anchor_that_is_visible_but_not_selected() -> None:
    """A Ctrl+click off the anchor leaves a usable range start."""
    selection = Selection().clicked("/d/a").toggled("/d/b").toggled("/d/a")

    assert selection.paths == frozenset({"/d/b"})
    kept = selection.retained({"/d/a", "/d/b"})
    assert kept.anchor == "/d/a"


def test_pruning_drops_an_anchor_that_left_the_listing() -> None:
    selection = Selection().clicked("/d/a").toggled("/d/b").toggled("/d/a")

    pruned = selection.retained({"/d/b"})

    assert pruned.paths == frozenset({"/d/b"})
    assert pruned.anchor is None
    assert pruned.current == "/d/b"


def test_pruning_is_a_no_op_when_everything_is_still_visible() -> None:
    selection = Selection().clicked("/d/a").toggled("/d/b")

    assert selection.retained({"/d/a", "/d/b", "/d/c"}) is selection


# -- the tab -------------------------------------------------------------------

_DAY = 86_400.0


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


def _files(root: Path) -> Path:
    for name in ("alpha.txt", "beta.txt", "gamma.txt"):
        (root / name).write_text("x", encoding="utf-8")

    hidden = root / ".hidden"
    hidden.write_text("x", encoding="utf-8")
    stamp = time.time() - 2 * _DAY
    import os

    os.utime(hidden, (stamp, stamp))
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


def _ready(window: object, expected: set[str]) -> bool:
    from volna.core import ScanState

    tab = window._active_tab
    view = tab._views[tab.view_mode]
    if tab.model.state is not ScanState.READY:
        return False

    return {item.path for item in _visible_items(view)} == expected


def _visible_items(view: object):
    """Item objects of the model rows the mode currently shows."""
    from volna.views.columns import ColumnsView
    from volna.views.details import DetailsView
    from volna.views.icons import IconsView, TileRow

    if isinstance(view, DetailsView):
        return [
            row
            for row in (
                view.store.get_item(index) for index in range(view.store.get_n_items())
            )
            if hasattr(row, "size_text")
        ]

    if isinstance(view, ColumnsView):
        return [
            item
            for group in (
                view.store.get_item(index) for index in range(view.store.get_n_items())
            )
            for item in group.items
        ]

    assert isinstance(view, IconsView)
    if view._grouped:
        return [
            item
            for row in (
                view._rows.get_item(index) for index in range(view._rows.get_n_items())
            )
            if isinstance(row, TileRow)
            for item in row.items
        ]

    return [
        view._grid_store.get_item(index)
        for index in range(view._grid_store.get_n_items())
    ]


class _Gesture:
    """The two things the click routing reads from a real gesture."""

    def __init__(self, state=None) -> None:
        from gi.repository import Gdk

        self.state = Gdk.ModifierType(0) if state is None else state

    def get_current_event_state(self):
        return self.state

    def set_state(self, _state) -> None:
        pass


def _marked(root: object, path: str) -> object | None:
    for widget in _walk(root):
        item = getattr(widget, "volna_item", None)
        if item is not None and item.path == path:
            return widget

    return None


def _await_painted(
    view: object, path: str, css_class: str = "volna-selected", timeout: float = 5.0
) -> bool:
    """Whether the view painted ``path`` once its widget exists and is laid out."""
    if not _pump_until(lambda: _marked(view.widget, path) is not None, timeout):
        return False

    _pump(0.05)
    return _painted(view, path, css_class)


def _painted(view: object, path: str, css_class: str = "volna-selected") -> bool:
    """Whether the widget showing ``path`` (or its row) carries the state class."""
    widget = _marked(view.widget, path)
    assert widget is not None, f"no widget shows {path}"

    node = widget
    while node is not None and node is not view.widget:
        if node.has_css_class(css_class):
            return True
        node = node.get_parent()

    return False


def _press(
    view: object,
    path: str,
    *,
    ctrl: bool = False,
    shift: bool = False,
    button: int = 1,
) -> bool:
    """Click the widget showing ``path`` the way the gesture controller would."""
    import gi

    gi.require_version("Graphene", "1.0")
    from gi.repository import Gdk, Graphene

    assert _pump_until(
        lambda: (
            (found := _marked(view.widget, path)) is not None and found.get_mapped()
        ),
        timeout=5.0,
    ), f"no widget shows {path}"
    # The bounds of a freshly bound row are meaningless until it is allocated.
    _pump(0.05)

    widget = _marked(view.widget, path)
    assert widget is not None, f"no widget shows {path}"

    ok, rect = widget.compute_bounds(view.widget)
    assert ok
    middle = Graphene.Point().init(
        rect.origin.x + rect.size.width / 2, rect.origin.y + rect.size.height / 2
    )
    ok, point = view.widget.compute_point(view._click_root, middle)
    assert ok

    state = Gdk.ModifierType(0)
    if ctrl:
        state |= Gdk.ModifierType.CONTROL_MASK
    if shift:
        state |= Gdk.ModifierType.SHIFT_MASK

    pressed = view._handle_group_press(button, point.x, point.y, _Gesture(state))
    # A click ends with a release: some primary presses wait for it so a drag
    # from a selected member can still carry the whole set.
    view._on_group_released(None, 1, point.x, point.y)
    return pressed


def _press_on(view: object, widget: object, *, button: int = 1) -> bool:
    import gi

    gi.require_version("Graphene", "1.0")
    from gi.repository import Graphene

    ok, rect = widget.compute_bounds(view.widget)
    assert ok
    middle = Graphene.Point().init(
        rect.origin.x + rect.size.width / 2, rect.origin.y + rect.size.height / 2
    )
    ok, point = view.widget.compute_point(view._click_root, middle)
    assert ok

    return view._handle_group_press(button, point.x, point.y, _Gesture())


def _press_blank(view: object) -> bool:
    """Click below the last row, in the empty tail of the listing."""
    height = view.widget.get_height()
    return view._handle_group_press(1, 20, max(1, height - 4), _Gesture())


def _await_listing(window: object, root: Path, extra: tuple[str, ...] = ()) -> bool:
    """Wait until the tab shows the three test files (plus ``extra``)."""
    expected = {
        _title(root, name) for name in ("alpha.txt", "beta.txt", "gamma.txt", *extra)
    }
    return _pump_until(lambda: _ready(window, expected))


def _title(path: Path, name: str) -> str:
    return str(path / name)


def test_a_click_selects_the_item_and_paints_it(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        view = tab._views[tab.view_mode]

        assert not _press(view, _title(tmp_path, "beta.txt"))
        _pump()

        assert tab.selected_paths == frozenset({_title(tmp_path, "beta.txt")})
        assert tab.selection.current == _title(tmp_path, "beta.txt")
        assert _painted(view, _title(tmp_path, "beta.txt"))
        assert _painted(view, _title(tmp_path, "beta.txt"), "volna-current")
        assert not _painted(view, _title(tmp_path, "alpha.txt"))

        _press(view, _title(tmp_path, "gamma.txt"))
        _pump()
        assert tab.selected_paths == frozenset({_title(tmp_path, "gamma.txt")})
        assert _painted(view, _title(tmp_path, "gamma.txt"))
        assert not _painted(view, _title(tmp_path, "beta.txt")), (
            "the previous row kept its fill"
        )
    finally:
        _close(window)


def test_ctrl_click_adds_and_removes(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        view = tab._views[tab.view_mode]

        _press(view, _title(tmp_path, "alpha.txt"))
        _press(view, _title(tmp_path, "gamma.txt"), ctrl=True)
        _pump()
        assert tab.selected_paths == frozenset(
            {_title(tmp_path, "alpha.txt"), _title(tmp_path, "gamma.txt")}
        )

        _press(view, _title(tmp_path, "alpha.txt"), ctrl=True)
        _pump()
        assert tab.selected_paths == frozenset({_title(tmp_path, "gamma.txt")})
    finally:
        _close(window)


def test_shift_click_ranges_from_the_anchor(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        view = tab._views[tab.view_mode]

        _press(view, _title(tmp_path, "alpha.txt"))
        _press(view, _title(tmp_path, "gamma.txt"), shift=True)
        _pump()

        assert tab.selected_paths == frozenset(
            {
                _title(tmp_path, "alpha.txt"),
                _title(tmp_path, "beta.txt"),
                _title(tmp_path, "gamma.txt"),
            }
        )
        assert tab.selection.anchor == _title(tmp_path, "alpha.txt")
        assert tab.selection.current == _title(tmp_path, "gamma.txt")
    finally:
        _close(window)


def test_a_blank_click_clears_the_selection(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        view = tab._views[tab.view_mode]

        _press(view, _title(tmp_path, "beta.txt"))
        _pump()
        assert tab.selected_paths

        _press_blank(view)
        _pump()
        assert tab.selected_paths == frozenset()
        assert not _painted(view, _title(tmp_path, "beta.txt"))
    finally:
        _close(window)


@pytest.mark.parametrize("mode", ["details", "icons", "columns"])
def test_a_right_click_on_an_unselected_row_selects_it_and_opens_its_menu(
    mode: str, gtk_display, tmp_path: Path
) -> None:
    """The row under the pointer becomes the explicit single selection.

    The selection is replaced before the menu opens, so the target has a
    permanent mark instead of the transient hover the popover would hide
    (design/decisions/files/context-menu-selection-target.md).
    """
    from volna.display import ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        assert _pump_until(lambda: _ready(window, expected))
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode(mode))
        assert _pump_until(lambda: tab.view_mode is ViewMode(mode))
        view = tab._views[ViewMode(mode)]
        alpha = _title(tmp_path, "alpha.txt")
        beta = _title(tmp_path, "beta.txt")
        gamma = _title(tmp_path, "gamma.txt")

        _press(view, alpha)
        _press(view, gamma, ctrl=True)
        _pump()
        assert _painted(view, alpha) and _painted(view, gamma)

        _press(view, beta, button=3)
        _pump()
        try:
            assert tab.selection == Selection().clicked(beta), (
                f"{mode}: the right click did not select its target"
            )
            assert tab._context_popover is not None, f"{mode}: no menu on the target"
            assert _pump_until(lambda: tab._context_popover.get_visible())
            labels = [
                label.get_text()
                for label in _by_class(tab._context_popover, "volna-menu-label")
            ]
            assert "Копировать имя" in labels, f"{mode}: the menu missed its target"
            assert "Переименовать…" in labels, f"{mode}: the menu missed its target"
            assert "Копировать имена" not in labels, (
                f"{mode}: the menu kept the previous set"
            )
            assert _painted(view, beta), f"{mode}: the target is not painted"
            assert not _painted(view, alpha) and not _painted(view, gamma), (
                f"{mode}: the replaced selection stayed painted"
            )
        finally:
            tab._popdown_item_menu()
            _pump()

        assert tab.selection == Selection().clicked(beta)
        assert _painted(view, beta)
        assert not _painted(view, alpha) and not _painted(view, gamma)
    finally:
        _close(window)


@pytest.mark.parametrize("mode", ["details", "icons", "columns"])
def test_a_right_click_inside_the_selection_opens_the_menu_for_the_whole_set(
    mode: str, gtk_display, tmp_path: Path
) -> None:
    """The selection stays the target and stays painted while the menu is open."""
    from volna.display import ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        assert _pump_until(lambda: _ready(window, expected))
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode(mode))
        assert _pump_until(lambda: tab.view_mode is ViewMode(mode))
        view = tab._views[ViewMode(mode)]
        alpha = _title(tmp_path, "alpha.txt")
        beta = _title(tmp_path, "beta.txt")
        gamma = _title(tmp_path, "gamma.txt")

        _press(view, alpha)
        _press(view, gamma, ctrl=True)
        _pump()
        before = tab.selection

        _press(view, alpha, button=3)
        _pump()
        try:
            assert tab._context_popover is not None, f"{mode}: no menu on the selection"
            assert _pump_until(lambda: tab._context_popover.get_visible())
            labels = [
                label.get_text()
                for label in _by_class(tab._context_popover, "volna-menu-label")
            ]
            assert "Копировать имена" in labels, f"{mode}: the menu missed the set"
            assert "Переименовать…" not in labels, (
                f"{mode}: the menu offered one target"
            )
            assert tab.selection == before, f"{mode}: opening the menu moved the set"
            assert _painted(view, alpha) and _painted(view, gamma)
            assert not _painted(view, beta)
        finally:
            tab._popdown_item_menu()
            _pump()

        assert tab.selection == before
        assert _painted(view, alpha) and _painted(view, gamma)
    finally:
        _close(window)


def test_a_group_caption_is_not_selectable(gtk_display, tmp_path: Path) -> None:
    from volna.display import Grouping, ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode.ICONS, grouping=Grouping.DATE)
        assert _pump_until(
            lambda: any(
                label.get_mapped() and label.get_width() > 0
                for label in _by_class(tab.widget, "volna-group-title")
            )
        ), "the grouped listing shows no caption"

        caption = [
            label
            for label in _by_class(tab.widget, "volna-group-title")
            if label.get_mapped()
        ]
        before = tab.selection

        _press_on(tab._active_view, caption[0])
        _pump()

        # A caption click folds its group; it never selects anything, and the
        # caption itself is not painted as a selected row.
        assert tab._collapsed_groups, "the caption click did not reach the group"
        assert tab.selection == before
        assert not caption[0].has_css_class("volna-selected")
    finally:
        _close(window)


def test_deselect_takes_one_object_out_and_repaints_the_listing(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        view = tab._views[tab.view_mode]
        alpha, beta, gamma = (
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        )
        _press(view, alpha)
        _press(view, beta, ctrl=True)
        _press(view, gamma, ctrl=True)
        _pump()
        assert tab.selected_paths == frozenset({alpha, beta, gamma})

        assert tab.deselect(beta)

        assert tab.selected_paths == frozenset({alpha, gamma})
        assert not _painted(view, beta), "the removed row kept its fill"
        assert _painted(view, alpha) and _painted(view, gamma)
        in_order = [path for path in tab.visible_paths() if path in {alpha, gamma}]
        assert [item.path for item in tab.selected_items()] == in_order
        assert not tab.deselect(beta), "removing a path that is not selected"
    finally:
        _close(window)


def test_the_selection_survives_a_mode_switch(gtk_display, tmp_path: Path) -> None:
    from volna.display import ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        _press(tab._views[tab.view_mode], _title(tmp_path, "beta.txt"))
        _pump()

        for mode in (ViewMode.ICONS, ViewMode.COLUMNS, ViewMode.DETAILS):
            tab.update_view_settings(view_mode=mode)
            assert _pump_until(
                lambda mode=mode: (
                    tab.view_mode is mode
                    and _await_painted(tab._views[mode], _title(tmp_path, "beta.txt"))
                )
            ), f"{mode}: the selection was not painted after the switch"
            assert tab.selected_paths == frozenset({_title(tmp_path, "beta.txt")}), mode
    finally:
        _close(window)


def test_sorting_grouping_and_zoom_keep_the_selection(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import SortKey
    from volna.display import Grouping, ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        tab = window._active_tab
        assert _pump_until(lambda: _ready(window, expected))
        selected = _title(tmp_path, "beta.txt")
        _press(tab._views[tab.view_mode], selected)
        _pump()

        tab.update_view_settings(sort_key=SortKey.NAME, reverse=True)
        assert _pump_until(lambda: _await_painted(tab._views[tab.view_mode], selected))
        assert tab.selected_paths == frozenset({selected})

        tab.update_view_settings(view_mode=ViewMode.ICONS, grouping=Grouping.SIZE)
        assert _pump_until(lambda: _await_painted(tab._views[ViewMode.ICONS], selected))
        assert tab.selected_paths == frozenset({selected})

        tab.update_view_settings(zoom=120)
        assert _pump_until(lambda: _await_painted(tab._views[ViewMode.ICONS], selected))
        assert tab.selected_paths == frozenset({selected})
    finally:
        _close(window)


def test_selected_items_are_the_loaded_items_in_display_order(
    gtk_display, tmp_path: Path
) -> None:
    """Copy and move take paths in reading order, not model indices."""
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        tab = window._active_tab
        assert _pump_until(lambda: _ready(window, expected))
        view = tab._views[tab.view_mode]

        gamma = _title(tmp_path, "gamma.txt")
        alpha = _title(tmp_path, "alpha.txt")
        _press(view, gamma)
        _press(view, alpha, ctrl=True)
        _pump()

        assert tab.selected_paths == frozenset({alpha, gamma})
        in_order = [path for path in tab.visible_paths() if path in {alpha, gamma}]
        assert [item.path for item in tab.selected_items()] == in_order
    finally:
        _close(window)


def test_another_tab_keeps_its_own_selection(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        first = window._active_tab
        _press(first._views[first.view_mode], _title(tmp_path, "beta.txt"))
        _pump()

        window.activate_action("win.new-tab", None)
        assert _pump_until(lambda: window._active_tab is not first)
        assert window._active_tab.selected_paths == frozenset()
    finally:
        _close(window)


def test_navigating_clears_the_selection(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        _press(tab._views[tab.view_mode], _title(tmp_path, "beta.txt"))
        _pump()
        assert tab.selected_paths

        sub = tmp_path / "sub"
        sub.mkdir()
        tab.navigate(sub)
        assert tab.selected_paths == frozenset()
    finally:
        _close(window)


def test_the_filter_hides_rows_without_unselecting_them(
    gtk_display, tmp_path: Path
) -> None:
    """A query narrows the listing; it is not a change to the set.

    A filtered-out path stays selected and stays in selected_entries() and
    selected_items(); clearing the query brings its outline back, because the
    set never lost it (design/decisions/view/selection-keeps-filtered.md).
    """
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        view = tab._views[tab.view_mode]
        alpha, beta = _title(tmp_path, "alpha.txt"), _title(tmp_path, "beta.txt")
        _press(view, alpha)
        _press(view, beta, ctrl=True)
        _pump()
        assert tab.selected_paths == frozenset({alpha, beta})

        tab.set_filter(text="alp")
        assert _pump_until(lambda: tab.visible_paths() == (alpha,))
        _pump(0.2)
        assert tab.selected_paths == frozenset({alpha, beta})
        assert {entry.path for entry in tab.selected_entries()} == {alpha, beta}
        assert {item.path for item in tab.selected_items()} == {alpha, beta}
        assert _painted(view, alpha)

        tab.set_filter(text="")
        assert _pump_until(lambda: len(tab.visible_paths()) == 3)
        assert tab.selected_paths == frozenset({alpha, beta})
        assert _await_painted(view, beta), "the fill did not come back with the row"
        assert _painted(view, beta, "volna-current"), (
            "the current mark did not come back with the row"
        )
        assert _painted(view, alpha)
    finally:
        _close(window)


def test_hiding_hidden_files_keeps_them_selected(gtk_display, tmp_path: Path) -> None:
    """«Скрытые файлы» off hides entries; it does not unselect them.

    Hiding entries from the listing is a view choice, not a change to the
    directory: the set keeps the path and brings the outline back when the
    files are shown again (design/decisions/view/selection-keeps-hidden.md).
    """
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name)
            for name in ("alpha.txt", "beta.txt", "gamma.txt", ".hidden")
        }
        tab = window._active_tab
        tab.update_view_settings(show_hidden=True)
        assert _pump_until(lambda: _ready(window, expected))
        hidden = _title(tmp_path, ".hidden")
        _press(tab._views[tab.view_mode], hidden)
        _pump()
        assert tab.selected_paths == frozenset({hidden})

        tab.update_view_settings(show_hidden=False)
        assert _pump_until(lambda: hidden not in tab.visible_paths())
        _pump(0.2)
        assert tab.selected_paths == frozenset({hidden})
        assert [entry.path for entry in tab.selected_entries()] == [hidden]
        assert [item.path for item in tab.selected_items()] == [hidden]

        tab.update_view_settings(show_hidden=True)
        assert _pump_until(lambda: _ready(window, expected))
        assert tab.selected_paths == frozenset({hidden})
        assert _pump_until(lambda: _painted(tab._views[tab.view_mode], hidden)), (
            "the outline did not come back with the file"
        )
    finally:
        _close(window)


def test_a_collapsed_group_keeps_its_selected_objects(
    gtk_display, tmp_path: Path
) -> None:
    """Collapsing a group hides rows; it does not unselect what it hides."""
    from volna.display import Grouping, ViewMode
    from volna.display.grouping import DateGrouping

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode.ICONS, grouping=Grouping.DATE)
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        assert _pump_until(lambda: _ready(window, expected))

        groups = DateGrouping().groups(tab._filtered_entries(), now=time.time())
        group = next(entry for entry in groups if entry.entries and entry.key)
        first = group.entries[0]
        _press(tab._views[ViewMode.ICONS], first.path)
        _pump()
        assert tab.selected_paths == frozenset({first.path})

        tab._collapsed_groups.add(group.key)
        tab._schedule_refresh()
        assert _pump_until(lambda: tab._active_view._rows.get_n_items() > 0)
        _pump(0.2)
        assert first.path not in tab.visible_paths()
        assert tab.selected_paths == frozenset({first.path})
        assert [entry.path for entry in tab.selected_entries()] == [first.path]

        tab._collapsed_groups.clear()
        tab._schedule_refresh()
        assert _await_painted(tab._views[ViewMode.ICONS], first.path), (
            "the outline did not come back with the expanded group"
        )
        assert tab.selected_paths == frozenset({first.path})
    finally:
        _close(window)


def test_a_vanished_path_leaves_the_selection(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        gone = _title(tmp_path, "beta.txt")
        _press(tab._views[tab.view_mode], gone)
        _pump()
        assert tab.selected_paths == frozenset({gone})

        (tmp_path / "beta.txt").unlink()
        tab.forget_entries([gone])
        assert _pump_until(lambda: tab.selected_paths == frozenset())
    finally:
        _close(window)


def test_a_rescan_keeps_the_selection_of_the_paths_that_remain(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        kept = _title(tmp_path, "beta.txt")
        _press(tab._views[tab.view_mode], kept)
        _pump()

        tab.reload()
        assert _pump_until(lambda: tab.model.state.name == "READY")
        _pump(0.2)
        assert tab.selected_paths == frozenset({kept})
    finally:
        _close(window)


def test_ctrl_a_selects_every_visible_item(gtk_display, tmp_path: Path) -> None:
    """Visible means what the listing shows: the filter and hidden files count."""
    from volna.display import ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode.ICONS)
        assert _pump_until(lambda: _ready(window, expected))

        assert tab.select_all()
        _pump()
        assert tab.selected_paths == frozenset(expected)

        # A second press changes nothing.
        tab.select_all()
        _pump()
        assert tab.selected_paths == frozenset(expected)

        # The filter narrows the listing but keeps the set; Ctrl+A then takes
        # what the query shows, which is how a filtered set is narrowed.
        gamma = _title(tmp_path, "gamma.txt")
        tab.set_filter(text="gam")
        assert _pump_until(lambda: tab.visible_paths() == (gamma,))
        _pump(0.2)
        assert tab.selected_paths == frozenset(expected), "the filter changed the set"

        tab.select_all()
        _pump()
        assert tab.selected_paths == frozenset({gamma})
    finally:
        _close(window)


def test_select_all_skips_a_collapsed_group(gtk_display, tmp_path: Path) -> None:
    from volna.display import Grouping, ViewMode
    from volna.display.grouping import DateGrouping

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode.ICONS, grouping=Grouping.DATE)
        assert _pump_until(
            lambda: _ready(
                window,
                {
                    _title(tmp_path, "alpha.txt"),
                    _title(tmp_path, "beta.txt"),
                    _title(tmp_path, "gamma.txt"),
                },
            )
        )

        tab.update_view_settings(show_hidden=True)
        assert _pump_until(lambda: _title(tmp_path, ".hidden") in tab.visible_paths())

        groups = DateGrouping().groups(tab._filtered_entries(), now=time.time())
        collapsed = next(group for group in groups if group.entries and group.key)
        tab._collapsed_groups.add(collapsed.key)
        tab._schedule_refresh()
        assert _pump_until(
            lambda: (
                tab.visible_paths()
                and not (
                    {entry.path for entry in collapsed.entries}
                    & set(tab.visible_paths())
                )
            )
        )

        tab.select_all()
        paths = tab.selected_paths
        assert paths, "nothing was selected"
        assert not (paths & {entry.path for entry in collapsed.entries}), (
            "a collapsed group was selected"
        )
        assert paths == frozenset(tab.visible_paths())
    finally:
        _close(window)


def _hold_control(pressed: bool) -> None:
    """Press or release Ctrl through XTest, so the next press carries it."""
    x11, xtst, display = _x11_keys()
    try:
        code = x11.XKeysymToKeycode(display, x11.XStringToKeysym(b"Control_L"))
        xtst.XTestFakeKeyEvent(display, code, pressed, 0)
        x11.XFlush(display)
    finally:
        x11.XCloseDisplay(display)
    _pump(0.1)


def _drag_rectangle(pointer, view: object) -> None:
    """Press in the empty tail of the listing and drag over the top rows."""
    origin = pointer.origin(view.widget)
    width, height = view.widget.get_width(), view.widget.get_height()
    pointer.move(origin[0] + 20, origin[1] + height - 40)
    pointer.press()
    pointer.move(origin[0] + width - 20, origin[1] + 5)


@pytest.mark.parametrize("mode", ["details", "icons", "columns"])
def test_a_drag_on_empty_space_selects_what_it_covers(
    mode: str, gtk_display, pointer, tmp_path: Path
) -> None:
    """A rubber band replaces the selection and previews it while dragging."""
    from volna.display import ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode(mode))
        assert _pump_until(lambda: tab.view_mode is ViewMode(mode))
        view = tab._views[ViewMode(mode)]
        item = _title(tmp_path, "alpha.txt")
        assert _pump_until(
            lambda: (
                (found := _marked(view.widget, item)) is not None
                and found.get_mapped()
                and found.get_width() > 0
            )
        ), f"{mode}: the listing never laid out"
        _pump(0.3)
        assert not tab.selected_paths

        _drag_rectangle(pointer, view)

        assert tab.selected_paths == frozenset(expected), (
            f"{mode}: the drag did not preview"
        )
        pointer.release()
        assert tab.selected_paths == frozenset(expected)
        assert not view._band.get_visible()
    finally:
        _close(window)


def test_a_ctrl_drag_adds_to_the_selection(
    gtk_display, pointer, tmp_path: Path
) -> None:
    """Ctrl makes the band additive: the painted items stay selected."""
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        view = tab._views[tab.view_mode]
        kept = _title(tmp_path, "alpha.txt")
        _press(view, kept)
        _pump()
        assert tab.selected_paths == frozenset({kept})

        _hold_control(True)
        try:
            # A real Ctrl+click on empty space must not clear what is selected,
            # or the additive drag would start from an empty set.
            origin = pointer.origin(view.widget)
            pointer.move(origin[0] + 20, origin[1] + view.widget.get_height() - 40)
            pointer.press()
            pointer.release()
            _pump(0.1)
            assert tab.selected_paths == frozenset({kept})

            _drag_rectangle(pointer, view)
            _pump(0.1)
            assert tab.selected_paths == frozenset(expected)
            pointer.release()
        finally:
            _hold_control(False)
        assert tab.selected_paths == frozenset(expected)
    finally:
        _close(window)


def _x11_keys() -> tuple[object, object, object]:
    """XTest handles for a real key press; skip when the libraries are absent."""
    import ctypes
    import ctypes.util

    x11_path = ctypes.util.find_library("X11")
    xtst_path = ctypes.util.find_library("Xtst")
    if x11_path is None or xtst_path is None:
        pytest.skip("libX11/libXtst are not installed")

    x11 = ctypes.CDLL(x11_path)
    xtst = ctypes.CDLL(xtst_path)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XStringToKeysym.restype = ctypes.c_ulong
    x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
    x11.XKeysymToKeycode.restype = ctypes.c_ubyte
    x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    xtst.XTestFakeKeyEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_ulong,
    ]

    display = x11.XOpenDisplay(None)
    assert display, "cannot open the X display"
    return x11, xtst, display


def _fake_key(x11: object, xtst: object, display: object, name: str) -> None:
    keycode = x11.XKeysymToKeycode(display, x11.XStringToKeysym(name.encode()))
    xtst.XTestFakeKeyEvent(display, keycode, True, 0)
    xtst.XTestFakeKeyEvent(display, keycode, False, 0)


# The selection and accent tokens of theme.css's own fallbacks (the palette a
# widget test gets from the ``project_theme`` fixture).
_SELECTED = (0x43, 0x45, 0x4A)
_ACCENT = (0x35, 0x74, 0xF0)


@pytest.mark.parametrize("mode", ["details", "icons", "columns"])
def test_the_selected_row_is_painted_with_the_selection_token(
    mode: str, gtk_display, project_theme, x11_region, tmp_path: Path
) -> None:
    """The class is half the job; the cascade has to paint it.

    A pixel check is the only one that sees the result: a later, more specific
    rule (the row's own hover, the cell background, the toolkit's row) can
    leave the class on the widget and the row unselected on screen.
    """
    from volna.display import ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        assert _pump_until(lambda: _ready(window, expected))
        tab = window._active_tab
        tab.update_view_settings(view_mode=ViewMode(mode))
        assert _pump_until(lambda: tab.view_mode is ViewMode(mode))
        view = tab._views[ViewMode(mode)]

        path = _title(tmp_path, "gamma.txt")
        _press(view, path)
        assert _pump_until(lambda: tab.selected_paths == frozenset({path}))
        _pump(0.3)

        widget = _marked(view.widget, path)
        assert widget is not None
        window.present()
        _pump(0.2)
        surface = window.get_surface()
        assert surface is not None
        assert window.get_child().get_height() == surface.get_height(), (
            "the window content does not fill the surface"
        )

        ok, bounds = widget.compute_bounds(window)
        assert ok
        colours = x11_region(
            surface,
            int(bounds.get_x()),
            int(bounds.get_y()),
            int(bounds.get_width()),
            int(bounds.get_height()),
        )
        assert colours, "the row shows no pixels"
        assert colours[_SELECTED] > 0, (
            f"{mode}: the item is not filled with the selection token: "
            f"{colours.most_common(4)}"
        )
        # A 1 px outline is drawn with partial coverage at the item's edges:
        # accept a shade near the token, not the exact value.
        outlined = sum(
            count
            for colour, count in colours.items()
            if max(
                abs(channel - accent)
                for channel, accent in zip(colour, _ACCENT, strict=True)
            )
            <= 24
        )
        assert outlined > 0, (
            f"{mode}: the current item has no accent outline: {colours.most_common(4)}"
        )
    finally:
        _close(window)


def test_the_band_rectangle_is_painted(
    gtk_display, project_theme, x11_region, pointer, tmp_path: Path
) -> None:
    """The rectangle must be on screen while dragging, not just in the widget tree."""
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = window._active_tab
        view = tab._views[tab.view_mode]
        surface = window.get_surface()
        assert surface is not None
        assert window.get_child().get_height() == surface.get_height(), (
            "the window content does not fill the surface"
        )

        _drag_rectangle(pointer, view)
        _pump(0.2)
        band = view._band
        assert band.get_visible(), "the band is not on screen"

        ok, bounds = band.compute_bounds(window)
        assert ok
        colours = x11_region(
            surface,
            int(bounds.get_x()),
            int(bounds.get_y()),
            int(bounds.get_width()),
            int(bounds.get_height()),
        )
        assert colours, "the band shows no pixels"
        bordered = sum(
            count
            for colour, count in colours.items()
            if max(
                abs(channel - accent)
                for channel, accent in zip(colour, _ACCENT, strict=True)
            )
            <= 24
        )
        assert bordered > 0, f"the band has no accent border: {colours.most_common(4)}"
        pointer.release()
    finally:
        _close(window)


def test_ctrl_a_reaches_the_listing_under_the_finger(
    gtk_display, pointer, tmp_path: Path
) -> None:
    """A real Ctrl+A with the focus in the listing selects every visible item."""
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        assert _pump_until(lambda: _ready(window, expected))
        tab = window._active_tab
        view = tab._views[tab.view_mode]

        # Clicking a row gives the listing the focus the shortcut is scoped to.
        path = _title(tmp_path, "beta.txt")
        assert _pump_until(
            lambda: (
                (found := _marked(view.widget, path)) is not None
                and found.get_mapped()
                and found.get_width() > 0
            )
        ), "the row was never laid out"
        _pump(0.2)
        widget = _marked(view.widget, path)
        assert widget is not None
        x, y = pointer.origin(widget)
        pointer.move(x + widget.get_width() // 2, y + widget.get_height() // 2)
        pointer.press()
        pointer.release()
        _pump(0.2)
        assert tab.selected_paths == frozenset({_title(tmp_path, "beta.txt")})

        focus = window.get_focus()
        assert focus is not None and focus.get_root() is not None
        assert focus.is_ancestor(tab.widget), "the focus is not inside the listing"

        x11, xtst, display = _x11_keys()
        try:
            control = x11.XKeysymToKeycode(display, x11.XStringToKeysym(b"Control_L"))
            xtst.XTestFakeKeyEvent(display, control, True, 0)
            _fake_key(x11, xtst, display, "a")
            xtst.XTestFakeKeyEvent(display, control, False, 0)
            x11.XFlush(display)
        finally:
            x11.XCloseDisplay(display)
        _pump(0.3)

        assert tab.selected_paths == frozenset(expected)
    finally:
        _close(window)


def test_ctrl_a_in_the_filter_still_selects_its_text(
    gtk_display, pointer, tmp_path: Path
) -> None:
    """The listing must not take Ctrl+A from a text field.

    The shortcut controller is local to the editor stack, so with the focus in
    the filter entry Ctrl+A never reaches the listing: the entry selects its
    own text (design/spec/05-interactions.md §12, «Выделение»).
    """
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        expected = {
            _title(tmp_path, name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
        }
        assert _pump_until(lambda: _ready(window, expected))
        tab = window._active_tab
        assert not tab.selected_paths

        entry = window._filter_bar.entry
        entry.set_text("alpha")
        entry.grab_focus()
        _pump(0.2)
        # Gtk.Entry selects its text when it gains focus; drop that selection
        # so only Ctrl+A can put it back.
        entry.select_region(0, 0)
        focus = window.get_focus()
        assert focus is not None
        assert focus.is_ancestor(entry), "the filter entry does not own the focus"

        x11, xtst, display = _x11_keys()
        try:
            control = x11.XKeysymToKeycode(display, x11.XStringToKeysym(b"Control_L"))
            xtst.XTestFakeKeyEvent(display, control, True, 0)
            _fake_key(x11, xtst, display, "a")
            xtst.XTestFakeKeyEvent(display, control, False, 0)
            x11.XFlush(display)
        finally:
            x11.XCloseDisplay(display)
        _pump(0.3)

        # The text field handled it: its text is selected and the listing did
        # not change.
        selected = entry.get_selection_bounds()
        assert selected == (0, len("alpha")), f"the entry selected {selected}"
        assert not tab.selected_paths
    finally:
        _close(window)
