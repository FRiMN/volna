"""Live tab refresh: an open listing follows its directory.

These are acceptance tests. The first group drives a real ``Gio.FileMonitor``
and asserts on what the tab shows; the second uses a fake watcher where the
timing of a batch matters (hidden tabs, coalescing, cancellation).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

import pytest

pytest.importorskip("gi")

from gi.repository import GLib  # noqa: E402

from volna.core import Event, ScanState  # noqa: E402
from volna.display import Grouping, SortKey, ViewMode, ViewSettings  # noqa: E402
from volna.watching import WatchBatch, create_watcher  # noqa: E402

_SETTINGS = ViewSettings(
    view_mode=ViewMode.DETAILS,
    grouping=Grouping.NONE,
    sort_key=SortKey.NAME,
    reverse=False,
    show_thumbnails=False,
)


def _pump(seconds: float = 0.1) -> None:
    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def _pump_until(condition: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        _pump(0.02)

    return False


def _ready(tab: object) -> bool:
    return tab.model.state is ScanState.READY


def _names(tab: object) -> set[str]:
    return {entry.name for entry in tab.model.entries()}


def _entry(tab: object, name: str):
    return next(entry for entry in tab.model.entries() if entry.name == name)


class _FakeWatcher:
    """A watcher the test drives by hand; no kernel events involved."""

    def __init__(self, path: Path, on_batch: Callable[[WatchBatch], None]) -> None:
        self.path = path
        self.on_batch = on_batch
        self.cancelled = False

    def emit(self, *paths: str, reconcile: bool = False, lost: bool = False) -> None:
        self.on_batch(
            WatchBatch(
                paths=frozenset(paths),
                reconcile=reconcile,
                lost=lost,
            )
        )

    def cancel(self) -> None:
        self.cancelled = True


class _FakeFactory:
    def __init__(self) -> None:
        self.watchers: list[_FakeWatcher] = []

    def __call__(
        self,
        path: Path,
        _trash_uri: str,
        on_batch: Callable[[WatchBatch], None],
    ) -> _FakeWatcher:
        watcher = _FakeWatcher(path, on_batch)
        self.watchers.append(watcher)
        return watcher


def _tab(
    path: Path,
    *,
    factory: object = None,
    errors: list[tuple[object, str, str]] | None = None,
):
    from volna.tab import DirectoryTab

    def on_watch_error(tab: object, message: str, detail: str) -> None:
        if errors is not None:
            errors.append((tab, message, detail))

    return DirectoryTab(
        path,
        on_change=lambda _tab: None,
        on_navigate=lambda _tab: None,
        view_settings=_SETTINGS,
        watcher_factory=factory,
        on_watch_error=on_watch_error,
    )


def _live_tab(path: Path):
    """A tab with the production watcher; the caller closes it."""
    tab = _tab(path, factory=create_watcher)
    tab.ensure_loaded()
    assert _pump_until(lambda: _ready(tab)), "the first listing never loaded"
    return tab


# -- real monitor ----------------------------------------------------------


def test_external_create_appears_without_a_scan(gtk_display, tmp_path: Path) -> None:
    tab = _live_tab(tmp_path)
    try:
        states: list[ScanState] = []
        tab.model.subscribe(Event.SCAN_STATE, lambda state, _gen: states.append(state))
        (tmp_path / "new.txt").write_text("x")

        assert _pump_until(lambda: "new.txt" in _names(tab))
        assert ScanState.SCANNING not in states
        assert tab.model.state is ScanState.READY
    finally:
        tab.close()


def test_external_delete_and_rename_update_the_listing(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "gone.txt").write_text("x")
    (tmp_path / "before.txt").write_text("x")
    tab = _live_tab(tmp_path)
    try:
        (tmp_path / "gone.txt").unlink()
        (tmp_path / "before.txt").rename(tmp_path / "after.txt")

        assert _pump_until(lambda: _names(tab) == {"after.txt"})
    finally:
        tab.close()


def test_external_write_updates_the_size(gtk_display, tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("x")
    tab = _live_tab(tmp_path)
    try:
        content = "much longer contents"
        target.write_text(content)

        assert _pump_until(lambda: _entry(tab, "a.txt").size == len(content))
    finally:
        tab.close()


def test_external_chmod_updates_the_execute_mark(gtk_display, tmp_path: Path) -> None:
    target = tmp_path / "run.sh"
    target.write_text("#!/bin/sh\n")
    tab = _live_tab(tmp_path)
    try:
        assert not _entry(tab, "run.sh").is_executable
        target.chmod(0o755)

        assert _pump_until(lambda: _entry(tab, "run.sh").is_executable)
    finally:
        tab.close()


def test_a_refresh_never_blanks_the_listing(gtk_display, tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x")
    tab = _live_tab(tmp_path)
    try:
        view = tab._active_view
        renders: list[tuple[object, ...]] = []
        original = view.render

        def render(sections: object) -> None:
            renders.append(tuple(sections))  # type: ignore[arg-type]
            original(sections)  # type: ignore[arg-type]

        view.render = render  # type: ignore[method-assign]
        (tmp_path / "b.txt").write_text("x")
        assert _pump_until(lambda: "b.txt" in _names(tab))
        _pump(0.2)

        assert renders
        assert all(sections for sections in renders), "a refresh blanked the view"
    finally:
        tab.close()


# -- fake watcher ----------------------------------------------------------


def test_hidden_tab_updates_its_model_and_renders_on_activation(
    gtk_display, tmp_path: Path
) -> None:
    factory = _FakeFactory()
    tab = _tab(tmp_path, factory=factory)
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: _ready(tab))
        view = tab._active_view
        renders: list[object] = []
        original = view.render
        view.render = lambda sections: (renders.append(sections), original(sections))[1]  # type: ignore[method-assign]

        tab.set_active(False)
        target = tmp_path / "hidden.txt"
        target.write_text("x")
        factory.watchers[-1].emit(str(target))

        assert _pump_until(lambda: "hidden.txt" in _names(tab))
        assert renders == []
        assert tab._render_pending

        tab.set_active(True)
        assert _pump_until(
            lambda: any(
                getattr(item, "path", None) == str(target)
                for item in (
                    view.store.get_item(index)
                    for index in range(view.store.get_n_items())
                )
            )
        )
        assert renders
    finally:
        tab.close()


def test_manual_refresh_reads_without_a_watcher(gtk_display, tmp_path: Path) -> None:
    tab = _tab(tmp_path)
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: _ready(tab))
        (tmp_path / "manual.txt").write_text("x")
        _pump(0.2)
        assert "manual.txt" not in _names(tab)

        tab.refresh_now()

        assert _pump_until(lambda: "manual.txt" in _names(tab))
    finally:
        tab.close()


def test_close_cancels_the_watcher(gtk_display, tmp_path: Path) -> None:
    factory = _FakeFactory()
    tab = _tab(tmp_path, factory=factory)
    tab.ensure_loaded()
    assert _pump_until(lambda: _ready(tab))

    tab.close()

    assert factory.watchers
    assert factory.watchers[0].cancelled


def test_navigation_replaces_the_watcher(gtk_display, tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    factory = _FakeFactory()
    tab = _tab(tmp_path, factory=factory)
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: _ready(tab))
        assert len(factory.watchers) == 1

        assert tab.navigate(tmp_path / "sub")
        assert _pump_until(lambda: _ready(tab) and len(factory.watchers) == 2)

        assert factory.watchers[0].cancelled
        assert factory.watchers[1].path == tmp_path / "sub"
    finally:
        tab.close()


def test_a_broken_monitor_is_reported_once_and_does_not_break_the_tab(
    gtk_display, tmp_path: Path
) -> None:
    errors: list[tuple[object, str, str]] = []

    def factory(*_args: object) -> object:
        raise RuntimeError("no monitor here")

    tab = _tab(tmp_path, factory=factory, errors=errors)
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: _ready(tab))
        (tmp_path / "a.txt").write_text("x")

        assert len(errors) == 1
        assert "следить" in errors[0][1]

        tab.refresh_now()
        assert _pump_until(lambda: "a.txt" in _names(tab))
    finally:
        tab.close()


def test_a_lost_directory_keeps_the_listing_and_reports(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("x")
    factory = _FakeFactory()
    errors: list[tuple[object, str, str]] = []
    tab = _tab(tmp_path, factory=factory, errors=errors)
    try:
        tab.ensure_loaded()
        assert _pump_until(lambda: _ready(tab))
        (tmp_path / "a.txt").unlink()
        tmp_path.rmdir()

        factory.watchers[-1].emit(lost=True)

        assert _pump_until(lambda: bool(errors))
        assert _names(tab) == {"a.txt"}
        assert tab.model.state is ScanState.READY
        assert factory.watchers[-1].cancelled
    finally:
        tab.close()


def test_our_own_rename_does_not_duplicate_the_row(gtk_display, tmp_path: Path) -> None:
    """The watcher reports the rename too; the row must not appear twice.

    The tab paints the new name from the operation's own result and the
    monitor's event for the same change then finds the record already there
    (design/decisions/files/rename.md).
    """
    from volna.files.rename import RenameTarget, rename_target

    (tmp_path / "before.txt").write_text("x")
    tab = _live_tab(tmp_path)
    try:
        renders: list[tuple[object, ...]] = []
        original = tab._active_view.render

        def render(sections: object) -> None:
            renders.append(tuple(sections))  # type: ignore[arg-type]
            original(sections)  # type: ignore[arg-type]

        tab._active_view.render = render  # type: ignore[method-assign]

        result = rename_target(
            RenameTarget(tmp_path / "before.txt", "before.txt", False),
            tmp_path,
            "after.txt",
        )
        assert result.done
        assert tab.rename_entry("before.txt", "after.txt")

        _pump(0.5)
        assert _names(tab) == {"after.txt"}
        assert all(sections for sections in renders), "the listing blanked"
    finally:
        tab.close()


def test_a_renamed_tab_follows_the_directory_to_its_new_path(
    gtk_display, tmp_path: Path
) -> None:
    """A tab inside a renamed directory watches the new path, not the old one."""
    from volna.files.rename import RenameTarget, rename_target

    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "a.txt").write_text("x")
    tab = _live_tab(folder)
    try:
        result = rename_target(
            RenameTarget(folder, "folder", True), tmp_path, "renamed"
        )
        assert result.done
        assert tab.retarget(folder, tmp_path / "renamed")

        assert _pump_until(lambda: _ready(tab) and tab.path == tmp_path / "renamed")
        (tmp_path / "renamed" / "b.txt").write_text("x")

        assert _pump_until(lambda: "b.txt" in _names(tab))
        assert _names(tab) == {"a.txt", "b.txt"}
    finally:
        tab.close()
