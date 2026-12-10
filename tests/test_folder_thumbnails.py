"""Folder scanning: which children a folder face may show — no window needed.

The scanner is pure filesystem policy, tested away from the views so the rules
that decide what a folder preview shows can be read and changed on their own.
"""

from __future__ import annotations

import contextlib
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("gi")

from volna.thumbnails.folders import scan_folder  # noqa: E402


class _Entry:
    """A ``DirEntry`` stand-in for the bounded-scan tests."""

    def __init__(
        self,
        name: str,
        path: str,
        *,
        mtime: float | None = 1.0,
        regular: bool = True,
    ) -> None:
        self.name = name
        self.path = path
        self._mtime = mtime
        self._regular = regular

    def is_file(self, *, follow_symlinks: bool = True) -> bool:
        del follow_symlinks
        return self._regular

    def stat(self, *, follow_symlinks: bool = True) -> SimpleNamespace:
        del follow_symlinks
        if self._mtime is None:
            raise OSError("gone")
        return SimpleNamespace(st_mtime=self._mtime, st_mode=stat.S_IFREG | 0o644)


class _Scandir:
    def __init__(self, entries: list[_Entry]) -> None:
        self._entries = entries

    def __enter__(self) -> list[_Entry]:
        return self._entries

    def __exit__(self, *_args: object) -> bool:
        return False


def _fake_scandir(monkeypatch: pytest.MonkeyPatch, entries: list[_Entry]) -> None:
    monkeypatch.setattr(
        "volna.thumbnails.folders.os.scandir",
        lambda _path: _Scandir(entries),
    )


# -- the scanner -------------------------------------------------------------


def test_the_newest_media_children_win(tmp_path: Path) -> None:
    names = ["old.png", "newest.png", "middle.jpg", "newer.mp4", "notes.txt"]
    for index, name in enumerate(names):
        path = tmp_path / name
        path.write_bytes(b"")
        os.utime(path, (1_700_000_000 + index, 1_700_000_000 + index))

    scan = scan_folder(str(tmp_path), max_tiles=3)

    assert [Path(child.path).name for child in scan.children] == [
        "newer.mp4",
        "middle.jpg",
        "newest.png",
    ]
    assert scan.total_media == 4
    assert scan.complete is True


def test_equal_mtimes_tie_break_by_name(tmp_path: Path) -> None:
    for name in ("b.png", "a.png", "c.png"):
        path = tmp_path / name
        path.write_bytes(b"")
        os.utime(path, (1_700_000_000, 1_700_000_000))

    scan = scan_folder(str(tmp_path), max_tiles=2)

    assert [Path(child.path).name for child in scan.children] == ["a.png", "b.png"]


def test_the_scan_stops_at_the_dirent_limit(monkeypatch) -> None:
    entries = [_Entry(f"{index}.png", f"/tmp/{index}.png") for index in range(10)]
    _fake_scandir(monkeypatch, entries)

    scan = scan_folder("/tmp", limit=3, max_tiles=4)

    assert len(scan.children) == 3
    assert scan.total_media == 3
    assert scan.complete is False


def test_a_directory_of_exactly_the_limit_is_complete(monkeypatch) -> None:
    entries = [_Entry(f"{index}.png", f"/tmp/{index}.png") for index in range(3)]
    _fake_scandir(monkeypatch, entries)

    scan = scan_folder("/tmp", limit=3)

    assert scan.complete is True
    assert scan.total_media == 3


def test_the_scan_respects_its_time_budget(monkeypatch) -> None:
    _fake_scandir(monkeypatch, [_Entry("a.png", "/tmp/a.png")])

    scan = scan_folder("/tmp", budget=0.0)

    assert scan.children == ()
    assert scan.complete is False


def test_hidden_directories_symlinks_and_devices_are_not_children(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real.png"
    real.write_bytes(b"")
    (tmp_path / ".hidden.png").write_bytes(b"")
    (tmp_path / "subdir").mkdir()
    (tmp_path / "subdir" / "inside.png").write_bytes(b"")
    (tmp_path / "subdir" / "inside.jpg").write_bytes(b"")
    with contextlib.suppress(OSError):
        (tmp_path / "link.png").symlink_to(real)
    with contextlib.suppress(OSError):
        os.mkfifo(tmp_path / "pipe.png")

    scan = scan_folder(str(tmp_path))

    assert [Path(child.path).name for child in scan.children] == ["real.png"]
    assert scan.total_media == 1


def test_a_child_whose_stat_fails_is_skipped(monkeypatch) -> None:
    entries = [
        _Entry("gone.png", "/tmp/gone.png", mtime=None),
        _Entry("here.png", "/tmp/here.png", mtime=5.0),
    ]
    _fake_scandir(monkeypatch, entries)

    scan = scan_folder("/tmp")

    assert [Path(child.path).name for child in scan.children] == ["here.png"]
    assert scan.total_media == 1
    assert scan.complete is False


def test_an_unreadable_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        scan_folder(str(tmp_path / "missing"))
