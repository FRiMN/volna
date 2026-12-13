"""Panel sizes follow a real pointer drag on the window's dividers.

The left panel's width and the bottom panel's content height are window layout,
so the user resizes them by dragging the boundary with the mouse. The tests
drive the real X11 pointer (no handler calls) and check what the user sees: the
panel and its header change width together, the editor keeps its minimum, the
panel never collapses past a usable bound, and the chosen size survives a
collapse and a restart.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.display import (  # noqa: E402
    BOTTOM_MAX_HEIGHT,
    BOTTOM_MIN_HEIGHT,
    DEFAULT_BOTTOM_HEIGHT,
    DEFAULT_LEFT_WIDTH,
    LEFT_MAX_WIDTH,
    LEFT_MIN_WIDTH,
    PanelState,
)
from volna.size import px  # noqa: E402


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _one(root: object, name: str):
    found = _by_class(root, name)
    assert len(found) == 1, f"expected one .{name}, got {len(found)}"
    return found[0]


def _pump_seconds(seconds: float) -> None:
    import time

    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def _main_window(path: Path, *, panels: PanelState | None = None, store=None):
    from volna.display import MemoryViewSettingsStore
    from volna.launch import LaunchKind, LaunchResult
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    def opened(_path, _directory):
        return LaunchResult(LaunchKind.OPENED)

    return MainWindow(
        snapshot=WindowSnapshot(start_path=path, panels=panels or PanelState()),
        services=WindowServices(
            settings_store=store or MemoryViewSettingsStore(),
            launcher=opened,
        ),
    )


def _close(window: object) -> None:
    window._on_close_request()
    window.destroy()


def _drag(pointer: object, divider: object, dx: int, dy: int = 0) -> None:
    """Press the middle of ``divider`` and drag it by ``(dx, dy)``."""
    x, y = pointer.origin(divider)
    pointer.drag(
        x + divider.get_width() // 2,
        y + divider.get_height() // 2,
        dx,
        dy,
    )
    _pump_seconds(0.2)


def _present(window: object) -> None:
    window.present()
    _pump_seconds(0.3)


def test_the_left_panel_and_its_header_widen_together(
    gtk_display, pointer, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        _present(window)
        panel = _one(window, "volna-panel-left")
        header = _one(window, "volna-panel-header")
        editor = _one(window, "volna-editor")
        divider = _one(window, "volna-splitter-x")

        assert panel.get_width() == px(DEFAULT_LEFT_WIDTH)
        assert header.get_width() == px(DEFAULT_LEFT_WIDTH)
        editor_width = editor.get_width()

        _drag(pointer, divider, 60)

        assert panel.get_width() == pytest.approx(px(DEFAULT_LEFT_WIDTH + 60), abs=2)
        assert header.get_width() == panel.get_width()
        assert editor.get_width() == pytest.approx(editor_width - 60, abs=2)
    finally:
        _close(window)


def test_the_left_panel_keeps_a_usable_width_and_the_editor_its_minimum(
    gtk_display, pointer, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        _present(window)
        panel = _one(window, "volna-panel-left")
        editor = _one(window, "volna-editor")
        divider = _one(window, "volna-splitter-x")

        _drag(pointer, divider, 2000)
        assert panel.get_width() == px(LEFT_MAX_WIDTH)
        assert editor.get_width() >= px(200)

        _drag(pointer, divider, -2000)
        assert panel.get_width() == px(LEFT_MIN_WIDTH)
        assert editor.get_width() > px(200)
    finally:
        _close(window)


def test_the_bottom_panel_height_follows_the_pointer(
    gtk_display, pointer, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        _present(window)
        content = _one(window, "volna-bottom-content")
        divider = _one(window, "volna-splitter-y")

        assert content.get_height() == px(DEFAULT_BOTTOM_HEIGHT)

        _drag(pointer, divider, 0, -40)
        assert content.get_height() == pytest.approx(
            px(DEFAULT_BOTTOM_HEIGHT + 40), abs=2
        )

        _drag(pointer, divider, 0, 2000)
        assert content.get_height() == px(BOTTOM_MIN_HEIGHT)

        _drag(pointer, divider, 0, -2000)
        assert content.get_height() == px(BOTTOM_MAX_HEIGHT)
    finally:
        _close(window)


def test_the_left_panel_reopens_at_the_chosen_width(
    gtk_display, pointer, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        _present(window)
        panel = _one(window, "volna-panel-left")
        divider = _one(window, "volna-splitter-x")
        _drag(pointer, divider, 60)
        chosen = panel.get_width()

        window._places_rail_button.emit("clicked")
        _pump_seconds(0.3)

        # A hidden panel has no grip: a drag at the editor's edge must not
        # change the width the panel will reopen with.
        editor = _one(window, "volna-editor")
        x, y = pointer.origin(editor)
        pointer.drag(x + px(10), y + editor.get_height() // 2, 80)
        _pump_seconds(0.2)

        window._places_rail_button.emit("clicked")
        _pump_seconds(0.3)

        assert panel.get_width() == chosen
        assert _one(window, "volna-panel-header").get_width() == chosen
    finally:
        _close(window)


def test_the_bottom_panel_reopens_at_the_chosen_height(
    gtk_display, pointer, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        _present(window)
        content = _one(window, "volna-bottom-content")
        divider = _one(window, "volna-splitter-y")
        _drag(pointer, divider, 0, -40)
        chosen = content.get_height()

        window._bottom_toggle.emit("clicked")
        _pump_seconds(0.3)
        # The divider stays visible, but a collapsed panel has no height to
        # drag: reopening must not lose the chosen content height.
        _drag(pointer, divider, 0, -60)
        window._bottom_toggle.emit("clicked")
        _pump_seconds(0.3)

        assert content.get_height() == chosen
    finally:
        _close(window)


def test_the_dividers_look_draggable_and_rest_when_the_panel_is_collapsed(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        _present(window)
        left = _one(window, "volna-splitter-x")
        bottom = _one(window, "volna-splitter-y")

        assert left.get_cursor() is not None
        assert "ширин" in (left.get_tooltip_text() or "")
        assert bottom.get_cursor() is not None
        assert "высот" in (bottom.get_tooltip_text() or "")

        window._bottom_toggle.emit("clicked")
        _pump_seconds(0.3)

        assert bottom.get_cursor() is None
        assert not bottom.get_tooltip_text()
    finally:
        _close(window)


def test_the_panel_sizes_survive_a_restart(
    gtk_display, pointer, tmp_path: Path
) -> None:
    from volna.display import JsonViewSettingsStore, SettingsPaths
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )

    first = _main_window(tmp_path, store=JsonViewSettingsStore(paths))
    try:
        _present(first)
        _drag(pointer, _one(first, "volna-splitter-x"), 60)
        _drag(pointer, _one(first, "volna-splitter-y"), 0, -40)
        first._on_close_request()
    finally:
        first.destroy()

    document = JsonViewSettingsStore(paths).load()
    assert document.panels.left_width == pytest.approx(DEFAULT_LEFT_WIDTH + 60, abs=2)
    assert document.panels.bottom_height == pytest.approx(
        DEFAULT_BOTTOM_HEIGHT + 40, abs=2
    )

    # What ``main.py`` does on the next start: the stored document feeds the
    # window, which starts with the saved panel sizes.
    second = MainWindow(
        snapshot=WindowSnapshot(start_path=tmp_path, panels=document.panels),
        services=WindowServices(settings_store=JsonViewSettingsStore(paths)),
    )
    try:
        _present(second)
        assert _one(second, "volna-panel-left").get_width() == px(
            document.panels.left_width
        )
        assert _one(second, "volna-bottom-content").get_height() == px(
            document.panels.bottom_height
        )
    finally:
        _close(second)


def test_the_maximum_sizes_keep_the_window_minimum_usable(
    gtk_display, tmp_path: Path
) -> None:
    """640 + 240 still fit the 900x600 minimum: neither pane may be squeezed."""
    window = _main_window(
        tmp_path,
        panels=PanelState(left_width=LEFT_MAX_WIDTH, bottom_height=BOTTOM_MAX_HEIGHT),
    )
    try:
        window.set_default_size(px(900), px(600))
        _present(window)

        # The toolbar already needs more than 900 px, so the width floor is
        # the toolbar's, not the panels'; the height floor is still the
        # designed 600.
        assert window.get_width() >= px(900)
        assert window.get_height() == px(600)
        assert _one(window, "volna-panel-left").get_width() == px(LEFT_MAX_WIDTH)
        assert _one(window, "volna-bottom-content").get_height() == px(
            BOTTOM_MAX_HEIGHT
        )
        assert _one(window, "volna-editor").get_width() >= px(200)
        assert _one(window, "volna-editor").get_height() >= px(200)
    finally:
        _close(window)
