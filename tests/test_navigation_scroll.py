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


@pytest.mark.parametrize("mode", [ViewMode.DETAILS, ViewMode.ICONS, ViewMode.COLUMNS])
def test_returning_to_a_directory_restores_its_reading_position(
    gtk_display, tmp_path: Path, mode: ViewMode
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "sub").mkdir()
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
    finally:
        _close(window)
