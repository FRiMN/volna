"""Acceptance: a directory row gets its approximate size without blocking.

The real tab and its real background service are driven against files created
here; the assertion is what the view's item store serves to the row factory.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

pytest.importorskip("gi")

from gi.repository import GLib  # noqa: E402


def _pump(seconds: float = 0.05) -> None:
    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def _pump_until(condition, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        _pump(0.02)

    return False


def _write(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def _item(tab: object, name: str):
    from volna.display import ViewMode

    view = tab._views[ViewMode.DETAILS]
    for position in range(view.store.get_n_items()):
        item = view.store.get_item(position)
        if getattr(item, "name", None) == name:
            return item
    return None


def _item_menu_button(tab: object, label: str):
    from gi.repository import Gtk

    popover = tab._context_popover
    assert popover is not None
    assert _pump_until(lambda: popover.get_visible())
    stack = [popover]
    while stack:
        widget = stack.pop()
        child = widget.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
        if not isinstance(widget, Gtk.Button):
            continue
        text = widget.get_child()
        if isinstance(text, Gtk.Label) and text.get_text() == label:
            return widget
    raise AssertionError(f"no context-menu item {label!r}")


def test_listing_shows_exact_and_depth_limited_directory_sizes(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.display import (
        Grouping,
        SortKey,
        ViewMode,
        ViewSettings,
    )
    from volna.tab import DirectoryTab

    _write(tmp_path / "docs" / "manual.bin", 2048)
    _write(tmp_path / "deep" / "keep.bin", 1024)
    _write(tmp_path / "deep" / "a" / "b" / "c" / "d" / "ignored.bin", 4096)

    tab = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=ViewSettings(
            view_mode=ViewMode.DETAILS,
            grouping=Grouping.NONE,
            sort_key=SortKey.NAME,
            reverse=False,
            show_thumbnails=False,
        ),
        folder_size_enabled=True,
    )
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: tab.model.state is ScanState.READY)

        assert _pump_until(
            lambda: (
                (item := _item(tab, "docs")) is not None and item.size_text == "2,0 КиБ"
            )
        )
        assert _pump_until(
            lambda: (
                (item := _item(tab, "deep")) is not None
                and item.size_text == "~1,0 КиБ"
            )
        )

        deep = _item(tab, "deep")
        assert deep is not None
        assert "3" in (deep.size_tooltip or "")
        assert _item(tab, "docs").size_tooltip is None
    finally:
        tab.close()


def test_manual_refresh_remeasures_a_changed_folder(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.display import Grouping, SortKey, ViewMode, ViewSettings
    from volna.tab import DirectoryTab

    _write(tmp_path / "dir" / "one.bin", 10)
    tab = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=ViewSettings(
            view_mode=ViewMode.DETAILS,
            grouping=Grouping.NONE,
            sort_key=SortKey.NAME,
            reverse=False,
            show_thumbnails=False,
        ),
        folder_size_enabled=True,
    )
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        assert _pump_until(
            lambda: (item := _item(tab, "dir")) is not None and item.size_text == "10 Б"
        )

        # The parent's monitor does not see changes inside the child folder.
        _write(tmp_path / "dir" / "two.bin", 20)
        tab.refresh_now()

        assert _pump_until(
            lambda: (item := _item(tab, "dir")) is not None and item.size_text == "30 Б"
        )
    finally:
        tab.close()


def test_a_size_tooltip_is_answered_only_on_query(gtk_display) -> None:
    from gi.repository import Gtk

    from volna.views.tooltip import install_tooltip, set_tooltip

    label = Gtk.Label(label="~1,0 ГиБ")
    install_tooltip(label)
    set_tooltip(label, "Примерно: ограничение глубины")

    assert label.get_tooltip_text() is None, "a tooltip object was built for every row"
    assert label.emit("query-tooltip", 0, 0, False, Gtk.Tooltip())

    set_tooltip(label, None)
    assert not label.emit("query-tooltip", 0, 0, False, Gtk.Tooltip())


def test_a_second_tab_reuses_the_session_cache(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    from volna import folder_size_service
    from volna.core import ScanState
    from volna.display import Grouping, SortKey, ViewMode, ViewSettings
    from volna.folder_size_cache import FolderSizeCache
    from volna.tab import DirectoryTab

    _write(tmp_path / "dir" / "one.bin", 10)
    settings = ViewSettings(
        view_mode=ViewMode.DETAILS,
        grouping=Grouping.NONE,
        sort_key=SortKey.NAME,
        reverse=False,
        show_thumbnails=False,
    )
    cache = FolderSizeCache()
    first = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=settings,
        folder_size_cache=cache,
        folder_size_enabled=True,
    )
    try:
        first.ensure_loaded()
        assert _pump_until(lambda: first.model.state is ScanState.READY)
        assert _pump_until(
            lambda: (
                (item := _item(first, "dir")) is not None and item.size_text == "10 Б"
            )
        )
    finally:
        first.close()

    def must_not_measure(*_args, **_kwargs):
        raise AssertionError("a cached size was measured again")

    monkeypatch.setattr(folder_size_service, "measure_folder", must_not_measure)
    second = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=settings,
        folder_size_cache=cache,
        folder_size_enabled=True,
    )
    try:
        second.ensure_loaded()
        assert _pump_until(lambda: second.model.state is ScanState.READY)
        assert _pump_until(
            lambda: (
                (item := _item(second, "dir")) is not None and item.size_text == "10 Б"
            )
        )
    finally:
        second.close()


def test_the_row_menu_recalculates_a_directory_size(
    gtk_display, tmp_path: Path
) -> None:
    from gi.repository import Gtk

    from volna.core import ScanState
    from volna.display import Grouping, SortKey, ViewMode, ViewSettings
    from volna.tab import DirectoryTab
    from volna.views.base import ItemPress

    _write(tmp_path / "dir" / "one.bin", 10)
    tab = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=ViewSettings(
            view_mode=ViewMode.DETAILS,
            grouping=Grouping.NONE,
            sort_key=SortKey.NAME,
            reverse=False,
            show_thumbnails=False,
        ),
        folder_size_enabled=True,
    )
    window = Gtk.Window()
    window.set_default_size(800, 600)
    window.set_child(tab.widget)
    window.present()
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        assert _pump_until(
            lambda: (item := _item(tab, "dir")) is not None and item.size_text == "10 Б"
        )

        # A write to an existing file does not change the directory mtime.
        _write(tmp_path / "dir" / "one.bin", 20)
        item = _item(tab, "dir")
        assert item is not None
        tab._on_item_pressed(ItemPress(item))
        assert tab._on_item_context(item, 10.0, 10.0)
        _item_menu_button(tab, "Пересчитать размер").emit("clicked")

        assert _pump_until(
            lambda: (item := _item(tab, "dir")) is not None and item.size_text == "20 Б"
        )
    finally:
        window.destroy()
        tab.close()


def test_a_changed_directory_mtime_invalidates_the_session_cache(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.display import Grouping, SortKey, ViewMode, ViewSettings
    from volna.folder_size_cache import FolderSizeCache
    from volna.tab import DirectoryTab

    _write(tmp_path / "dir" / "one.bin", 10)
    settings = ViewSettings(
        view_mode=ViewMode.DETAILS,
        grouping=Grouping.NONE,
        sort_key=SortKey.NAME,
        reverse=False,
        show_thumbnails=False,
    )
    cache = FolderSizeCache()
    first = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=settings,
        folder_size_cache=cache,
        folder_size_enabled=True,
    )
    try:
        first.ensure_loaded()
        assert _pump_until(lambda: first.model.state is ScanState.READY)
        assert _pump_until(
            lambda: (
                (item := _item(first, "dir")) is not None and item.size_text == "10 Б"
            )
        )
    finally:
        first.close()

    # A new child changes the directory's mtime, so the cached value is stale.
    _write(tmp_path / "dir" / "two.bin", 20)
    second = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=settings,
        folder_size_cache=cache,
        folder_size_enabled=True,
    )
    try:
        second.ensure_loaded()
        assert _pump_until(lambda: second.model.state is ScanState.READY)
        assert _pump_until(
            lambda: (
                (item := _item(second, "dir")) is not None and item.size_text == "30 Б"
            )
        )
    finally:
        second.close()


def _names(tab: object) -> list[str]:
    from volna.display import ViewMode

    view = tab._views[ViewMode.DETAILS]
    names: list[str] = []
    for position in range(view.store.get_n_items()):
        name = getattr(view.store.get_item(position), "name", None)
        if name is not None:
            names.append(name)
    return names


def test_folder_sizes_are_off_by_default(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState
    from volna.display import Grouping, SortKey, ViewMode, ViewSettings
    from volna.tab import DirectoryTab

    _write(tmp_path / "dir" / "one.bin", 10)
    _write(tmp_path / "dir" / "two.bin", 20)
    tab = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=ViewSettings(
            view_mode=ViewMode.DETAILS,
            grouping=Grouping.NONE,
            sort_key=SortKey.NAME,
            reverse=False,
            show_thumbnails=False,
        ),
    )
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        _pump(0.2)

        item = _item(tab, "dir")
        assert item is not None
        assert item.size_text == "—"
    finally:
        tab.close()


def test_size_sort_uses_calculated_folder_sizes(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState
    from volna.display import Grouping, SortKey, ViewMode, ViewSettings
    from volna.tab import DirectoryTab

    _write(tmp_path / "small" / "inside.bin", 100)
    _write(tmp_path / "big" / "inside.bin", 500)
    _write(tmp_path / "file.bin", 300)
    tab = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=ViewSettings(
            view_mode=ViewMode.DETAILS,
            grouping=Grouping.NONE,
            sort_key=SortKey.SIZE,
            reverse=False,
            folders_first=False,
            show_thumbnails=False,
        ),
        folder_size_enabled=True,
    )
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        assert _pump_until(lambda: _names(tab) == ["small", "file.bin", "big"])
    finally:
        tab.close()


def test_tab_applies_enabled_depth_and_off_at_runtime(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.display import Grouping, SortKey, ViewMode, ViewSettings
    from volna.tab import DirectoryTab

    _write(tmp_path / "deep" / "keep.bin", 10)
    _write(tmp_path / "deep" / "sub" / "deeper" / "lost.bin", 100)
    tab = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=ViewSettings(
            view_mode=ViewMode.DETAILS,
            grouping=Grouping.NONE,
            sort_key=SortKey.NAME,
            reverse=False,
            show_thumbnails=False,
        ),
    )
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        _pump(0.2)
        assert _item(tab, "deep").size_text == "—"

        tab.apply_folder_size_settings(enabled=True, depth=1)
        assert _pump_until(
            lambda: (
                (item := _item(tab, "deep")) is not None and item.size_text == "~10 Б"
            )
        )
        assert _item(tab, "deep").size_tooltip is not None
        assert "1" in (_item(tab, "deep").size_tooltip or "")

        tab.apply_folder_size_settings(enabled=True, depth=3)
        assert _pump_until(
            lambda: (
                (item := _item(tab, "deep")) is not None and item.size_text == "110 Б"
            )
        )

        tab.apply_folder_size_settings(enabled=False, depth=3)
        assert _pump_until(
            lambda: (item := _item(tab, "deep")) is not None and item.size_text == "—"
        )
    finally:
        tab.close()


def test_enabling_sizes_reorders_a_size_sorted_listing(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.display import Grouping, SortKey, ViewMode, ViewSettings
    from volna.tab import DirectoryTab

    _write(tmp_path / "small" / "inside.bin", 100)
    _write(tmp_path / "big" / "inside.bin", 500)
    _write(tmp_path / "file.bin", 300)
    tab = DirectoryTab(
        tmp_path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=ViewSettings(
            view_mode=ViewMode.DETAILS,
            grouping=Grouping.NONE,
            sort_key=SortKey.SIZE,
            reverse=False,
            folders_first=False,
            show_thumbnails=False,
        ),
    )
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        _pump(0.2)

        tab.apply_folder_size_settings(enabled=True, depth=3)

        assert _pump_until(lambda: _names(tab) == ["small", "file.bin", "big"])
    finally:
        tab.close()
