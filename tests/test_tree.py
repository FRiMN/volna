"""Directory-tree data: immediate subdirectories, no display needed."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from volna.tree import has_hidden_component, has_subdirectories, subdirectories


def test_lists_only_directories_sorted_by_name(tmp_path: Path) -> None:
    (tmp_path / "zeta").mkdir()
    (tmp_path / "alpha").mkdir()
    (tmp_path / "middle").mkdir()
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")

    assert [path.name for path in subdirectories(tmp_path)] == [
        "alpha",
        "middle",
        "zeta",
    ]


def test_includes_hidden_directories_by_default(tmp_path: Path) -> None:
    (tmp_path / ".config").mkdir()
    (tmp_path / "visible").mkdir()

    assert [path.name for path in subdirectories(tmp_path)] == [
        ".config",
        "visible",
    ]


def test_can_hide_hidden_directories(tmp_path: Path) -> None:
    (tmp_path / ".config").mkdir()
    (tmp_path / "visible").mkdir()

    assert [path.name for path in subdirectories(tmp_path, show_hidden=False)] == [
        "visible",
    ]


def test_hidden_directories_do_not_count_as_children_when_hidden(
    tmp_path: Path,
) -> None:
    (tmp_path / ".config").mkdir()

    assert has_subdirectories(tmp_path, show_hidden=False) is False


def test_an_absolute_path_reports_a_hidden_component() -> None:
    assert has_hidden_component(Path("/home/user/.config/app")) is True
    assert has_hidden_component(Path("/home/user")) is False
    assert has_hidden_component(Path("/")) is False


def test_relative_and_dotdot_paths_have_no_filesystem_component() -> None:
    assert has_hidden_component(Path(".config/app")) is False
    assert has_hidden_component(Path("/home/user/../.config")) is True


def test_follows_a_symlink_to_a_directory(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as exc:  # pragma: no cover - filesystem without symlinks
        pytest.skip(f"cannot create a symlink here: {exc}")

    assert [path.name for path in subdirectories(tmp_path)] == ["link", "target"]


def test_leaves_out_a_dangling_symlink(tmp_path: Path) -> None:
    link = tmp_path / "dangling"
    try:
        link.symlink_to(tmp_path / "missing", target_is_directory=True)
    except OSError as exc:  # pragma: no cover - filesystem without symlinks
        pytest.skip(f"cannot create a symlink here: {exc}")

    assert subdirectories(tmp_path) == []


def test_raises_for_an_unreadable_directory(tmp_path: Path) -> None:
    if os.geteuid() == 0:  # pragma: no cover - root ignores the mode
        pytest.skip("root can read a directory with mode 0")

    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        with pytest.raises(OSError):
            subdirectories(locked)
    finally:
        locked.chmod(0o700)


def test_raises_for_a_regular_file(tmp_path: Path) -> None:
    file = tmp_path / "note.txt"
    file.write_text("x", encoding="utf-8")

    with pytest.raises(OSError):
        subdirectories(file)


def test_has_subdirectories_is_true_for_a_directory(tmp_path: Path) -> None:
    (tmp_path / "child").mkdir()

    assert has_subdirectories(tmp_path) is True


def test_has_subdirectories_is_false_for_files_and_empty_directories(
    tmp_path: Path,
) -> None:
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")

    assert has_subdirectories(tmp_path) is False
    assert has_subdirectories(tmp_path / "note.txt") is False
    assert has_subdirectories(tmp_path / "missing") is False
