"""Bookmark rules: paths, labels and the ordered list (pure, no GTK).

A bookmark is a named local directory the user keeps. These tests pin the
rules the panel and the store must not bypass: one entry per path, labels are
single clean lines, and nothing but a local absolute directory is accepted.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from volna.bookmarks import (
    MAX_LABEL_LENGTH,
    Bookmark,
    BookmarkBook,
    BookmarkError,
    clean_label,
    default_label,
    local_directory,
)
from volna.trash import TRASH_LOCATION


def test_a_renamed_directory_moves_the_bookmark_and_keeps_its_label() -> None:
    book = BookmarkBook([Bookmark(Path("/work/photos"), "Снимки")])

    assert book.rewrite_prefix(Path("/work/photos"), Path("/work/pictures")) == 1

    [bookmark] = book.items
    assert bookmark.path == Path("/work/pictures")
    assert bookmark.label == "Снимки"


def test_a_rename_moves_bookmarks_nested_inside_the_directory() -> None:
    book = BookmarkBook(
        [
            Bookmark(Path("/work/photos/2026"), "Этот год"),
            Bookmark(Path("/work/notes"), "Заметки"),
        ]
    )

    assert book.rewrite_prefix(Path("/work/photos"), Path("/work/pictures")) == 1

    assert [bookmark.path for bookmark in book.items] == [
        Path("/work/pictures/2026"),
        Path("/work/notes"),
    ]


def test_a_path_that_is_only_a_common_prefix_is_not_moved() -> None:
    book = BookmarkBook([Bookmark(Path("/workshop"), "Мастерская")])

    assert book.rewrite_prefix(Path("/work"), Path("/office")) == 0
    assert book.items[0].path == Path("/workshop")


def test_default_label_names_the_directory(tmp_path: Path) -> None:
    home = Path.home()

    assert default_label(home) == "Домашняя папка"
    assert default_label(Path("/")) == "/"
    assert default_label(tmp_path / "проект") == "проект"


def test_default_label_is_one_clean_line(tmp_path: Path) -> None:
    path = tmp_path / "два\nслова\tи\x1bещё"

    assert default_label(path) == "два слова и ещё"


def test_default_label_is_cut_to_the_label_limit(tmp_path: Path) -> None:
    path = tmp_path / ("я" * (MAX_LABEL_LENGTH + 10))

    assert len(default_label(path)) == MAX_LABEL_LENGTH


@pytest.mark.parametrize("raw", ["", "   ", "\t\n"])
def test_empty_label_is_rejected(raw: str) -> None:
    with pytest.raises(BookmarkError, match="не может быть пустым"):
        clean_label(raw)


def test_label_is_folded_to_one_clean_line() -> None:
    assert clean_label("  Мой \n\t проект  ") == "Мой проект"


def test_overlong_label_is_rejected() -> None:
    with pytest.raises(BookmarkError, match="длиннее"):
        clean_label("я" * (MAX_LABEL_LENGTH + 1))


def test_control_character_is_rejected() -> None:
    with pytest.raises(BookmarkError, match="непечатаемый"):
        clean_label("a\x00b")


def test_relative_path_is_not_a_directory_location() -> None:
    with pytest.raises(BookmarkError, match="абсолютный"):
        local_directory(Path("relative/dir"))


def test_trash_cannot_be_bookmarked() -> None:
    with pytest.raises(BookmarkError, match="Корзину"):
        local_directory(TRASH_LOCATION)


def test_path_with_a_nul_byte_is_rejected() -> None:
    with pytest.raises(BookmarkError, match="недопустимый"):
        local_directory(Path("/tmp/a\x00b"))


def test_add_appends_in_order_and_finds_by_path(tmp_path: Path) -> None:
    book = BookmarkBook()
    first = book.add(tmp_path / "a")
    second = book.add(tmp_path / "b")

    assert book.items == (first, second)
    assert book.find(tmp_path / "a") == first
    assert book.find(tmp_path / "missing") is None


def test_add_uses_the_directory_name_by_default(tmp_path: Path) -> None:
    path = tmp_path / "проект"

    assert BookmarkBook().add(path).label == "проект"


def test_add_accepts_an_explicit_label(tmp_path: Path) -> None:
    path = tmp_path / "a"

    assert BookmarkBook().add(path, "  Мой  проект ").label == "Мой проект"


def test_add_rejects_a_duplicate_path(tmp_path: Path) -> None:
    book = BookmarkBook()
    book.add(tmp_path, "Мой")

    with pytest.raises(BookmarkError, match="Уже в закладках: Мой"):
        book.add(tmp_path)


def test_construction_drops_duplicate_paths(tmp_path: Path) -> None:
    path = tmp_path / "a"
    book = BookmarkBook([Bookmark(path, "Первый"), Bookmark(path, "Второй")])

    assert [b.label for b in book.items] == ["Первый"]


def test_rename_keeps_the_position(tmp_path: Path) -> None:
    book = BookmarkBook()
    first = book.add(tmp_path / "a")
    second = book.add(tmp_path / "b")

    renamed = book.rename(first.path, "Новое имя")

    assert renamed.path == first.path
    assert book.items == (renamed, second)
    assert book.find(first.path) == renamed


def test_rename_rejects_an_empty_label(tmp_path: Path) -> None:
    book = BookmarkBook()
    bookmark = book.add(tmp_path)

    with pytest.raises(BookmarkError, match="не может быть пустым"):
        book.rename(bookmark.path, "  ")


def test_rename_of_an_unknown_path_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(BookmarkError, match="не найдена"):
        BookmarkBook().rename(tmp_path, "Новое")


def test_remove_returns_the_bookmark_and_drops_it(tmp_path: Path) -> None:
    book = BookmarkBook()
    bookmark = book.add(tmp_path)

    assert book.remove(tmp_path) == bookmark
    assert book.items == ()
    assert book.remove(tmp_path) is None


def test_entries_round_trip_through_their_mapping(tmp_path: Path) -> None:
    bookmark = Bookmark(tmp_path, "Проект")

    assert Bookmark.from_mapping(bookmark.to_mapping()) == bookmark


def test_missing_label_falls_back_to_the_directory_name(tmp_path: Path) -> None:
    bookmark = Bookmark.from_mapping({"path": str(tmp_path)})

    assert bookmark is not None
    assert bookmark.label == tmp_path.name


def test_invalid_label_falls_back_without_losing_the_path(tmp_path: Path) -> None:
    bookmark = Bookmark.from_mapping({"path": str(tmp_path), "label": "  "})

    assert bookmark is not None
    assert bookmark.label == tmp_path.name


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {},
        {"path": ""},
        {"path": 42},
        {"path": "relative"},
        {"path": str(TRASH_LOCATION)},
    ],
)
def test_unusable_entries_are_skipped(raw: object) -> None:
    assert Bookmark.from_mapping(raw) is None
