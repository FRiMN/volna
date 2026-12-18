"""Navigation keeps the reading position, and going up reveals the folder left.

These are system tests: they drive the real window, scroll a real listing and
navigate the way the user does (a folder, «Назад»/«Вверх»), asserting on what is
on screen. The modes are parameterized because the contract lives on
``ListingView`` and each mode locates its items differently.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.display import (  # noqa: E402
    DEFAULT_CAPABILITIES,
    Grouping,
    MemoryViewSettingsStore,
    SortKey,
    ViewMode,
    ViewSettings,
)


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _pump(seconds: float = 0.2) -> None:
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


def _settings(mode: ViewMode) -> ViewSettings:
    return ViewSettings(
        view_mode=mode,
        grouping=Grouping.NONE,
        sort_key=SortKey.NAME,
        reverse=False,
        show_thumbnails=False,
    )


def _window(path: Path, mode: ViewMode):
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    return MainWindow(
        snapshot=WindowSnapshot(
            start_path=path,
            view=_settings(mode),
            capabilities=DEFAULT_CAPABILITIES,
        ),
        services=WindowServices(settings_store=MemoryViewSettingsStore()),
    )


def _close(window: object) -> None:
    window._on_close_request()
    window.destroy()


def _ready(tab: object) -> bool:
    from volna.core import ScanState

    return tab.model.state is ScanState.READY


def _make_files(root: Path, count: int) -> None:
    for index in range(count):
        (root / f"f{index:04d}.txt").write_text("x", encoding="utf-8")


def _same_position(actual, expected) -> bool:
    if actual is None or expected is None:
        return False

    return (
        actual.path == expected.path
        and actual.offset is not None
        and expected.offset is not None
        and abs(actual.offset - expected.offset) <= 2
    )


def _visible(view: object, path: str) -> bool:
    """Whether the item at ``path`` is on screen right now."""
    from volna.views.item import ListingItem

    scroller = view._scroller
    root = scroller.get_child()
    if root is None:
        return False

    width = scroller.get_width()
    height = scroller.get_height()
    for widget in _walk(root):
        item = getattr(widget, "volna_item", None)
        if not isinstance(item, ListingItem) or item.path != path:
            continue
        if not widget.get_mapped() or widget.get_root() is None:
            continue

        found, bounds = widget.compute_bounds(scroller)
        if (
            found
            and bounds.get_x() < width
            and bounds.get_x() + bounds.get_width() > 0
            and bounds.get_y() < height
            and bounds.get_y() + bounds.get_height() > 0
        ):
            return True

    return False


def _fully_visible(view: object, path: str) -> bool:
    """Whether the item at ``path`` lies wholly inside the reading viewport.

    Stricter than ``_visible``: an item clipped by an edge is not fully on
    screen, and a reveal must not stop there (owner, 2026-12-18).
    """
    widget = view._item_widget(path)
    if widget is None:
        return False

    span = view._widget_span(widget)
    if span is None:
        return False

    start, end = span
    extent = view._viewport_extent()
    return start >= -2.0 and end <= extent + 2.0


def _clipped_at_edge(view: object, path: str) -> bool:
    """Whether the item at ``path`` is on screen but clipped by an edge."""
    widget = view._item_widget(path)
    if widget is None:
        return False

    span = view._widget_span(widget)
    if span is None:
        return False

    start, end = span
    extent = view._viewport_extent()
    return start < extent and end > 0 and not (start >= -2.0 and end <= extent + 2.0)


def _selected(view: object, path: str) -> bool:
    """Whether the item at ``path`` carries the normal selection state."""
    from volna.views.item import ListingItem

    scroller = view._scroller
    root = scroller.get_child()
    if root is None:
        return False

    for widget in _walk(root):
        item = getattr(widget, "volna_item", None)
        if not isinstance(item, ListingItem) or item.path != path:
            continue

        return widget.has_css_class("volna-selected")

    return False


def _current(view: object, path: str) -> bool:
    """Whether the item at ``path`` carries the current-object outline."""
    from volna.views.item import ListingItem

    scroller = view._scroller
    root = scroller.get_child()
    if root is None:
        return False

    for widget in _walk(root):
        item = getattr(widget, "volna_item", None)
        if not isinstance(item, ListingItem) or item.path != path:
            continue

        return widget.has_css_class("volna-current")

    return False


def _selection_of(tab: object) -> tuple[frozenset[str], str | None, str | None]:
    """The tab's selection as the issue words it: paths, anchor and current."""
    selection = tab.selection

    return selection.paths, selection.anchor, selection.current


def _paints(view: object, path: str, css_class: str) -> bool:
    """Whether any widget showing ``path`` carries ``css_class``.

    «Подробности» paint the state on every cell of the row, so one marked
    widget is not enough; the class is looked for on the widget itself and on
    its ancestors up to the view.
    """
    from volna.views.item import ListingItem

    scroller = view._scroller
    root = scroller.get_child()
    if root is None:
        return False

    for widget in _walk(root):
        item = getattr(widget, "volna_item", None)
        if not isinstance(item, ListingItem) or item.path != path:
            continue

        node: object | None = widget
        while node is not None and node is not view.widget:
            if node.has_css_class(css_class):
                return True
            node = node.get_parent()

    return False


@pytest.mark.parametrize("mode", [ViewMode.DETAILS, ViewMode.ICONS, ViewMode.COLUMNS])
def test_returning_to_a_directory_restores_its_reading_position(
    gtk_display, tmp_path: Path, mode: ViewMode
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "sub").mkdir()
    (root / "other").mkdir()
    _make_files(root, 300)

    window = _window(root, mode)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        view = tab._active_view
        assert _pump_until(lambda: _ready(tab)), "the first listing never loaded"
        assert _pump_until(lambda: view.reading_position() is not None)
        _pump(0.3)

        adjustment = view._scroll_adjustment()
        assert adjustment is not None
        assert adjustment.get_upper() > adjustment.get_page_size(), (
            "the listing must be scrollable for this test"
        )
        start = adjustment.get_value()
        last = adjustment.get_upper() - adjustment.get_page_size()
        adjustment.set_value(start + (last - start) * 0.4)
        _pump(0.3)

        anchor = view.reading_position()
        assert anchor is not None
        assert anchor.offset is not None
        assert adjustment.get_value() > 0

        assert tab.navigate(root / "sub")
        assert _pump_until(lambda: _ready(tab))
        _pump(0.2)

        assert tab.go_back()
        assert _pump_until(lambda: _ready(tab))
        assert _pump_until(lambda: _same_position(view.reading_position(), anchor)), (
            f"the position was not restored: {view.reading_position()} != {anchor}"
        )
    finally:
        _close(window)


@pytest.mark.parametrize("mode", [ViewMode.DETAILS, ViewMode.ICONS, ViewMode.COLUMNS])
def test_going_up_reveals_the_folder_just_left(
    gtk_display, tmp_path: Path, mode: ViewMode
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    for index in range(80):
        (root / f"d{index:03d}").mkdir()

    window = _window(root, mode)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        view = tab._active_view
        assert _pump_until(lambda: _ready(tab))
        assert _pump_until(lambda: view.reading_position() is not None)
        _pump(0.3)

        # The parent is left at its top, so the remembered position alone does
        # not show the folder that was entered.
        adjustment = view._scroll_adjustment()
        adjustment.set_value(0.0)
        _pump(0.2)
        top = view.reading_position()
        assert top is not None and Path(top.path).name == "d000"

        assert tab.navigate(root / "d040")
        assert _pump_until(lambda: _ready(tab))
        _pump(0.2)

        assert tab.go_up()
        assert _pump_until(lambda: _ready(tab))
        assert _pump_until(lambda: _visible(view, str(root / "d040"))), (
            "the parent listing did not reveal the folder the tab came from"
        )
        # Issue #96: the ascent also selects the folder it left, so the row is
        # a target for the menu and the operations, not just a visible one.
        assert _selection_of(tab) == (frozenset({str(root / "d040")}),) + (
            str(root / "d040"),
            str(root / "d040"),
        ), f"the folder was not selected: {_selection_of(tab)}"
        assert _pump_until(lambda: _paints(view, str(root / "d040"), "volna-selected"))
        assert _paints(view, str(root / "d040"), "volna-current")
    finally:
        _close(window)


def test_ascent_reveals_the_folder_wholly_not_half_clipped(
    gtk_display, tmp_path: Path
) -> None:
    """A reveal must show the folder whole, not clipped by an edge.

    The parent is left at a place whose remembered reading position shows the
    folder the tab enters only partially; the ascent restores that place and
    has to bring the folder fully into view, not stop at a partial overlap
    (owner, 2026-12-18, follow-up to #96).
    """
    root = tmp_path / "root"
    root.mkdir()
    for index in range(80):
        (root / f"d{index:03d}").mkdir()

    window = _window(root, ViewMode.DETAILS)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        view = tab._active_view
        assert _pump_until(lambda: _ready(tab))
        assert _pump_until(lambda: view.reading_position() is not None)
        _pump(0.3)

        target = str(root / "d040")
        adjustment = view._scroll_adjustment()
        assert adjustment is not None
        extent = view._viewport_extent()

        # Measure the row, then leave the parent at a fractional place where
        # the folder is clipped by half of itself: the remembered reading
        # position shows it only partially.
        adjustment.set_value(1300.0)
        _pump(0.3)
        widget = view._item_widget(target)
        assert widget is not None, "the folder is not realized at the probe scroll"
        span = view._widget_span(widget)
        assert span is not None
        content_offset = adjustment.get_value() + span[0]
        value = content_offset - (extent - (span[1] - span[0]) / 2)
        adjustment.set_value(value)
        _pump(0.3)
        assert _clipped_at_edge(view, target), (
            "could not place the folder clipped at the reading edge"
        )

        assert tab.navigate(root / "d040")
        assert _pump_until(lambda: _ready(tab))
        _pump(0.2)

        assert tab.go_back()
        assert _pump_until(lambda: _ready(tab))
        assert _pump_until(lambda: _fully_visible(view, target), timeout=8.0), (
            "the ascent left the folder clipped by the edge instead of fully "
            f"visible: clipped={_clipped_at_edge(view, target)}"
        )
    finally:
        _close(window)


def test_going_up_to_an_unvisited_parent_reveals_the_child(
    gtk_display, tmp_path: Path
) -> None:
    child = tmp_path / "root" / "d040"
    child.mkdir(parents=True)
    for index in range(80):
        (child.parent / f"d{index:03d}").mkdir(exist_ok=True)

    window = _window(child, ViewMode.DETAILS)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        view = tab._active_view
        assert _pump_until(lambda: _ready(tab))
        _pump(0.2)

        assert tab.go_up()
        assert _pump_until(lambda: _ready(tab))
        assert _pump_until(lambda: _visible(view, str(child))), (
            "an unvisited parent did not reveal the folder the tab came from"
        )
        assert _selection_of(tab) == (
            frozenset({str(child)}),
            str(child),
            str(child),
        ), f"the folder was not selected: {_selection_of(tab)}"
    finally:
        _close(window)


@pytest.mark.parametrize("mode", [ViewMode.DETAILS, ViewMode.ICONS, ViewMode.COLUMNS])
def test_going_back_into_an_ancestor_selects_the_folder_left(
    gtk_display, tmp_path: Path, mode: ViewMode
) -> None:
    """«Назад» in an ancestor is an ascent too: the folder it left is selected.

    The rule is the relation between the paths, not the control that caused the
    transition (issue #96), so «Назад» behaves like «Вверх» here.
    """
    root = tmp_path / "root"
    child = root / "d040"
    child.mkdir(parents=True)
    for index in range(80):
        (root / f"d{index:03d}").mkdir(exist_ok=True)

    window = _window(root, mode)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        view = tab._active_view
        assert _pump_until(lambda: _ready(tab))

        assert tab.navigate(child)
        assert _pump_until(lambda: _ready(tab))
        _pump(0.2)

        assert tab.go_back()
        assert _pump_until(lambda: _ready(tab))
        assert _selection_of(tab) == (
            frozenset({str(child)}),
            str(child),
            str(child),
        ), (
            f"«Назад» into an ancestor did not select the folder left: {_selection_of(tab)}"
        )
        assert _pump_until(lambda: _paints(view, str(child), "volna-selected"))
    finally:
        _close(window)


@pytest.mark.parametrize("mode", [ViewMode.DETAILS, ViewMode.ICONS, ViewMode.COLUMNS])
def test_going_forward_into_an_ancestor_selects_the_folder_left(
    gtk_display, tmp_path: Path, mode: ViewMode
) -> None:
    """The reproduction from issue #96: up selects, down clears, forward re-selects."""
    root = tmp_path / "root"
    child = root / "d040"
    child.mkdir(parents=True)

    window = _window(root, mode)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        assert _pump_until(lambda: _ready(tab))

        # Open the child (a descent): not an ascent, the selection stays empty.
        assert tab.navigate(child)
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset()

        # The path editor moves to the parent: an ascent, selects the child.
        assert tab.navigate(root)
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset({str(child)})

        # «Назад» returns to the child: a descent, the selection is cleared.
        assert tab.go_back()
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset(), (
            f"«Назад» into a descendant must clear the selection: {_selection_of(tab)}"
        )

        # «Вперёд» returns to the parent: an ascent, selects the child again.
        assert tab.go_forward()
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset({str(child)}), (
            "«Вперёд» into an ancestor did not select the folder left"
        )
    finally:
        _close(window)


@pytest.mark.parametrize("mode", [ViewMode.DETAILS, ViewMode.ICONS, ViewMode.COLUMNS])
def test_multi_level_ascent_selects_the_nearest_child(
    gtk_display, tmp_path: Path, mode: ViewMode
) -> None:
    """Two levels up in one step select the child of the new parent, not deeper."""
    root = tmp_path / "root"
    deep = root / "a" / "b" / "c"
    deep.mkdir(parents=True)

    window = _window(root, mode)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        assert _pump_until(lambda: _ready(tab))

        # History: /root -> /root/a -> /root/a/b/c.
        assert tab.navigate(root / "a")
        assert _pump_until(lambda: _ready(tab))
        assert tab.navigate(deep)
        assert _pump_until(lambda: _ready(tab))

        # One step of two levels: /root/a/b/c -> /root/a selects b, not c.
        assert tab.go_to_history(1)
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset({str(root / "a" / "b")}), (
            f"a two-level ascent selected the wrong folder: {_selection_of(tab)}"
        )

        # A descent back into c clears the selection, as before.
        assert tab.go_to_history(2)
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset(), (
            f"a descent must clear the selection: {_selection_of(tab)}"
        )

        # Consecutive single steps: /root/a/b/c -> /root/a/b selects c.
        assert tab.go_to_history(1)
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset({str(root / "a" / "b")})
    finally:
        _close(window)


@pytest.mark.parametrize("mode", [ViewMode.DETAILS, ViewMode.ICONS, ViewMode.COLUMNS])
def test_descent_and_unrelated_navigation_clear_the_selection(
    gtk_display, tmp_path: Path, mode: ViewMode
) -> None:
    """Only an ascent selects; a descent or a sideways jump clears as before."""
    root = tmp_path / "root"
    child = root / "sub"
    other = tmp_path / "elsewhere"
    child.mkdir(parents=True)
    other.mkdir()

    window = _window(root, mode)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        assert _pump_until(lambda: _ready(tab))

        # A descent clears the selection.
        assert tab.navigate(child)
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset()

        # An ascent selects the folder left...
        assert tab.go_up()
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset({str(child)})

        # ...and a jump to an unrelated directory clears it.
        assert tab.navigate(other)
        assert _pump_until(lambda: _ready(tab))
        assert tab.selected_paths == frozenset()
    finally:
        _close(window)


def test_ascent_to_a_missing_folder_leaves_the_selection_empty(
    gtk_display, tmp_path: Path
) -> None:
    """A folder deleted between leaving it and arriving at the parent is not chosen."""
    root = tmp_path / "root"
    child = root / "gone"
    child.mkdir(parents=True)

    window = _window(root, ViewMode.DETAILS)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        assert _pump_until(lambda: _ready(tab))

        assert tab.navigate(child)
        assert _pump_until(lambda: _ready(tab))

        # The folder is removed while the tab shows it; the parent scan then
        # loads without it, so there is nothing to select.
        child.rmdir()

        assert tab.go_up()
        assert _pump_until(lambda: _ready(tab))
        _pump(0.3)
        assert tab.selected_paths == frozenset(), (
            f"a missing folder was selected: {_selection_of(tab)}"
        )
    finally:
        _close(window)


def test_ascent_to_a_hidden_folder_leaves_the_selection_empty(
    gtk_display, tmp_path: Path
) -> None:
    """A dot-folder hidden by «Скрытые файлы» is not selected either."""
    root = tmp_path / "root"
    child = root / ".hidden-dir"
    child.mkdir(parents=True)

    window = _window(root, ViewMode.DETAILS)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        assert _pump_until(lambda: _ready(tab))

        # «Скрытые файлы» are off by default, so the child is not listed.
        assert tab.navigate(child)
        assert _pump_until(lambda: _ready(tab))

        assert tab.go_up()
        assert _pump_until(lambda: _ready(tab))
        _pump(0.3)
        assert tab.selected_paths == frozenset(), (
            f"a hidden folder was selected: {_selection_of(tab)}"
        )
    finally:
        _close(window)


def test_each_tab_keeps_its_own_selection_after_an_ascent(
    gtk_display, tmp_path: Path
) -> None:
    """Two tabs in the same directory do not share the ascent selection."""
    root = tmp_path / "root"
    child = root / "d040"
    child.mkdir(parents=True)

    window = _window(root, ViewMode.DETAILS)
    try:
        window.set_default_size(900, 600)
        window.present()
        first = window._active_tab
        assert _pump_until(lambda: _ready(first))

        second = window._open_tab(root)
        window._activate(second)
        assert _pump_until(lambda: _ready(second))

        # The ascent happens in the second tab only.
        assert second.navigate(child)
        assert _pump_until(lambda: _ready(second))
        assert second.go_up()
        assert _pump_until(lambda: _ready(second))
        assert second.selected_paths == frozenset({str(child)})

        window._activate(first)
        assert first.selected_paths == frozenset(), (
            "the other tab inherited the selection"
        )
    finally:
        _close(window)
