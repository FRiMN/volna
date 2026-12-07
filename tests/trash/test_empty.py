"""Permanent deletion of trash children.

The tests use a temporary directory as the trash root: ``Gio.File.delete`` is
the same call the real ``trash:///`` backend handles, but the test does not
depend on GVfs or on the user's actual trash.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.trash.empty import (  # noqa: E402
    EmptyError,
    EmptyOutcome,
    EmptyResult,
    EmptyTarget,
    _delete_tree,
    empty_summary,
    empty_target,
    empty_targets,
    empty_trash,
)


def test_empty_trash_removes_every_child(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / ".hidden").write_text("h")
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "inside").write_text("x")

    results = empty_trash(tmp_path.as_uri())

    assert {result.target.name for result in results} == {
        "a.txt",
        ".hidden",
        "folder",
    }
    assert all(result.removed for result in results)
    assert list(tmp_path.iterdir()) == []


def test_empty_target_removes_a_directory_recursively(tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "inside").write_text("x")
    target = EmptyTarget(folder.as_uri(), "folder")

    result = empty_target(target, root_uri=tmp_path.as_uri())

    assert result.outcome is EmptyOutcome.REMOVED
    assert not folder.exists()


def test_empty_target_does_not_follow_a_symlink(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    link = root / "link"
    link.symlink_to(outside, target_is_directory=True)
    target = EmptyTarget(link.as_uri(), "link")

    result = empty_target(target, root_uri=root.as_uri())

    assert result.outcome is EmptyOutcome.REMOVED
    assert not link.exists()
    assert (outside / "keep.txt").read_text() == "keep"


def test_empty_target_rejects_a_uri_outside_the_root(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    target = EmptyTarget(outside.as_uri(), "outside.txt")

    result = empty_target(target, root_uri=root.as_uri())

    assert result.outcome is EmptyOutcome.FAILED
    assert outside.read_text() == "keep"


def test_empty_target_treats_a_missing_item_as_removed(tmp_path: Path) -> None:
    target = EmptyTarget((tmp_path / "missing.txt").as_uri(), "missing.txt")

    result = empty_target(target, root_uri=tmp_path.as_uri())

    assert result.outcome is EmptyOutcome.REMOVED


def test_empty_targets_continues_after_a_failure(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    good = root / "good.txt"
    good.write_text("good")
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")

    results = empty_targets(
        (
            EmptyTarget(good.as_uri(), "good.txt"),
            EmptyTarget(outside.as_uri(), "outside.txt"),
        ),
        root_uri=root.as_uri(),
    )

    assert [result.outcome for result in results] == [
        EmptyOutcome.REMOVED,
        EmptyOutcome.FAILED,
    ]
    assert not good.exists()
    assert outside.read_text() == "keep"


def test_empty_trash_reports_an_unreadable_root(tmp_path: Path) -> None:
    with pytest.raises(EmptyError):
        empty_trash((tmp_path / "missing").as_uri())


def test_delete_tree_deletes_a_top_level_item_whole() -> None:
    class TopLevel:
        deleted = False

        def delete(self, cancellable=None):
            self.deleted = True

        def enumerate_children(self, *args):
            raise AssertionError("a top-level item must not be entered")

    item = TopLevel()

    _delete_tree(item)

    assert item.deleted


def test_empty_summary_counts() -> None:
    target = EmptyTarget("trash:///a", "a")
    removed = EmptyResult(target, EmptyOutcome.REMOVED)
    failed = EmptyResult(target, EmptyOutcome.FAILED)

    assert empty_summary(()) == "Корзина уже пуста"
    assert empty_summary((removed, removed)) == "Корзина очищена: 2"
    assert empty_summary((removed, removed, failed)) == "Удалено: 2 из 3"
    assert empty_summary((failed, failed)) == "Не удалось очистить корзину: 2"
