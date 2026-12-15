"""Copy and move: conflicts, symlinks, special files, FS borders, cancellation.

The engine is tested against a temporary directory. A move across file systems
is forced through the ``EXDEV`` branch of the no-replace rename, because a test
cannot rely on having two mounts.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

pytest.importorskip("gi")

from gi.repository import Gio  # noqa: E402

from volna.files import transfer as transfer_module  # noqa: E402
from volna.files.transfer import (  # noqa: E402
    TransferKind,
    TransferOutcome,
    TransferTarget,
    free_name,
    transfer_summary,
    transfer_target,
    transfer_targets,
    transfer_title,
)

COPY = TransferKind.COPY
MOVE = TransferKind.MOVE


def _target(path: Path) -> TransferTarget:
    return TransferTarget(path, path.name, path.is_dir())


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "src"
    destination = tmp_path / "dst"
    source.mkdir()
    destination.mkdir()
    return source, destination


@pytest.fixture
def cross_fs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every rename fail with EXDEV, as between two file systems."""

    def refuse(source: Path, destination: Path) -> None:
        raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))

    monkeypatch.setattr(transfer_module, "rename_noreplace", refuse)


def test_copy_file_keeps_source(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs
    (source / "a.txt").write_text("hello")

    result = transfer_target(COPY, _target(source / "a.txt"), source, destination)

    assert result.done
    assert (destination / "a.txt").read_text() == "hello"
    assert (source / "a.txt").read_text() == "hello"


def test_copy_directory_recursively(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs
    tree = source / "tree"
    (tree / "inner").mkdir(parents=True)
    (tree / "inner" / "f").write_text("x")
    (tree / "g").write_text("y")

    result = transfer_target(COPY, _target(tree), source, destination)

    assert result.done
    assert (destination / "tree" / "inner" / "f").read_text() == "x"
    assert (destination / "tree" / "g").read_text() == "y"
    assert (tree / "g").exists()


def test_copy_conflict_takes_free_name_and_spares_existing(
    dirs: tuple[Path, Path],
) -> None:
    source, destination = dirs
    (source / "a.txt").write_text("new")
    (destination / "a.txt").write_text("old")

    first = transfer_target(COPY, _target(source / "a.txt"), source, destination)
    second = transfer_target(COPY, _target(source / "a.txt"), source, destination)

    assert first.destination == destination / "a (копия).txt"
    assert second.destination == destination / "a (копия 2).txt"
    assert (destination / "a.txt").read_text() == "old"
    assert (destination / "a (копия 2).txt").read_text() == "new"


def test_copy_into_same_directory_makes_suffixed_copy(tmp_path: Path) -> None:
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f").write_text("1")

    result = transfer_target(COPY, _target(tmp_path / "d"), tmp_path, tmp_path)

    assert result.destination == tmp_path / "d (копия)"
    assert (tmp_path / "d (копия)" / "f").read_text() == "1"


def test_free_name_keeps_extension_and_fits_name_max() -> None:
    assert free_name("a.tar.gz", False, 1) == "a.tar (копия).gz"
    assert free_name(".bashrc", False, 2) == ".bashrc (копия 2)"
    assert free_name("photos.2026", True, 1) == "photos.2026 (копия)"

    long = free_name("я" * 200 + ".txt", False, 3)
    assert len(long.encode()) <= 255
    assert long.endswith(" (копия 3).txt")


def test_move_renames_and_removes_source(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs
    (source / "a").write_text("1")

    result = transfer_target(MOVE, _target(source / "a"), source, destination)

    assert result.done
    assert not (source / "a").exists()
    assert (destination / "a").read_text() == "1"


def test_move_conflict_is_skipped_and_nothing_changes(
    dirs: tuple[Path, Path],
) -> None:
    source, destination = dirs
    (source / "a").write_text("new")
    (destination / "a").write_text("old")

    result = transfer_target(MOVE, _target(source / "a"), source, destination)

    assert result.outcome is TransferOutcome.FAILED
    assert (source / "a").read_text() == "new"
    assert (destination / "a").read_text() == "old"


def test_move_onto_existing_directory_does_not_merge(
    dirs: tuple[Path, Path],
) -> None:
    source, destination = dirs
    (source / "d").mkdir()
    (source / "d" / "new").write_text("1")
    (destination / "d").mkdir()

    result = transfer_target(MOVE, _target(source / "d"), source, destination)

    assert not result.done
    assert (source / "d" / "new").exists()
    assert list((destination / "d").iterdir()) == []


def test_move_into_same_directory_is_a_noop(tmp_path: Path) -> None:
    (tmp_path / "a").write_text("1")

    result = transfer_target(MOVE, _target(tmp_path / "a"), tmp_path, tmp_path)

    assert result.done
    assert (tmp_path / "a").read_text() == "1"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a"]


@pytest.mark.usefixtures("cross_fs")
def test_move_across_file_systems_copies_then_deletes(
    dirs: tuple[Path, Path],
) -> None:
    source, destination = dirs
    (source / "tree" / "in").mkdir(parents=True)
    (source / "tree" / "in" / "f").write_text("x")

    result = transfer_target(MOVE, _target(source / "tree"), source, destination)

    assert result.done
    assert (destination / "tree" / "in" / "f").read_text() == "x"
    assert not (source / "tree").exists()


@pytest.mark.usefixtures("cross_fs")
def test_cross_fs_move_failure_keeps_source_and_cleans_destination(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    source, destination = dirs
    tree = source / "tree"
    tree.mkdir()
    (tree / "a").write_text("1")
    (tree / "b").write_text("2")
    # An unreadable member makes the copy fail after "a" was already written.
    (tree / "b").chmod(0)
    try:
        if os.access(tree / "b", os.R_OK):
            pytest.skip("permissions are not enforced for this user")

        result = transfer_target(MOVE, _target(tree), source, destination)
    finally:
        (tree / "b").chmod(0o644)

    assert result.outcome is TransferOutcome.FAILED
    assert (tree / "a").exists()
    assert (tree / "b").exists()
    assert not (destination / "tree" / "b").exists()


@pytest.mark.usefixtures("cross_fs")
def test_cross_fs_move_conflict_deletes_nothing(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs
    (source / "a").write_text("new")
    (destination / "a").write_text("old")

    result = transfer_target(MOVE, _target(source / "a"), source, destination)

    assert not result.done
    assert (source / "a").read_text() == "new"
    assert (destination / "a").read_text() == "old"


def test_symlink_is_copied_as_link_and_not_followed(
    dirs: tuple[Path, Path], tmp_path: Path
) -> None:
    source, destination = dirs
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_text("s")
    (source / "link").symlink_to(outside)
    (source / "tree").mkdir()
    (source / "tree" / "inner").symlink_to(outside)

    transfer_target(COPY, _target(source / "link"), source, destination)
    transfer_target(COPY, _target(source / "tree"), source, destination)

    assert (destination / "link").is_symlink()
    assert os.readlink(destination / "link") == str(outside)
    assert (destination / "tree" / "inner").is_symlink()


def test_broken_symlink_is_copied(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs
    (source / "dangling").symlink_to("/nonexistent/target")

    result = transfer_target(COPY, _target(source / "dangling"), source, destination)

    assert result.done
    assert os.readlink(destination / "dangling") == "/nonexistent/target"


def test_special_file_is_not_opened_or_copied(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs
    os.mkfifo(source / "pipe")

    result = transfer_target(COPY, _target(source / "pipe"), source, destination)

    assert result.outcome is TransferOutcome.FAILED
    assert not (destination / "pipe").exists()


def test_special_file_moves_by_rename_within_one_fs(
    dirs: tuple[Path, Path],
) -> None:
    source, destination = dirs
    os.mkfifo(source / "pipe")

    result = transfer_target(MOVE, _target(source / "pipe"), source, destination)

    assert result.done
    assert (destination / "pipe").exists()


@pytest.mark.usefixtures("cross_fs")
def test_special_file_does_not_cross_file_systems(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs
    os.mkfifo(source / "pipe")

    result = transfer_target(MOVE, _target(source / "pipe"), source, destination)

    assert not result.done
    assert (source / "pipe").exists()


def test_boundary_refusals_write_and_delete_nothing(
    dirs: tuple[Path, Path], tmp_path: Path
) -> None:
    source, destination = dirs
    (source / "tree").mkdir()
    (source / "tree" / "sub").mkdir()
    (source / "f").write_text("1")
    (tmp_path / "elsewhere").write_text("e")

    cases = [
        # not a direct child of the listed directory
        (_target(tmp_path / "elsewhere"), destination),
        (TransferTarget(source / ".." / "src" / "f" / "x", "x"), destination),
        # the destination is not a directory
        (_target(source / "f"), source / "f"),
        # the destination is missing
        (_target(source / "f"), tmp_path / "missing"),
        # the destination is inside the source
        (_target(source / "tree"), source / "tree" / "sub"),
        (_target(source / "tree"), source / "tree"),
        # the destination is not absolute
        (_target(source / "f"), Path("relative")),
    ]
    for kind in (COPY, MOVE):
        for target, where in cases:
            result = transfer_target(kind, target, source, where)
            assert result.outcome is TransferOutcome.FAILED, (kind, target, where)

    assert (source / "f").read_text() == "1"
    assert (tmp_path / "elsewhere").read_text() == "e"
    assert list(destination.iterdir()) == []
    assert list((source / "tree" / "sub").iterdir()) == []


def test_destination_reached_through_symlink_is_still_inside_source(
    dirs: tuple[Path, Path],
) -> None:
    source, destination = dirs
    (source / "tree").mkdir()
    (destination / "via").symlink_to(source / "tree")

    result = transfer_target(
        COPY, _target(source / "tree"), source, destination / "via"
    )

    assert result.outcome is TransferOutcome.FAILED


def test_vanished_source_fails_without_writing(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs

    result = transfer_target(COPY, _target(source / "gone"), source, destination)

    assert result.outcome is TransferOutcome.FAILED
    assert list(destination.iterdir()) == []


def test_cancelled_before_start_does_nothing(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs
    (source / "a").write_text("1")
    (source / "b").write_text("2")
    cancel = Gio.Cancellable()
    cancel.cancel()

    results = transfer_targets(
        COPY,
        [_target(source / "a"), _target(source / "b")],
        source,
        destination,
        cancel,
    )

    assert [r.outcome for r in results] == [TransferOutcome.CANCELLED] * 2
    assert list(destination.iterdir()) == []


def test_cancel_between_files_keeps_finished_and_removes_partial_dirs(
    dirs: tuple[Path, Path],
) -> None:
    source, destination = dirs
    tree = source / "tree"
    (tree / "deep").mkdir(parents=True)
    (tree / "deep" / "f").write_text("1")
    cancel = Gio.Cancellable()
    (source / "first").write_text("1")

    first = transfer_target(
        COPY, _target(source / "first"), source, destination, cancel
    )
    cancel.cancel()
    second = transfer_target(COPY, _target(tree), source, destination, cancel)

    assert first.done
    assert second.outcome is TransferOutcome.CANCELLED
    assert (destination / "first").exists()
    assert not (destination / "tree").exists()


def test_single_file_reports_byte_progress(dirs: tuple[Path, Path]) -> None:
    source, destination = dirs
    (source / "big").write_bytes(b"x" * 300_000)
    ticks: list[tuple[int, int]] = []

    transfer_target(
        COPY,
        _target(source / "big"),
        source,
        destination,
        None,
        lambda done, total: ticks.append((done, total)),
    )

    assert ticks
    assert ticks[-1] == (300_000, 300_000)


def test_summary_and_title_text() -> None:
    one = TransferTarget(Path("/s/a\nb"), "a\nb")
    assert transfer_title(COPY, [one]) == "Копирование a\\x0ab"
    assert transfer_title(MOVE, [one, one]) == "Перенос: 2 объекта"

    from volna.files.transfer import TransferResult

    done = TransferResult(one, TransferOutcome.DONE)
    failed = TransferResult(one, TransferOutcome.FAILED, "x")
    assert transfer_summary(MOVE, [done, failed]) == "Перенесено: 1 из 2"
    assert transfer_summary(COPY, [failed, failed]) == "Не удалось скопировать: 2"
    assert transfer_summary(COPY, [done]) == "Скопировано: a\\x0ab"
