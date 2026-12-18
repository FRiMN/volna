"""Group outline: the header button, its popover and the reveal (design/group-outline.md).

Decisions under test (owner, 2026-12-18,
design/decisions/product/group-outline.md): the outline lists the active
tab's groups from the same sections the listing renders; selecting one only
navigates — selection, sorting, mode and settings stay put; a collapsed group
stays collapsed and its row keeps a marker; without groups the trigger is
hidden; switching tabs closes the popover and the list follows the new tab.

GTK and ``volna`` modules are imported inside the tests: importing them at
module level would initialise GDK before the session Xvfb fixture sets
DISPLAY (see tests/conftest.py).
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.core import ScanState  # noqa: E402
from volna.display import (  # noqa: E402
    GroupAction,
    Grouping,
    MemoryViewSettingsStore,
    ViewMode,
    ViewSettings,
)
from volna.selection import Selection  # noqa: E402

_DAY = 86_400.0

# The date grouping's captions for the fixtures below, in listing order.
_TODAY, _YESTERDAY, _OLDER = "Сегодня", "Вчера", "Неделю назад"


# -- helpers (patterns from tests/test_group_collapse.py) -------------------


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _own_content(widget: object) -> Iterator[object]:
    """Descendants of ``widget`` that are not inside a popover popup.

    ``Gtk.MenuButton`` parents its popover as a child, so a plain subtree walk
    descends into the popup's own labels. The trigger's icon-only face is
    everything except the popup (design/group-outline.md).
    """
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    def walk(current: object) -> Iterator[object]:
        child = current.get_first_child()
        while child is not None:
            if not isinstance(child, Gtk.Popover):
                yield child
                yield from walk(child)
            child = child.get_next_sibling()

    yield from walk(widget)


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


def _make_grouped_listing(
    root: Path, *, per_day: int = 1, days: tuple[float, ...] = (0.0, 1.0, 10.0)
) -> None:
    """``per_day`` files per day offset; each offset is one date group.

    The sub-second spread keeps the files of one day apart without ever
    crossing a local midnight boundary (the offsets are minutes, not days).
    """
    now = time.time()
    for day in days:
        for index in range(per_day):
            path = root / f"day-{day:g}-{index}.txt"
            path.write_text("x", encoding="utf-8")
            stamp = now - day * _DAY - 60 - index * 0.001
            os.utime(path, (stamp, stamp))


def _sections(tab: object) -> tuple:
    return tab._sections()


def _window(path: Path, *, settings: ViewSettings | None = None):
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    return MainWindow(
        snapshot=WindowSnapshot(start_path=path, view=settings or ViewSettings()),
        services=WindowServices(settings_store=MemoryViewSettingsStore()),
    )


def _close(window: object) -> None:
    window._on_close_request()
    window.destroy()


def _tab(tmp_path: Path, *, view_mode: ViewMode = ViewMode.DETAILS):
    from volna.tab import DirectoryTab

    settings = ViewSettings(view_mode=view_mode)
    return DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=settings,
    )


def _present_loaded(window: object) -> object:
    window.present()
    tab = window._active_tab
    assert _pump_until(lambda: tab.model.state is ScanState.READY)
    _pump(0.3)
    return tab


def _trigger(window: object):
    found = _by_class(window, "volna-outline-trigger")
    assert len(found) == 1, "the outline trigger must exist exactly once"
    return found[0]


def _outline_popover(window: object):
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    found = [
        widget
        for widget in _walk(window)
        if isinstance(widget, Gtk.Popover)
        and widget.has_css_class("volna-outline-popover")
    ]
    assert len(found) == 1, "the outline popover must exist exactly once"
    return found[0]


def _open_outline(window: object) -> object:
    _trigger(window).set_active(True)
    popover = _outline_popover(window)
    assert _pump_until(lambda: popover.get_visible())
    return popover


def _outline_rows(popover: object) -> list[object]:
    return _by_class(popover, "volna-outline-row")


def _row_titles(popover: object) -> list[str]:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    return [
        widget.get_text()
        for widget in _by_class(popover, "volna-outline-title")
        if isinstance(widget, Gtk.Label)
    ]


def _row_counts(popover: object) -> list[str]:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    return [
        widget.get_text()
        for widget in _by_class(popover, "volna-outline-count")
        if isinstance(widget, Gtk.Label)
    ]


def _header_widget(view: object, key: str):
    from volna.views.group_header import GroupHeader

    for widget in _walk(view.widget):
        if isinstance(widget, GroupHeader) and widget.key == key:
            return widget

    return None


def _column_widget(view: object, key: str):
    from volna.views.column_widget import Column

    for widget in _walk(view.widget):
        group = getattr(widget, "volna_group", None)
        if isinstance(widget, Column) and group is not None and group.key == key:
            return widget

    return None


def _reading_offset(view: object, widget: object) -> float:
    """The widget's distance from the reading edge, in viewport pixels."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    found, bounds = widget.compute_bounds(view._scroller)
    assert found, "the caption must be allocated to be measured"
    if view._scroll_axis == Gtk.Orientation.HORIZONTAL:
        return bounds.get_x()

    return bounds.get_y()


# A caption aligned to the reading edge lands within a few pixels of it: the
# correction loop settles at 2 px and the measurement rounds.
_EDGE_TOLERANCE = 6.0


def _details_edge(view: object) -> float:
    # «Подробности» keeps a sticky column header: the reading edge of the
    # content sits below it, not at the top of the viewport.
    return float(view._header_height())


# -- the data source: the tab's outline (design/group-outline.md §2) --------


def test_outline_mirrors_the_listing_groups(gtk_display, tmp_path: Path) -> None:
    _make_grouped_listing(tmp_path, per_day=2)
    tab = _tab(tmp_path)
    tab.ensure_loaded()
    assert _pump_until(lambda: tab.model.state is ScanState.READY)
    _pump(0.3)

    groups = tab.outline_groups()

    assert [group.key for group in groups] == ["today", "yesterday", "older"]
    assert [group.label for group in groups] == [_TODAY, _YESTERDAY, _OLDER]
    assert [group.count for group in groups] == [2, 2, 2]
    assert all(group.stats for group in groups), "the summary rides along"
    assert not any(group.collapsed for group in groups)


def test_outline_is_empty_without_groups(gtk_display, tmp_path: Path) -> None:
    _make_grouped_listing(tmp_path)
    tab = _tab(tmp_path, view_mode=ViewMode.ICONS)
    tab.update_view_settings(grouping=Grouping.NONE)
    tab.ensure_loaded()
    assert _pump_until(lambda: tab.model.state is ScanState.READY)
    _pump(0.3)

    assert tab.outline_groups() == (), "«Без группировки» has no outline"


def test_outline_follows_filter_and_collapse_without_rescan(
    gtk_display, tmp_path: Path
) -> None:
    _make_grouped_listing(tmp_path, per_day=2)
    tab = _tab(tmp_path)
    tab.ensure_loaded()
    assert _pump_until(lambda: tab.model.state is ScanState.READY)
    _pump(0.3)

    generation = tab.model.generation

    # The outline mirrors the sections: a filter that matches only one day's
    # files drops the other groups from it the same way.
    assert tab.set_filter(text="day-0")
    _pump(0.3)
    sections = [section for section in _sections(tab) if section.header is not None]
    groups = tab.outline_groups()
    assert [group.key for group in groups] == [section.key for section in sections]
    assert [group.key for group in groups] == ["today"]
    assert [group.count for group in groups] == [
        len(section.items) for section in sections
    ]

    # Collapsing marks the group without rescanning the directory.
    tab._on_group_action("today", GroupAction.TOGGLE)
    _pump(0.3)
    collapsed = {group.key: group.collapsed for group in tab.outline_groups()}
    assert collapsed == {"today": True}
    assert tab.model.generation == generation, "the outline never rescans"


# -- the reveal: the caption meets the reading edge (§3) --------------------


def test_reveal_puts_the_details_caption_at_the_reading_edge(
    gtk_display, tmp_path: Path
) -> None:
    _make_grouped_listing(tmp_path, per_day=25)
    window = _window(tmp_path)
    try:
        tab = _present_loaded(window)
        view = tab._active_view

        assert view.reveal_group("older") is True
        _pump(0.5)

        caption = _header_widget(view, "older")
        assert caption is not None, "a collapsed-free group always keeps its caption"
        offset = _reading_offset(view, caption)
        assert abs(offset - _details_edge(view)) <= _EDGE_TOLERANCE
    finally:
        _close(window)


def test_reveal_puts_the_icons_caption_at_the_reading_edge(
    gtk_display, tmp_path: Path
) -> None:
    _make_grouped_listing(tmp_path, per_day=25)
    settings = ViewSettings(view_mode=ViewMode.ICONS)
    window = _window(tmp_path, settings=settings)
    try:
        tab = _present_loaded(window)
        view = tab._active_view

        assert view.reveal_group("older") is True
        _pump(0.5)

        caption = _header_widget(view, "older")
        assert caption is not None
        offset = _reading_offset(view, caption)
        assert abs(offset) <= _EDGE_TOLERANCE, "«Значки» read from the top edge"
    finally:
        _close(window)


def test_reveal_puts_the_columns_first_column_at_the_left_edge(
    gtk_display, tmp_path: Path
) -> None:
    _make_grouped_listing(tmp_path, per_day=25)
    settings = ViewSettings(view_mode=ViewMode.COLUMNS)
    window = _window(tmp_path, settings=settings)
    try:
        tab = _present_loaded(window)
        view = tab._active_view

        assert view.reveal_group("older") is True
        _pump(0.5)

        column = _column_widget(view, "older")
        assert column is not None, "the first column of a group carries its key"
        offset = _reading_offset(view, column)
        assert abs(offset) <= _EDGE_TOLERANCE, "«Столбцы» read from the left edge"
    finally:
        _close(window)


def test_reveal_keeps_a_collapsed_group_collapsed(gtk_display, tmp_path: Path) -> None:
    _make_grouped_listing(tmp_path, per_day=25)
    window = _window(tmp_path)
    try:
        tab = _present_loaded(window)
        view = tab._active_view

        tab._on_group_action("today", GroupAction.TOGGLE)
        _pump(0.3)

        assert view.reveal_group("today") is True
        _pump(0.5)

        caption = _header_widget(view, "today")
        assert caption is not None
        assert (
            abs(_reading_offset(view, caption) - _details_edge(view)) <= _EDGE_TOLERANCE
        )
        assert [section.collapsed for section in _sections(tab)][0] is True, (
            "the reveal navigates; it never expands the group"
        )
        assert tab.selection.paths == frozenset(), "and never selects"
    finally:
        _close(window)


def test_reveal_unknown_key_moves_nothing(gtk_display, tmp_path: Path) -> None:
    _make_grouped_listing(tmp_path, per_day=25)
    window = _window(tmp_path)
    try:
        tab = _present_loaded(window)
        view = tab._active_view
        adjustment = view._scroller.get_vadjustment()
        before = adjustment.get_value()

        assert view.reveal_group("no-such-group") is False
        _pump(0.5)

        assert adjustment.get_value() == before, "a missing key is a no-op"
    finally:
        _close(window)


def test_reveal_keeps_selection_mode_and_settings(gtk_display, tmp_path: Path) -> None:
    _make_grouped_listing(tmp_path, per_day=25)
    window = _window(tmp_path)
    try:
        tab = _present_loaded(window)
        view = tab._active_view

        selected = str(tmp_path / "day-0-0.txt")
        tab._set_selection(Selection().clicked(selected))
        _pump(0.2)
        settings_before = tab.view_settings
        mode_before = tab.view_mode

        assert view.reveal_group("older") is True
        _pump(0.5)

        assert tab.selection.paths == frozenset({selected})
        assert tab.view_mode is mode_before
        assert tab.view_settings == settings_before
    finally:
        _close(window)


def test_flat_listing_has_nothing_to_reveal(gtk_display, tmp_path: Path) -> None:
    _make_grouped_listing(tmp_path)
    settings = ViewSettings(view_mode=ViewMode.ICONS, grouping=Grouping.NONE)
    window = _window(tmp_path, settings=settings)
    try:
        tab = _present_loaded(window)

        assert tab.outline_groups() == ()
        assert tab._active_view.reveal_group("today") is False
    finally:
        _close(window)


# -- the window: trigger and popover (§4) ------------------------------------


def test_outline_trigger_is_the_leftmost_editor_control(
    gtk_display, tmp_path: Path
) -> None:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.size import px

    _make_grouped_listing(tmp_path)
    window = _window(tmp_path)
    try:
        _present_loaded(window)

        trigger = _trigger(window)
        headers = _by_class(window, "volna-editor-header")
        assert headers[0].get_first_child() is trigger, (
            "the outline is the leftmost control of the editor header"
        )
        assert isinstance(trigger, Gtk.MenuButton)
        assert trigger.get_tooltip_text() == "Оглавление групп"
        assert trigger.get_size_request() == (px(24), px(24))
        assert not any(
            isinstance(widget, Gtk.Label) for widget in _own_content(trigger)
        ), "an icon-only trigger carries no text"
    finally:
        _close(window)


def test_outline_lists_groups_in_order_with_counts(gtk_display, tmp_path: Path) -> None:
    _make_grouped_listing(tmp_path, per_day=2)
    window = _window(tmp_path)
    try:
        tab = _present_loaded(window)

        popover = _open_outline(window)

        assert _row_titles(popover) == [_TODAY, _YESTERDAY, _OLDER]
        assert _row_counts(popover) == ["2", "2", "2"]

        # The list rebuilds while it is open: collapsing marks the row.
        tab._on_group_action("yesterday", GroupAction.TOGGLE)
        _pump(0.3)
        assert _pump_until(lambda: popover.get_visible()), "the popover stays open"
        assert len(_by_class(popover, "volna-outline-collapsed")) == 1
        assert _row_titles(popover) == [_TODAY, _YESTERDAY, _OLDER]
    finally:
        _close(window)


def test_outline_select_reveals_and_closes_the_popover(
    gtk_display, tmp_path: Path
) -> None:
    _make_grouped_listing(tmp_path, per_day=25)
    window = _window(tmp_path)
    try:
        tab = _present_loaded(window)
        view = tab._active_view

        popover = _open_outline(window)
        rows = _outline_rows(popover)
        assert len(rows) == 3
        rows[1].emit("clicked")
        assert _pump_until(lambda: not popover.get_visible()), (
            "selecting a group closes the popover"
        )
        _pump(0.5)

        caption = _header_widget(view, "yesterday")
        assert caption is not None
        assert (
            abs(_reading_offset(view, caption) - _details_edge(view)) <= _EDGE_TOLERANCE
        )
        assert tab.selection.paths == frozenset(), "navigation only"
    finally:
        _close(window)


def test_outline_trigger_hides_without_groups(gtk_display, tmp_path: Path) -> None:
    _make_grouped_listing(tmp_path)
    settings = ViewSettings(grouping=Grouping.NONE)
    window = _window(tmp_path, settings=settings)
    try:
        tab = _present_loaded(window)
        trigger = _trigger(window)
        assert not trigger.get_visible(), "«Без группировки» hides the trigger"

        tab.update_view_settings(grouping=Grouping.DATE)
        assert _pump_until(lambda: trigger.get_visible()), (
            "grouping returns the trigger with its groups"
        )

        # A query that matches nothing empties the listing: the trigger goes
        # with it and comes back when the query clears.
        assert tab.set_filter(text="no-such-file-here")
        assert _pump_until(lambda: not trigger.get_visible())
        assert tab.set_filter(text="")
        assert _pump_until(lambda: trigger.get_visible())
    finally:
        _close(window)


def test_outline_follows_the_active_tab(gtk_display, tmp_path: Path) -> None:
    _make_grouped_listing(tmp_path, per_day=2)
    other = tmp_path / "sub"
    other.mkdir()
    _make_grouped_listing(other, per_day=1, days=(0.0,))
    window = _window(tmp_path)
    try:
        _present_loaded(window)
        popover = _open_outline(window)
        assert _row_titles(popover) == [_TODAY, _YESTERDAY, _OLDER]

        second = window._open_tab(other)
        window._activate(second)
        assert _pump_until(lambda: second.model.state is ScanState.READY)
        _pump(0.3)

        assert not popover.get_visible(), "a tab switch closes the popover"

        reopened = _open_outline(window)
        assert _row_titles(reopened) == [_TODAY]
        assert _row_counts(reopened) == ["1"]
    finally:
        _close(window)
