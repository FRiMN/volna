"""Live refresh on a large listing: the main loop must not stall.

A refresh of one entry in a 50k directory must patch the model and repaint in
tens of milliseconds. The test is slow-marked: it creates the fixture, loads
the listing and measures the worst gap of a 5 ms ticker while the patch is
applied. Run it explicitly:

    uv run pytest tests/test_live_refresh_perf.py -m slow -s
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
from volna.watching import WatchBatch  # noqa: E402

COUNT = 50_000
PAUSE_BUDGET = 250.0  # ms; the design target is 100 ms, this catches a full rebuild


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


class _FakeWatcher:
    def __init__(self, on_batch: Callable[[WatchBatch], None]) -> None:
        self._on_batch = on_batch

    def emit(self, path: str) -> None:
        self._on_batch(WatchBatch(paths=frozenset({path})))

    def cancel(self) -> None:
        pass


def _tab(path: Path):
    from volna.tab import DirectoryTab

    watchers: list[_FakeWatcher] = []

    def factory(_path: Path, _trash_uri: str, on_batch) -> _FakeWatcher:
        watcher = _FakeWatcher(on_batch)
        watchers.append(watcher)
        return watcher

    settings = ViewSettings(
        view_mode=ViewMode.DETAILS,
        grouping=Grouping.NONE,
        sort_key=SortKey.NAME,
        reverse=False,
        show_thumbnails=False,
    )
    tab = DirectoryTab(
        path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=settings,
        watcher_factory=factory,
    )
    return tab, watchers


@pytest.mark.slow
def test_one_refresh_on_50k_does_not_stall_the_main_loop(
    gtk_display, tmp_path: Path
) -> None:
    for index in range(COUNT):
        (tmp_path / f"f{index:06d}.txt").write_text("x")

    tab, watchers = _tab(tmp_path)
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: tab.model.state is ScanState.READY, timeout=60.0)
        view = tab._active_view
        assert _pump_until(lambda: view.store.get_n_items() == COUNT, timeout=30.0)

        created = tmp_path / "000000-new.txt"
        created.write_text("x")
        ticks: list[float] = []

        def tick() -> bool:
            ticks.append(time.monotonic())
            return True

        source = GLib.timeout_add(5, tick)
        started = time.monotonic()
        watchers[-1].emit(str(created))
        visible = _pump_until(
            lambda: (
                view.store.get_n_items() == COUNT + 1
                and any(
                    getattr(view.store.get_item(index), "path", None) == str(created)
                    for index in range(view.store.get_n_items())
                )
            ),
        )
        elapsed = (time.monotonic() - started) * 1000
        GLib.source_remove(source)

        assert visible, "the created file never reached the view"
        assert getattr(view.store.get_item(0), "path", None) == str(created)
        gaps = [
            (right - left) * 1000 for left, right in zip(ticks, ticks[1:], strict=False)
        ]
        pause = max(gaps, default=0.0)
        print(
            f"\nlive refresh on {COUNT}: event-to-visible {elapsed:.0f} ms, "
            f"worst main-loop gap {pause:.0f} ms"
        )
        assert tab.model.state is ScanState.READY
        assert elapsed < 1000.0, f"event-to-visible was {elapsed:.0f} ms"
        assert pause < PAUSE_BUDGET, f"the main loop stalled for {pause:.0f} ms"
    finally:
        tab.close()
