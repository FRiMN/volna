"""The virtual trash location: resolution, scanning and restore primitives.

The scanner and the restore run against ``file://`` URIs of a temporary
directory: the GIO calls are the same ones the real ``trash:///`` location
uses, but the test does not depend on GVfs or on the user's actual trash.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

pytest.importorskip("gi")

from gi.repository import Gio  # noqa: E402

from volna.core.entry import Kind  # noqa: E402
from volna.core.scanner import Batch, Phase, ScanError  # noqa: E402
from volna.trash import (  # noqa: E402
    TRASH_LOCATION,
    TRASH_URI,
    is_trash_location,
)
from volna.trash.restore import (  # noqa: E402
    RestoreOutcome,
    RestoreResult,
    RestoreTarget,
    display_path,
    original_path,
    restore_summary,
    restore_target,
    restore_targets,
    restore_title,
)
from volna.trash.scan import TrashScanner, _deletion_time, has_trash_items  # noqa: E402


def test_trash_location_is_virtual() -> None:
    assert TRASH_URI == "trash:///"
    assert is_trash_location(TRASH_LOCATION)
    assert not is_trash_location(Path.home())


def test_original_path_accepts_normalized_absolute_paths(tmp_path: Path) -> None:
    assert original_path(str(tmp_path / "file")) == tmp_path / "file"
    assert original_path(str(tmp_path / "a" / ".." / "file")) == tmp_path / "file"


@pytest.mark.parametrize(
    "raw",
    [None, "", "relative/file", "/", "//", "bad\x00path"],
)
def test_original_path_rejects_unusable_values(raw: str | None) -> None:
    assert original_path(raw) is None


def test_display_path_escapes_control_characters() -> None:
    assert display_path("a\nb\x00c") == "a\\x0ab\\x00c"


def test_trash_scanner_lists_a_gio_directory(tmp_path: Path) -> None:
    (tmp_path / "folder").mkdir()
    executable = tmp_path / "tool"
    executable.write_bytes(b"#!/bin/sh\n")
    executable.chmod(0o755)

    batches: list[Batch] = []
    TrashScanner(uri=tmp_path.as_uri()).scan("trash:", 1, batches.append)

    entries = [
        entry
        for batch in batches
        if batch.phase is Phase.DIRENT
        for entry in batch.entries
    ]
    by_name = {entry.name: entry for entry in entries}
    assert set(by_name) == {"folder", "tool"}
    assert by_name["folder"].kind is Kind.DIR
    assert by_name["tool"].kind is Kind.FILE
    assert by_name["tool"].size == 10
    assert by_name["tool"].origin is None
    # The trash is read-only: even an executable keeps no run marker.
    assert not by_name["tool"].is_executable
    assert any(batch.phase is Phase.STATS for batch in batches)


def test_trash_scanner_reports_a_missing_location(tmp_path: Path) -> None:
    scanner = TrashScanner(uri=(tmp_path / "missing").as_uri())
    with pytest.raises(ScanError):
        scanner.scan("trash:", 1, lambda _batch: None)


def test_has_trash_items_sees_a_child(tmp_path: Path) -> None:
    (tmp_path / "deleted.txt").write_text("x")

    assert has_trash_items(tmp_path.as_uri())


def test_has_trash_items_is_false_for_an_empty_root(tmp_path: Path) -> None:
    assert not has_trash_items(tmp_path.as_uri())


def test_has_trash_items_reports_a_missing_root(tmp_path: Path) -> None:
    with pytest.raises(ScanError):
        has_trash_items((tmp_path / "missing").as_uri())


def test_deletion_time_uses_trash_metadata() -> None:
    info = Gio.FileInfo()
    info.set_attribute_string("trash::deletion-date", "2026-12-07T10:30:00")
    assert _deletion_time(info) == datetime(2026, 12, 7, 10, 30).timestamp()


def test_restore_moves_a_file_and_recreates_the_parent(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("payload")
    destination = tmp_path / "restored" / "nested" / "source.txt"
    target = RestoreTarget(source.as_uri(), "source.txt", str(destination))

    result = restore_target(target)

    assert result.outcome is RestoreOutcome.RESTORED
    assert not source.exists()
    assert destination.read_text() == "payload"


def test_restore_moves_a_directory(tmp_path: Path) -> None:
    source = tmp_path / "folder"
    source.mkdir()
    (source / "inside").write_text("x")
    destination = tmp_path / "restored" / "folder"
    target = RestoreTarget(source.as_uri(), "folder", str(destination), is_dir=True)

    result = restore_target(target)

    assert result.outcome is RestoreOutcome.RESTORED
    assert (destination / "inside").read_text() == "x"


def test_restore_never_overwrites_an_existing_path(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("new")
    destination = tmp_path / "destination.txt"
    destination.write_text("old")
    target = RestoreTarget(source.as_uri(), "source.txt", str(destination))

    result = restore_target(target)

    assert result.outcome is RestoreOutcome.EXISTS
    assert source.read_text() == "new"
    assert destination.read_text() == "old"


def test_restore_does_not_replace_a_broken_symlink(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("new")
    destination = tmp_path / "broken-link"
    destination.symlink_to(tmp_path / "missing")
    target = RestoreTarget(source.as_uri(), "source.txt", str(destination))

    result = restore_target(target)

    assert result.outcome is RestoreOutcome.EXISTS
    assert destination.is_symlink()
    assert source.exists()


def test_restore_rejects_an_invalid_origin(tmp_path: Path) -> None:
    source = tmp_path / "source.txt"
    source.write_text("x")
    target = RestoreTarget(source.as_uri(), "source.txt", "relative.txt")

    result = restore_target(target)

    assert result.outcome is RestoreOutcome.INVALID_ORIGIN
    assert source.exists()


def test_restore_targets_continues_after_a_failure(tmp_path: Path) -> None:
    good = tmp_path / "good.txt"
    good.write_text("good")
    blocked = tmp_path / "blocked.txt"
    blocked.write_text("blocked")
    existing = tmp_path / "existing.txt"
    existing.write_text("keep")

    results = restore_targets(
        (
            RestoreTarget(
                good.as_uri(), "good.txt", str(tmp_path / "out" / "good.txt")
            ),
            RestoreTarget(blocked.as_uri(), "blocked.txt", str(existing)),
        )
    )

    assert [result.outcome for result in results] == [
        RestoreOutcome.RESTORED,
        RestoreOutcome.EXISTS,
    ]
    assert existing.read_text() == "keep"


def test_restore_summary_single_outcomes() -> None:
    target = RestoreTarget("trash:///a", "a", "/tmp/a")

    assert restore_summary(()) == "Нечего восстанавливать"
    assert (
        restore_summary((RestoreResult(target, RestoreOutcome.RESTORED),))
        == "Восстановлено: a"
    )
    assert (
        restore_summary((RestoreResult(target, RestoreOutcome.EXISTS),))
        == "Уже существует: a"
    )
    assert (
        restore_summary((RestoreResult(target, RestoreOutcome.INVALID_ORIGIN),))
        == "Некорректный исходный путь: a"
    )
    assert (
        restore_summary((RestoreResult(target, RestoreOutcome.FAILED),))
        == "Не удалось восстановить: a"
    )


def test_restore_summary_bulk_counts() -> None:
    target = RestoreTarget("trash:///a", "a", "/tmp/a")
    restored = RestoreResult(target, RestoreOutcome.RESTORED)
    failed = RestoreResult(target, RestoreOutcome.FAILED)

    assert restore_summary((restored, restored)) == "Восстановлено: 2"
    assert restore_summary((restored, restored, failed)) == "Восстановлено: 2 из 3"
    assert restore_summary((failed, failed)) == "Не удалось восстановить: 2"


def test_restore_title_names_one_item_and_counts_a_set() -> None:
    weird = RestoreTarget("trash:///c", "evil\nline", "/tmp/c")

    assert (
        restore_title((RestoreTarget("trash:///a", "a.txt", "/tmp/a"),))
        == "Восстановление a.txt"
    )
    assert restore_title((weird,)) == "Восстановление evil\\x0aline"
    assert (
        restore_title(
            (
                weird,
                RestoreTarget("trash:///b", "b", "/tmp/b"),
                RestoreTarget("trash:///c", "c", "/tmp/c"),
            )
        )
        == "Восстановление: 3 объекта"
    )
