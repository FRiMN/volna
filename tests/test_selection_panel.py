"""The bottom panel's «Выделение» tab: selected objects, sorted, from three.

The tab is contextual: it appears in the bottom header when the active tab has
more than two selected objects, lists them (folders included) in the panel's
own order and leaves when the set shrinks or the tab changes. The order is the
panel's session state — name ascending by default, with a key menu and a
direction toggle in the header — and it does not follow the listing's sort.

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
    expected = {_title(root, name) for name in _all_names()}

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


def _sort_option(window: object, text: str):
    menu = window._selection_panel._sort_menu
    for button in _by_class(menu.get_popover(), "volna-check"):
        if button.get_label() == text:
            return button
    raise AssertionError(f"no sort option {text!r}")


def _click_tab(window: object, name: str) -> None:
    window._bottom.tab_buttons[name].emit("clicked")
    _pump()


# -- the tab's presence -------------------------------------------------------


def test_the_tab_waits_for_the_third_selected_object(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        tab = _selection_tab(window)
        assert not tab.get_visible(), "the tab is there with nothing selected"

        _select(window, "alpha.txt")
        assert not tab.get_visible()
        _select(window, "alpha.txt", "beta.txt")
        assert not tab.get_visible()

        _select(window, "alpha.txt", "beta.txt", "gamma.txt")
        assert tab.get_visible(), "three selected objects do not bring the tab in"
        assert tab.get_label() == "Выделение (3)"

        _click_tab(window, "selection")
        assert window._bottom.stack.get_visible_child_name() == "selection"

        _select(window, "alpha.txt", "beta.txt", "gamma.txt", "delta.txt")
        assert tab.get_label() == "Выделение (4)"
        assert len(_rows(window)) == 4
    finally:
        _close(window)


def test_the_tab_hides_when_the_selection_shrinks(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())
        tab = _selection_tab(window)
        assert tab.get_visible()
        _click_tab(window, "selection")

        # One object off: still a list of three.
        _press(
            window._active_tab._views[window._active_tab.view_mode],
            _title(tmp_path, "alpha.txt"),
            ctrl=True,
        )
        _pump(0.05)
        assert tab.get_visible()
        assert tab.get_label() == "Выделение (4)"

        for name in ("beta.txt", "gamma.txt", "delta.txt"):
            _press(
                window._active_tab._views[window._active_tab.view_mode],
                _title(tmp_path, name),
                ctrl=True,
            )
        _pump(0.05)
        assert not tab.get_visible(), "two selected objects still show the tab"
        assert window._bottom.stack.get_visible_child_name() == "ops"
        assert tab.get_label() == "Выделение"
    finally:
        _close(window)


def test_a_collapsed_panel_stays_collapsed_when_the_tab_hides(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())
        _click_tab(window, "selection")

        window._bottom.toggle.emit("clicked")
        _pump()
        assert not window._bottom.open

        view = window._active_tab._views[window._active_tab.view_mode]
        for name in ("alpha.txt", "beta.txt", "gamma.txt"):
            _press(view, _title(tmp_path, name), ctrl=True)
        _pump(0.05)

        assert not _selection_tab(window).get_visible()
        assert window._bottom.stack.get_visible_child_name() == "ops"
        assert not window._bottom.open, "hiding the tab opened the panel"
    finally:
        _close(window)


def test_a_copy_of_the_selection_follows_the_active_tab(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        first = window._active_tab
        _select(window, "alpha.txt", "beta.txt", "gamma.txt")
        tab = _selection_tab(window)
        assert tab.get_visible()
        assert tab.get_label() == "Выделение (3)"

        window.activate_action("win.new-tab", None)
        assert _pump_until(lambda: window._active_tab is not first)
        assert not tab.get_visible(), "the new tab inherited the other's selection"

        window._activate(first)
        _pump()
        assert tab.get_visible()
        assert _rows(window) == ["alpha.txt", "beta.txt", "gamma.txt"]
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

        rows = window._selection_panel.rows
        panel = window._selection_panel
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

        panel._direction.emit("clicked")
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


def test_a_filtered_out_object_leaves_the_list(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, *_all_names())
        assert len(_rows(window)) == 5

        # «a» matches alpha, beta, gamma and delta, but not «Папка».
        window._active_tab.set_filter(text="a")
        assert _pump_until(lambda: len(_rows(window)) == 4)
        assert _selection_tab(window).get_label() == "Выделение (4)"
        assert "Папка" not in _rows(window)

        window._active_tab.set_filter(text="")
        assert _pump_until(lambda: len(_rows(window)) == 4)
        assert "Папка" not in _rows(window), "a hidden object came back to the list"
    finally:
        _close(window)


def test_navigating_away_hides_the_tab(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _await_listing(window, tmp_path)
        _select(window, "alpha.txt", "beta.txt", "gamma.txt")
        _click_tab(window, "selection")
        assert _selection_tab(window).get_visible()

        sub = tmp_path / "sub"
        sub.mkdir()
        window._active_tab.navigate(sub)
        _pump(0.1)

        assert not _selection_tab(window).get_visible()
        assert window._bottom.stack.get_visible_child_name() == "ops"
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
        window._selection_panel._direction.emit("clicked")
        _pump()
        assert _rows(window) == ["beta.txt", "gamma.txt", "alpha.txt"]

        # Another set arrives — the chosen order still applies to it.
        _select(window, "alpha.txt", "beta.txt", "gamma.txt", "delta.txt")
        _pump()
        assert _rows(window) == ["delta.txt", "beta.txt", "gamma.txt", "alpha.txt"]
    finally:
        _close(window)
