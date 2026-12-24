"""Directory sizes stay off the main loop on a listing with many folders.

Slow-marked: create many folders, load the listing and measure the largest gap
of a 5 ms ticker while sizes arrive. Run it explicitly:

    uv run pytest tests/test_folder_size_perf.py -m slow -s
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import pytest

pytest.importorskip("gi")

from gi.repository import GLib  # noqa: E402

from volna.core import ScanState  # noqa: E402
from volna.display import Grouping, SortKey, ViewMode, ViewSettings  # noqa: E402

FOLDERS = 200
FILES_PER_FOLDER = 50
PAUSE_BUDGET = 250.0  # ms, same budget as the live-refresh slow test


def _pump(seconds: float = 0.02) -> None:
    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.002)


def _pump_until(condition: Callable[[], bool], timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        _pump(0.02)

    return False


def _sizes(tab: object) -> dict[str, str]:
    store = tab._active_view.store
    sizes: dict[str, str] = {}
    for index in range(store.get_n_items()):
        item = store.get_item(index)
        path = getattr(item, "path", None)
        if path is not None:
            sizes[path] = item.size_text
    return sizes


@pytest.mark.slow
def test_many_folder_sizes_do_not_stall_the_main_loop(
    gtk_display, tmp_path: Path
) -> None:
    from volna.tab import DirectoryTab

    for folder in range(FOLDERS):
        directory = tmp_path / f"dir{folder:03d}"
        directory.mkdir()
        for number in range(FILES_PER_FOLDER):
            (directory / f"f{number:03d}.txt").write_text("x")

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
        assert _pump_until(lambda: tab.model.state is ScanState.READY, timeout=60.0)
        assert _pump_until(lambda: len(_sizes(tab)) == FOLDERS, timeout=30.0)

        ticks: list[float] = []

        def tick() -> bool:
            ticks.append(time.monotonic())
            return True

        source = GLib.timeout_add(5, tick)
        started = time.monotonic()
        first: float | None = None
        while time.monotonic() - started < 15.0:
            _pump(0.02)
            values = _sizes(tab)
            pending = [text for text in values.values() if text == "—"]
            if first is None and len(pending) < FOLDERS:
                first = (time.monotonic() - started) * 1000
            if not pending:
                break

        elapsed = (time.monotonic() - started) * 1000
        GLib.source_remove(source)
        gaps = [
            (right - left) * 1000 for left, right in zip(ticks, ticks[1:], strict=False)
        ]
        pause = max(gaps, default=0.0)
        print(
            f"\n{FOLDERS} folder sizes ({FILES_PER_FOLDER} files each): "
            f"first useful {first or 0:.0f} ms, all {elapsed:.0f} ms, "
            f"worst main-loop gap {pause:.0f} ms"
        )

        sizes = _sizes(tab)
        assert all(text != "—" for text in sizes.values()), "not all sizes arrived"
        assert any(text == "50 Б" for text in sizes.values())
        assert first is not None and first < 1000.0
        assert elapsed < 5000.0
        assert pause < PAUSE_BUDGET, f"the main loop stalled for {pause:.0f} ms"
    finally:
        tab.close()
