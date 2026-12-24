"""Measuring a directory's size: depth limit, safety and approximation.

These are pure filesystem tests: no display and no GTK. The background
scheduler is covered in ``test_folder_size_service.py``; how the result reaches
a listing row is an acceptance test in ``test_folder_size_ui.py``.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from volna import folder_size
from volna.folder_size import DEFAULT_DEPTH, FolderSize, measure_folder


def _write(path: Path, size: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def test_default_depth_is_a_small_bounded_walk() -> None:
    assert DEFAULT_DEPTH == 3


def test_measures_files_up_to_the_configured_depth(tmp_path: Path) -> None:
    _write(tmp_path / "one.bin", 100)
    _write(tmp_path / "a" / "two.bin", 200)
    _write(tmp_path / "a" / "b" / "three.bin", 300)
    _write(tmp_path / "a" / "b" / "c" / "four.bin", 400)

    result = measure_folder(str(tmp_path), max_depth=3)

    assert result == FolderSize(str(tmp_path), 1000, False)


def test_a_deeper_subdirectory_is_not_entered_and_marks_the_sum(
    tmp_path: Path,
) -> None:
    _write(tmp_path / "one.bin", 100)
    _write(tmp_path / "a" / "two.bin", 200)
    _write(tmp_path / "a" / "b" / "three.bin", 300)

    result = measure_folder(str(tmp_path), max_depth=1)

    assert result == FolderSize(str(tmp_path), 300, True)


def test_hidden_files_are_part_of_the_directory(tmp_path: Path) -> None:
    _write(tmp_path / ".hidden", 32)
    _write(tmp_path / "visible", 64)

    result = measure_folder(str(tmp_path))

    assert result is not None
    assert result.size == 96


def test_symlinks_are_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _write(outside / "secret.bin", 1000)
    root = tmp_path / "root"
    _write(root / "own.bin", 10)
    os.symlink(outside, root / "link")
    os.symlink(outside / "secret.bin", root / "file-link")

    result = measure_folder(str(root))

    assert result == FolderSize(str(root), 10, False)


def test_other_filesystems_are_not_crossed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "own.bin", 10)
    _write(tmp_path / "mnt" / "elsewhere.bin", 1000)

    real_stat = os.stat
    mount = str(tmp_path / "mnt")

    def foreign_stat(path: object, *, follow_symlinks: bool = True) -> os.stat_result:
        value = real_stat(path, follow_symlinks=follow_symlinks)
        if os.fspath(path) == mount:
            fields = list(value)
            fields[2] += 1  # st_dev
            return os.stat_result(fields)
        return value

    monkeypatch.setattr(folder_size.os, "stat", foreign_stat)

    result = measure_folder(str(tmp_path))

    assert result == FolderSize(str(tmp_path), 10, True)


def test_a_fifo_is_ignored_without_opening_it(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "pipe.png")
    _write(tmp_path / "real.bin", 7)

    result = measure_folder(str(tmp_path))

    assert result == FolderSize(str(tmp_path), 7, False)


def test_an_unreadable_nested_directory_makes_the_sum_approximate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "ok.bin", 10)
    denied = tmp_path / "denied"
    _write(denied / "hidden.bin", 1000)

    real_scandir = os.scandir

    def guarded_scandir(path: object) -> object:
        if os.fspath(path) == str(denied):
            raise PermissionError("denied")
        return real_scandir(path)

    monkeypatch.setattr(folder_size.os, "scandir", guarded_scandir)

    result = measure_folder(str(tmp_path))

    assert result == FolderSize(str(tmp_path), 10, True)


def test_an_unreadable_root_has_no_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "root"
    root.mkdir()

    def denied_scandir(path: object) -> object:
        if os.fspath(path) == str(root):
            raise PermissionError("denied")
        return os.scandir(path)

    monkeypatch.setattr(folder_size.os, "scandir", denied_scandir)

    assert measure_folder(str(root)) is None


def test_a_missing_path_has_no_result(tmp_path: Path) -> None:
    assert measure_folder(str(tmp_path / "missing")) is None


def test_a_symlink_is_not_measured_as_a_directory(tmp_path: Path) -> None:
    target = tmp_path / "target"
    _write(target / "inside.bin", 100)
    os.symlink(target, tmp_path / "link")

    assert measure_folder(str(tmp_path / "link")) is None


def test_a_cancelled_walk_returns_no_partial_result(tmp_path: Path) -> None:
    _write(tmp_path / "a" / "inside.bin", 100)
    cancel = threading.Event()
    cancel.set()

    assert measure_folder(str(tmp_path), cancel=cancel) is None
