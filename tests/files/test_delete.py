"""Delete a listing entry: the recoverable move and the permanent removal.

The permanent path is tested against a temporary directory; the trash move is
tested through the backend seam, so the suite never touches the user's real
trash. Both paths share the same trust-boundary check: only a direct child of
the listed directory may be deleted.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.files import delete as delete_module  # noqa: E402
from volna.files.delete import (  # noqa: E402
    DeleteKind,
    DeleteResult,
    DeleteTarget,
    delete_summary,
    delete_target,
    delete_targets,
    delete_title,
)


def _target(path: Path) -> DeleteTarget:
    return DeleteTarget(path, path.name, path.is_dir())


def test_permanent_delete_removes_a_file(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")

    result = delete_target(_target(file), tmp_path, True)

    assert result.kind is DeleteKind.REMOVED
    assert result.done
    assert not file.exists()


def test_permanent_delete_removes_a_directory_recursively(tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "inside.txt").write_text("x", encoding="utf-8")
    nested = folder / "nested"
    nested.mkdir()
    (nested / "deep.txt").write_text("x", encoding="utf-8")

    result = delete_target(_target(folder), tmp_path, True)

    assert result.kind is DeleteKind.REMOVED
    assert not folder.exists()


def test_permanent_delete_does_not_follow_a_symlink(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(outside, target_is_directory=True)

    result = delete_target(_target(link), tmp_path, True)

    assert result.kind is DeleteKind.REMOVED
    assert not link.exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_the_trash_move_is_the_recoverable_path(tmp_path: Path, monkeypatch) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")
    moved: list[str] = []

    def move(source) -> bool:
        moved.append(source.get_uri())
        return True

    monkeypatch.setattr(delete_module, "_move_to_trash", move)

    result = delete_target(_target(file), tmp_path, False)

    assert result.kind is DeleteKind.TRASHED
    assert moved == [file.as_uri()]


def test_an_unavailable_trash_is_reported(tmp_path: Path, monkeypatch) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")
    monkeypatch.setattr(delete_module, "_move_to_trash", lambda _source: False)

    result = delete_target(_target(file), tmp_path, False)

    assert result.kind is DeleteKind.FAILED
    assert result.error == "the trash is not available"
    assert file.exists()


def test_a_missing_entry_is_already_gone(tmp_path: Path) -> None:
    missing = tmp_path / "missing.txt"

    result = delete_target(_target(missing), tmp_path, True)

    assert result.kind is DeleteKind.REMOVED


def test_a_path_outside_the_listed_directory_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")

    result = delete_target(_target(outside), root, True)

    assert result.kind is DeleteKind.FAILED
    assert outside.read_text(encoding="utf-8") == "keep"


def test_the_listed_directory_itself_is_refused(tmp_path: Path) -> None:
    result = delete_target(_target(tmp_path), tmp_path, True)

    assert result.kind is DeleteKind.FAILED
    assert tmp_path.exists()


def test_delete_targets_continues_after_a_refusal(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    good = root / "good.txt"
    good.write_text("good", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("keep", encoding="utf-8")

    results = delete_targets(
        (_target(good), _target(outside)),
        root,
        True,
    )

    assert [result.kind for result in results] == [
        DeleteKind.REMOVED,
        DeleteKind.FAILED,
    ]
    assert not good.exists()
    assert outside.read_text(encoding="utf-8") == "keep"


def test_delete_summary_names_the_outcome_and_escapes_a_name() -> None:
    trashed = DeleteTarget(Path("/d/a.txt"), "a.txt")
    removed = DeleteTarget(Path("/d/b.txt"), "b.txt")
    weird = DeleteTarget(Path("/d/c"), "evil\nline")
    failed = DeleteTarget(Path("/d/d.txt"), "d.txt")

    assert delete_summary((), False) == "Нечего удалять"
    assert (
        delete_summary((DeleteResult(trashed, DeleteKind.TRASHED),), False)
        == "В корзину: a.txt"
    )
    assert (
        delete_summary((DeleteResult(removed, DeleteKind.REMOVED),), True)
        == "Удалено: b.txt"
    )
    assert (
        delete_summary((DeleteResult(weird, DeleteKind.REMOVED),), True)
        == "Удалено: evil\\x0aline"
    )
    assert (
        delete_summary((DeleteResult(failed, DeleteKind.FAILED),), True)
        == "Не удалось удалить: d.txt"
    )


def test_delete_summary_counts_a_batch() -> None:
    target = DeleteTarget(Path("/d/a.txt"), "a.txt")
    done = DeleteResult(target, DeleteKind.REMOVED)
    failed = DeleteResult(target, DeleteKind.FAILED)

    assert delete_summary((done, done), True) == "Удалено: 2"
    assert delete_summary((done, failed), True) == "Удалено: 1 из 2"
    assert delete_summary((done, failed), False) == "В корзину: 1 из 2"
    assert delete_summary((failed, failed), True) == "Не удалось удалить: 2"


def test_delete_title_names_one_entry_and_counts_a_set() -> None:
    weird = DeleteTarget(Path("/d/c"), "evil\nline")

    assert delete_title((DeleteTarget(Path("/d/a.txt"), "a.txt"),)) == (
        "Удаление a.txt"
    )
    assert delete_title((weird,)) == "Удаление evil\\x0aline"
    assert (
        delete_title(
            (weird, DeleteTarget(Path("/d/b"), "b"), DeleteTarget(Path("/d/c"), "c"))
        )
        == "Удаление: 3 объекта"
    )
    assert (
        delete_title(
            tuple(DeleteTarget(Path(f"/d/{index}"), str(index)) for index in range(5))
        )
        == "Удаление: 5 объектов"
    )
