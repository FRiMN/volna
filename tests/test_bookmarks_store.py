"""The bookmarks JSON document: shape, decoding and degraded failures.

Bookmarks are user data in their own file (design/decisions/panels/bookmarks.md),
so the store follows the presets contract: a corrupt document is kept aside,
a newer one is never overwritten, and a write failure reports ``False``
instead of raising into the window.
"""

from __future__ import annotations

import json
from pathlib import Path

from volna.bookmarks import Bookmark
from volna.bookmarks_store import (
    JsonBookmarkStore,
    MemoryBookmarkStore,
    create_bookmark_store,
)
from volna.display.store import SettingsPaths


def _paths(tmp_path: Path) -> SettingsPaths:
    directory = tmp_path / "volna"
    return SettingsPaths(directory=directory, file=directory / "settings.json")


def test_store_round_trips_bookmarks(tmp_path: Path) -> None:
    store = JsonBookmarkStore(_paths(tmp_path))
    bookmarks = (Bookmark(Path("/home/nik/проект"), "Проект"),)

    assert store.save(bookmarks) is True

    loaded = JsonBookmarkStore(_paths(tmp_path)).load()
    assert loaded.bookmarks == bookmarks
    assert loaded.issues == ()


def test_document_has_a_version_and_the_kept_order(tmp_path: Path) -> None:
    store = JsonBookmarkStore(_paths(tmp_path))
    store.save(
        (
            Bookmark(Path("/home/nik/a"), "a"),
            Bookmark(Path("/home/nik/b"), "b"),
        )
    )

    document = json.loads(
        (tmp_path / "volna" / "bookmarks.json").read_text(encoding="utf-8")
    )
    assert document == {
        "schema_version": 1,
        "bookmarks": [
            {"path": "/home/nik/a", "label": "a"},
            {"path": "/home/nik/b", "label": "b"},
        ],
    }


def test_saved_file_is_private_and_the_directory_is_not_shared(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)

    assert JsonBookmarkStore(paths).save((Bookmark(Path("/home/nik/a"), "a"),))

    assert (paths.directory.stat().st_mode & 0o777) == 0o700
    assert ((paths.directory / "bookmarks.json").stat().st_mode & 0o777) == 0o600


def test_missing_file_loads_an_empty_list(tmp_path: Path) -> None:
    document = JsonBookmarkStore(_paths(tmp_path)).load()

    assert document.bookmarks == ()
    assert document.issues == ()


def test_non_regular_file_is_not_read(tmp_path: Path) -> None:
    import os

    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    fifo = paths.directory / "bookmarks.json"
    os.mkfifo(fifo)

    document = JsonBookmarkStore(paths).load()

    assert document.bookmarks == ()
    assert "не обычный файл" in document.issues[0]


def test_huge_file_is_not_parsed(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    (paths.directory / "bookmarks.json").write_text(
        "{" + " " * ((1 << 20) + 1) + "}", encoding="utf-8"
    )

    document = JsonBookmarkStore(paths).load()

    assert document.bookmarks == ()
    assert "слишком большой" in document.issues[0]


def test_corrupt_file_is_kept_before_the_next_save(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    file = paths.directory / "bookmarks.json"
    file.write_text("{not json", encoding="utf-8")
    store = JsonBookmarkStore(paths)

    document = store.load()
    store.save((Bookmark(Path("/home/nik/a"), "a"),))

    assert document.issues
    backups = list(paths.directory.glob("bookmarks.json.invalid-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{not json"
    assert JsonBookmarkStore(paths).load().bookmarks == (
        Bookmark(Path("/home/nik/a"), "a"),
    )


def test_invalid_entries_are_skipped_with_an_issue(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    (paths.directory / "bookmarks.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "bookmarks": [
                    {"path": "/home/nik/a", "label": "a"},
                    {"path": "relative", "label": "чужой"},
                    {"path": "/home/nik/a", "label": "дубль"},
                    "junk",
                ],
            }
        ),
        encoding="utf-8",
    )

    document = JsonBookmarkStore(paths).load()

    assert [bookmark.label for bookmark in document.bookmarks] == ["a"]
    assert document.issues


def test_missing_label_reads_back_as_the_directory_name(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    (paths.directory / "bookmarks.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "bookmarks": [{"path": "/home/nik/проект"}],
            }
        ),
        encoding="utf-8",
    )

    document = JsonBookmarkStore(paths).load()

    assert document.bookmarks == (Bookmark(Path("/home/nik/проект"), "проект"),)


def test_newer_schema_is_read_only(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    file = paths.directory / "bookmarks.json"
    original = '{"schema_version": 9, "bookmarks": []}'
    file.write_text(original, encoding="utf-8")
    store = JsonBookmarkStore(paths)

    document = store.load()

    assert document.issues
    assert store.save((Bookmark(Path("/home/nik/a"), "a"),)) is False
    assert file.read_text(encoding="utf-8") == original


def test_unwritable_directory_reports_failure(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("file, not a directory", encoding="utf-8")
    store = JsonBookmarkStore(SettingsPaths(blocker / "volna", blocker / "x"))

    assert store.save((Bookmark(Path("/home/nik/a"), "a"),)) is False


def test_memory_store_keeps_bookmarks_and_records_the_save() -> None:
    store = MemoryBookmarkStore()
    bookmarks = (Bookmark(Path("/home/nik/a"), "a"),)

    assert store.save(bookmarks) is True
    assert store.load().bookmarks == bookmarks
    assert store.saved == bookmarks


def test_no_paths_creates_the_memory_store() -> None:
    store = create_bookmark_store(None)

    assert isinstance(store, MemoryBookmarkStore)
    document = store.load()
    assert document.bookmarks == ()
    assert "не сохранятся" in document.issues[0]
