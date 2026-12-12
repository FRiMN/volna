"""Gio.FileMonitor wrapper: batches of immediate children, no recursion.

These are system tests against a real monitor and a private temporary
directory. The debounce is shortened so the test does not wait for the
production window; the contract is the same: one batch per quiet window, paths
as the model names them, a lost root reported separately.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

pytest.importorskip("gi")

from gi.repository import Gio, GLib  # noqa: E402

from volna.watching import DirectoryWatcher, WatchBatch, create_watcher  # noqa: E402


def _pump(seconds: float = 0.1) -> None:
    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def _pump_until(condition, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        _pump(0.02)

    return False


def _watcher(path: Path, batches: list[WatchBatch]) -> DirectoryWatcher:
    return DirectoryWatcher(
        Gio.File.new_for_path(str(path)),
        on_batch=batches.append,
        debounce_ms=40,
    )


def _paths(batches: list[WatchBatch]) -> set[str]:
    return {path for batch in batches for path in batch.paths}


def test_created_child_is_reported(tmp_path: Path) -> None:
    batches: list[WatchBatch] = []
    watcher = _watcher(tmp_path, batches)
    try:
        target = tmp_path / "a.txt"
        target.write_text("x")

        assert _pump_until(lambda: str(target) in _paths(batches))
    finally:
        watcher.cancel()


def test_a_burst_is_coalesced_without_losing_paths(tmp_path: Path) -> None:
    batches: list[WatchBatch] = []
    watcher = _watcher(tmp_path, batches)
    try:
        targets = []
        for index in range(8):
            target = tmp_path / f"f{index}.txt"
            target.write_text("x")
            targets.append(str(target))

        assert _pump_until(lambda: _paths(batches) == set(targets))
        assert len(batches) < len(targets), "the burst was not coalesced"
    finally:
        watcher.cancel()


def test_a_grandchild_is_not_reported(tmp_path: Path) -> None:
    batches: list[WatchBatch] = []
    watcher = _watcher(tmp_path, batches)
    try:
        child = tmp_path / "sub"
        child.mkdir()
        assert _pump_until(lambda: str(child) in _paths(batches))
        _pump(0.15)
        seen = len(batches)

        (child / "inside.txt").write_text("x")
        _pump(0.4)

        assert len(batches) == seen
    finally:
        watcher.cancel()


def test_rename_reports_the_old_and_the_new_path(tmp_path: Path) -> None:
    batches: list[WatchBatch] = []
    watcher = _watcher(tmp_path, batches)
    try:
        before = tmp_path / "a.txt"
        after = tmp_path / "b.txt"
        before.write_text("x")
        assert _pump_until(lambda: str(before) in _paths(batches))
        _pump(0.15)

        os.rename(before, after)

        assert _pump_until(lambda: {str(before), str(after)} <= _paths(batches))
    finally:
        watcher.cancel()


def test_deleted_child_is_reported(tmp_path: Path) -> None:
    batches: list[WatchBatch] = []
    watcher = _watcher(tmp_path, batches)
    try:
        target = tmp_path / "a.txt"
        target.write_text("x")
        assert _pump_until(lambda: str(target) in _paths(batches))
        _pump(0.15)

        target.unlink()

        assert _pump_until(lambda: str(target) in _paths(batches))
    finally:
        watcher.cancel()


def test_a_renamed_root_is_reported_as_lost(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    batches: list[WatchBatch] = []
    watcher = _watcher(root, batches)
    try:
        os.rename(root, tmp_path / "moved")

        assert _pump_until(lambda: any(batch.lost for batch in batches))
    finally:
        watcher.cancel()


def test_cancel_stops_batches(tmp_path: Path) -> None:
    batches: list[WatchBatch] = []
    watcher = _watcher(tmp_path, batches)
    watcher.cancel()

    (tmp_path / "a.txt").write_text("x")
    _pump(0.3)

    assert batches == []


def test_create_watcher_monitors_a_local_path(tmp_path: Path) -> None:
    batches: list[WatchBatch] = []
    watcher = create_watcher(tmp_path, "trash:///", batches.append)
    try:
        target = tmp_path / "a.txt"
        target.write_text("x")

        assert _pump_until(lambda: str(target) in _paths(batches))
    finally:
        watcher.cancel()
