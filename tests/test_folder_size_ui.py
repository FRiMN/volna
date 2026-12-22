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
