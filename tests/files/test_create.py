"""Create an empty file or directory inside the listed directory.

The creation path is tested against a temporary directory: the result is the
only thing the UI acts on, and the trust boundary is the name validation plus
the no-overwrite open/mkdir calls.
"""

from __future__ import annotations

from pathlib import Path

from volna.files.create import (
    CreateKind,
    create_entry,
    validate_name,
)


def test_create_file_makes_an_empty_file(tmp_path: Path) -> None:
    result = create_entry(tmp_path, "note.txt", CreateKind.FILE)

    assert result.created
    assert result.error is None
    assert result.target.path == tmp_path / "note.txt"
    assert (tmp_path / "note.txt").is_file()
    assert (tmp_path / "note.txt").read_bytes() == b""


def test_create_directory_makes_an_empty_directory(tmp_path: Path) -> None:
    result = create_entry(tmp_path, "docs", CreateKind.DIRECTORY)

    assert result.created
    assert result.error is None
    folder = tmp_path / "docs"
    assert folder.is_dir()
    assert list(folder.iterdir()) == []


def test_create_refuses_to_overwrite_an_existing_file(tmp_path: Path) -> None:
    existing = tmp_path / "note.txt"
    existing.write_text("keep", encoding="utf-8")

    result = create_entry(tmp_path, "note.txt", CreateKind.FILE)

    assert not result.created
    assert result.error == "Объект с таким именем уже существует"
    assert existing.read_text(encoding="utf-8") == "keep"


def test_create_refuses_to_replace_an_existing_directory(tmp_path: Path) -> None:
    existing = tmp_path / "docs"
    existing.mkdir()

    result = create_entry(tmp_path, "docs", CreateKind.DIRECTORY)

    assert not result.created
    assert result.error == "Объект с таким именем уже существует"
    assert existing.is_dir()


def test_create_refuses_a_symlink_with_that_name(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.write_text("keep", encoding="utf-8")
    link = tmp_path / "note.txt"
    link.symlink_to(outside)

    result = create_entry(tmp_path, "note.txt", CreateKind.FILE)

    assert not result.created
    assert result.error == "Объект с таким именем уже существует"
    assert outside.read_text(encoding="utf-8") == "keep"


def test_create_in_a_missing_directory_reports_it(tmp_path: Path) -> None:
    missing = tmp_path / "missing"

    result = create_entry(missing, "note.txt", CreateKind.FILE)

    assert not result.created
    assert result.error == "Каталог больше не существует"


def test_create_rejects_a_relative_directory(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)

    result = create_entry(Path("."), "note.txt", CreateKind.FILE)

    assert not result.created
    assert result.error is not None
    assert not (tmp_path / "note.txt").exists()


def test_validate_name_accepts_a_hidden_file() -> None:
    assert validate_name(".gitignore") is None
    assert validate_name("a b.txt") is None


def test_validate_name_rejects_an_empty_name() -> None:
    assert validate_name("") == "Введите имя"
    assert validate_name("   ") == "Введите имя"


def test_validate_name_rejects_path_separators_and_dots() -> None:
    for name in ("a/b", "/abs", "..", ".", "../outside", "a\0b"):
        assert validate_name(name) == "Недопустимое имя", name


def test_validate_name_rejects_a_name_longer_than_255_bytes() -> None:
    assert validate_name("a" * 256) == "Имя слишком длинное"
    assert validate_name("я" * 128) == "Имя слишком длинное"
