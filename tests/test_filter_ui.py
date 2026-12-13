"""The editor's filter field: live filtering, case toggle, modes and tab state.

Widget tests need the private Xvfb from ``conftest.py``; GTK modules are
imported inside the tests so GDK binds to that display, not the session's.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.filtering import MAX_NAME_LENGTH  # noqa: E402


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _pump_until(condition, timeout: float = 5.0) -> bool:
    import gi

    gi.require_version("GLib", "2.0")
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


def _window(path: Path, *, launcher=None):
    from volna.display import MemoryViewSettingsStore
    from volna.launch import LaunchKind, LaunchResult
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    def opened(_path, _directory):
        return LaunchResult(LaunchKind.OPENED)

    return MainWindow(
        snapshot=WindowSnapshot(start_path=path),
        services=WindowServices(
            settings_store=MemoryViewSettingsStore(),
            launcher=launcher or opened,
        ),
    )


def _close(window: object) -> None:
    window._on_close_request()
    window.destroy()


def _names(window: object) -> list[str]:
    from volna.display import ViewMode
    from volna.views.item import ListingItem

    view = window._active_tab._views[ViewMode.DETAILS]
    names: list[str] = []
    for index in range(view.store.get_n_items()):
        item = view.store.get_item(index)
        if isinstance(item, ListingItem):
            names.append(item.name)
    return names


def _listing_ready(window: object, expected: set[str]) -> bool:
    from volna.core import ScanState

    return (
        window._active_tab.model.state is ScanState.READY
        and set(_names(window)) == expected
    )


def _files(tmp_path: Path) -> Path:
    (tmp_path / "alpha.txt").write_text("a", encoding="utf-8")
    (tmp_path / "beta.txt").write_text("b", encoding="utf-8")
    (tmp_path / "Gamma.txt").write_text("c", encoding="utf-8")
    return tmp_path


def test_filter_narrows_the_listing_case_insensitively(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _pump_until(
            lambda: _listing_ready(window, {"alpha.txt", "beta.txt", "Gamma.txt"})
        )

        window._filter_bar.entry.set_text("ALP")

        assert _pump_until(lambda: _names(window) == ["alpha.txt"])
        assert window._active_tab.filter.active
        assert window._active_tab.filter_match_count == 1
        assert _by_class(window, "volna-filter-count")[0].get_text() == "1 из 3"
    finally:
        _close(window)


def test_case_toggle_makes_both_modes_case_sensitive(
    gtk_display, tmp_path: Path
) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _pump_until(
            lambda: _listing_ready(window, {"alpha.txt", "beta.txt", "Gamma.txt"})
        )

        window._filter_bar.entry.set_text("ALP")
        assert _pump_until(lambda: _names(window) == ["alpha.txt"])

        window._filter_bar.case_button.set_active(True)

        assert _pump_until(lambda: _names(window) == [])
        assert window._active_tab.filter.case_sensitive
        assert window._active_tab.filter_match_count == 0

        window._filter_bar.entry.set_text("alp")
        assert _pump_until(lambda: _names(window) == ["alpha.txt"])
    finally:
        _close(window)


def test_fuzzy_mode_accepts_a_gapped_subsequence(gtk_display, tmp_path: Path) -> None:
    from volna.filtering import FilterMode

    (tmp_path / "a_b_c.txt").write_text("x", encoding="utf-8")
    (tmp_path / "abc.txt").write_text("x", encoding="utf-8")
    window = _window(tmp_path)
    try:
        assert _pump_until(lambda: _listing_ready(window, {"a_b_c.txt", "abc.txt"}))

        window._filter_bar.entry.set_text("abc")
        assert _pump_until(lambda: _names(window) == ["abc.txt"])
        assert window._active_tab.filter.mode is FilterMode.LITERAL

        window._filter_bar.fuzzy_button.set_active(True)

        assert _pump_until(lambda: set(_names(window)) == {"a_b_c.txt", "abc.txt"})
        assert window._active_tab.filter.mode is FilterMode.FUZZY
        assert window._filter_bar.fuzzy_button.get_active()

        window._filter_bar.fuzzy_button.set_active(False)
        assert _pump_until(lambda: _names(window) == ["abc.txt"])
        assert window._active_tab.filter.mode is FilterMode.LITERAL
        assert not window._filter_bar.fuzzy_button.get_active()
    finally:
        _close(window)


def test_query_belongs_to_its_tab_and_clears_on_navigation(
    gtk_display, tmp_path: Path
) -> None:
    from volna.filtering import FilterMode

    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    _files(first)
    (second / "other.txt").write_text("x", encoding="utf-8")

    window = _window(first)
    try:
        assert _pump_until(
            lambda: _listing_ready(window, {"alpha.txt", "beta.txt", "Gamma.txt"})
        )

        tab = window._active_tab
        generation = tab.model.generation
        window._filter_bar.entry.set_text("alp")
        assert _pump_until(lambda: _names(window) == ["alpha.txt"])
        window._filter_bar.case_button.set_active(True)
        window._filter_bar.fuzzy_button.set_active(True)
        assert _pump_until(lambda: _names(window) == ["alpha.txt"])
        assert tab.model.generation == generation

        window._open_tab(second)
        assert _pump_until(lambda: _listing_ready(window, {"other.txt"}))
        assert window._filter_bar.entry.get_text() == ""
        assert not window._active_tab.filter.active

        window._activate(window._tabs[0])
        assert _pump_until(lambda: _names(window) == ["alpha.txt"])
        assert window._filter_bar.entry.get_text() == "alp"

        window._navigate_active_tab(second)
        assert _pump_until(lambda: _listing_ready(window, {"other.txt"}))
        assert window._filter_bar.entry.get_text() == ""
        assert not window._active_tab.filter.active
        # The query belongs to the listing; the chosen matching does not.
        assert tab.filter.mode is FilterMode.FUZZY
        assert tab.filter.case_sensitive
    finally:
        _close(window)


def test_empty_state_and_escape_clear_the_query(gtk_display, tmp_path: Path) -> None:
    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _pump_until(
            lambda: _listing_ready(window, {"alpha.txt", "beta.txt", "Gamma.txt"})
        )

        window._filter_bar.entry.set_text("zzz")
        assert _pump_until(
            lambda: window._active_tab._stack.get_visible_child_name() == "filter-empty"
        )
        assert _by_class(window, "volna-filter-count")[0].get_text() == "0 из 3"

        window._filter_bar.entry.emit("stop-search")

        assert _pump_until(
            lambda: set(_names(window)) == {"alpha.txt", "beta.txt", "Gamma.txt"}
        )
        assert window._filter_bar.entry.get_text() == ""
        assert window._active_tab._stack.get_visible_child_name() == "details"
    finally:
        _close(window)


def test_empty_filter_does_not_block_a_view_mode_switch(
    gtk_display, tmp_path: Path
) -> None:
    from volna.display import ViewMode

    _files(tmp_path)
    window = _window(tmp_path)
    try:
        assert _pump_until(
            lambda: _listing_ready(window, {"alpha.txt", "beta.txt", "Gamma.txt"})
        )
        tab = window._active_tab

        window._filter_bar.entry.set_text("zzz")
        assert _pump_until(
            lambda: tab._stack.get_visible_child_name() == "filter-empty"
        )

        tab.update_view_settings(view_mode=ViewMode.ICONS)
        assert _pump_until(
            lambda: tab._stack.get_visible_child_name() == "filter-empty"
        )

        window._filter_bar.entry.emit("stop-search")
        assert _pump_until(
            lambda: tab._stack.get_visible_child_name() == ViewMode.ICONS.value
        )
        assert not tab.filter.active
    finally:
        _close(window)


def test_bookmark_star_is_the_trailing_control(gtk_display, tmp_path: Path) -> None:
    """The filter is at the right edge; the bookmark star finishes the row."""
    window = _window(tmp_path)
    try:
        header = window._filter_bar.get_parent()
        assert header is not None
        assert header.get_last_child() is window._editor_bookmark
        assert window._editor_bookmark.get_prev_sibling() is window._filter_bar
    finally:
        _close(window)


def test_filter_entry_caps_typed_text_at_the_maximum_name_length(
    gtk_display, tmp_path: Path
) -> None:
    window = _window(tmp_path)
    try:
        entry = window._filter_bar.entry
        entry.set_text("a" * (MAX_NAME_LENGTH + 1))
        assert len(entry.get_text()) == MAX_NAME_LENGTH
        assert entry.get_delegate().get_max_length() == MAX_NAME_LENGTH
    finally:
        _close(window)
