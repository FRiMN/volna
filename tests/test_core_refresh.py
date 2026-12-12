"""Re-reads and reconciles of a loaded listing, without a scan.

``refresh_paths`` is the targeted path: an event names children, the worker
re-reads only them. ``reconcile`` is the fallback: the directory is read again
by name, unchanged entries keep their metadata and only new or changed ones are
re-read. Both return a :class:`RefreshResult` that the model applies in place.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from volna.core.entry import Entry, Kind
from volna.core.model import DirModel, ScanState
from volna.core.refresh import (
    RefreshResult,
    diff_snapshot,
    read_entry,
    reconcile,
    refresh_paths,
)
from volna.core.scanner import ScanError


def _scan(path: Path) -> DirModel:
    model = DirModel()
    model.scan(str(path))
    assert model.state is ScanState.READY
    return model


def _by_name(entries: list[Entry]) -> dict[str, Entry]:
    return {entry.name: entry for entry in entries}


def test_read_entry_matches_the_scanner(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("hello")
    (tmp_path / "sub").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "a.txt")
    (tmp_path / "broken").symlink_to(tmp_path / "missing.txt")
    model = _scan(tmp_path)
    loaded = _by_name(model.all_entries())

    for name in ("a.txt", "sub", "link", "broken"):
        entry = read_entry(str(tmp_path / name))
        expected = loaded[name]
        assert entry.kind is expected.kind
        assert entry.size == expected.size
        assert entry.mtime == expected.mtime
        assert entry.mode == expected.mode


def test_refresh_paths_reports_a_deleted_child(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("x")
    model = _scan(tmp_path)
    target.unlink()

    result = refresh_paths({str(target)}, str(tmp_path), generation=model.generation)

    assert result == RefreshResult(generation=model.generation, removed=(str(target),))


def test_refresh_paths_reports_changed_metadata(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("x")
    model = _scan(tmp_path)
    target.write_text("much longer contents")
    os.utime(target, (1_800_000_000.0, 1_800_000_000.0))

    result = refresh_paths({str(target)}, str(tmp_path), generation=model.generation)

    assert [entry.path for entry in result.updated] == [str(target)]
    assert result.updated[0].size == len("much longer contents")
    assert result.updated[0].mtime == pytest.approx(1_800_000_000.0)


def test_refresh_paths_keeps_an_entry_whose_stat_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("x")
    model = _scan(tmp_path)
    real_lstat = os.lstat

    def failing(path: object, *args: object, **kwargs: object) -> os.stat_result:
        if os.fspath(path) == str(target):  # type: ignore[arg-type]
            raise PermissionError(errno.EACCES, "denied")
        return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("volna.core.refresh.os.lstat", failing)

    result = refresh_paths({str(target)}, str(tmp_path), generation=model.generation)

    assert result.updated == ()
    assert result.removed == ()


def test_refresh_paths_ignores_a_path_outside_the_directory(tmp_path: Path) -> None:
    result = refresh_paths({"/etc/passwd"}, str(tmp_path), generation=1)

    assert result.updated == ()
    assert result.removed == ()


def test_diff_snapshot_reports_removed_and_changed_entries() -> None:
    old = (
        Entry("a", "/d/a", Kind.FILE, size=1, mtime=1.0),
        Entry("b", "/d/b", Kind.FILE, size=2, mtime=2.0),
    )
    new = (
        Entry("b", "/d/b", Kind.FILE, size=3, mtime=2.0),
        Entry("c", "/d/c", Kind.FILE),
    )

    result = diff_snapshot(old, new, generation=7)

    assert result.removed == ("/d/a",)
    assert [entry.path for entry in result.updated] == ["/d/b", "/d/c"]


def test_diff_snapshot_omits_an_unchanged_entry() -> None:
    old = (Entry("a", "/d/a", Kind.FILE, size=1, mtime=1.0),)
    new = (Entry("a", "/d/a", Kind.FILE, size=1, mtime=1.0),)

    assert diff_snapshot(old, new, generation=1) == RefreshResult(generation=1)


def test_reconcile_reuses_metadata_and_reports_new_and_removed(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "b.txt").write_text("b")
    model = _scan(tmp_path)
    old = tuple(model.all_entries())
    (tmp_path / "c.txt").write_text("c")
    (tmp_path / "b.txt").unlink()

    result = reconcile(str(tmp_path), old, generation=model.generation)

    assert result.removed == (str(tmp_path / "b.txt"),)
    assert [entry.name for entry in result.updated] == ["c.txt"]


def test_reconcile_with_stat_all_updates_changed_metadata(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("a")
    model = _scan(tmp_path)
    old = tuple(model.all_entries())
    target.write_text("a much longer file")

    result = reconcile(str(tmp_path), old, generation=model.generation, stat_all=True)

    assert [entry.path for entry in result.updated] == [str(target)]
    assert result.updated[0].size == len("a much longer file")


def test_reconcile_of_a_missing_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(ScanError):
        reconcile(str(tmp_path / "missing"), (), generation=1)
