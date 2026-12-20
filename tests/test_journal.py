"""The journal model and its JSONL store: persistence, rotation, degradation."""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from volna.journal import (
    Event,
    Journal,
    JournalPaths,
    JsonlJournalStore,
    Level,
    MemoryJournalStore,
    create_journal_store,
)

FIXED = datetime(2026, 12, 7, 15, 21, 7, 412000, tzinfo=timezone(timedelta(hours=7)))


def clock() -> datetime:
    return FIXED


def _paths(tmp_path: Path) -> JournalPaths:
    directory = tmp_path / "state" / "volna"
    return JournalPaths(
        directory=directory,
        file=directory / "journal.jsonl",
        backup=directory / "journal.jsonl.1",
    )


def _journal(
    tmp_path: Path, *, limit: int | None = None
) -> tuple[Journal, JournalPaths]:
    paths = _paths(tmp_path)
    store = (
        JsonlJournalStore(paths)
        if limit is None
        else JsonlJournalStore(paths, limit=limit)
    )
    return Journal(store, clock=clock), paths


def test_paths_prefer_xdg_state_home() -> None:
    paths = JournalPaths.default({"XDG_STATE_HOME": "/state", "HOME": "/home/nik"})

    assert paths is not None
    assert paths.file == Path("/state/volna/journal.jsonl")
    assert paths.backup == Path("/state/volna/journal.jsonl.1")


def test_paths_fall_back_to_local_state() -> None:
    paths = JournalPaths.default({"HOME": "/home/nik"})

    assert paths is not None
    assert paths.file == Path("/home/nik/.local/state/volna/journal.jsonl")


def test_paths_need_a_home() -> None:
    assert JournalPaths.default({}) is None


def test_a_session_without_state_uses_memory() -> None:
    assert isinstance(create_journal_store({}), MemoryJournalStore)


def test_round_trip_keeps_every_field(tmp_path: Path) -> None:
    journal, paths = _journal(tmp_path)
    journal.record(Level.ERROR, "launch", "Не удалось открыть report.pdf", "boom")
    journal.record(Level.INFO, "trash", "Восстановлено: 2")

    reloaded = Journal(JsonlJournalStore(paths), clock=clock).events()

    assert [event.level for event in reloaded] == [Level.ERROR, Level.INFO]
    assert reloaded[0].time == FIXED
    assert reloaded[0].source == "launch"
    assert reloaded[0].message == "Не удалось открыть report.pdf"
    assert reloaded[0].detail == "boom"
    assert reloaded[0].session == journal.session
    assert reloaded[1].message == "Восстановлено: 2"


def test_the_store_creates_a_private_file(tmp_path: Path) -> None:
    journal, paths = _journal(tmp_path)
    journal.record(Level.INFO, "app", "Волна запущена")

    assert stat.S_IMODE(paths.file.stat().st_mode) == 0o600
    assert stat.S_IMODE(paths.directory.stat().st_mode) == 0o700


def test_rotation_replaces_the_backup_and_bounds_history(tmp_path: Path) -> None:
    journal, paths = _journal(tmp_path, limit=10)
    for index in range(12):
        journal.record(Level.INFO, "app", f"Событие {index}")

    assert paths.backup.exists()
    # Every append rotates at this limit: the backup is replaced, not appended
    # to, so the history stays bounded; the current file holds the newest line.
    messages = [event.message for event in Journal(JsonlJournalStore(paths)).events()]
    assert messages == ["Событие 10", "Событие 11"]


def test_clear_removes_both_files(tmp_path: Path) -> None:
    journal, paths = _journal(tmp_path, limit=200)
    for index in range(6):
        journal.record(Level.INFO, "app", f"Событие {index}")
    assert paths.backup.exists()

    assert journal.clear() is True

    assert not paths.backup.exists()
    assert [event.message for event in journal.events()] == ["Журнал очищен"]
    # The marker is the only record left on disk, too.
    assert [event.message for event in Journal(JsonlJournalStore(paths)).events()] == [
        "Журнал очищен"
    ]


def test_malformed_lines_are_skipped(tmp_path: Path) -> None:
    journal, paths = _journal(tmp_path)
    journal.record(Level.INFO, "app", "живое событие")
    paths.file.write_text(
        "{not json\n"
        + paths.file.read_text(encoding="utf-8")
        + '{"v":1,"ts":"2026-12-07T15:21:07.412+07:00","level":"info"}\n',
        encoding="utf-8",
    )

    events = Journal(JsonlJournalStore(paths)).events()

    assert [event.message for event in events] == ["живое событие"]


def test_a_foreign_schema_version_is_ignored(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    paths.file.write_text(
        json.dumps(
            {
                "v": 99,
                "ts": "2026-12-07T15:21:07.412+07:00",
                "level": "info",
                "source": "app",
                "message": "из будущего",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    assert Journal(JsonlJournalStore(paths)).events() == ()


def test_a_fifo_journal_file_is_not_read(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    os.mkfifo(paths.file)

    assert Journal(JsonlJournalStore(paths)).events() == ()


def test_a_huge_journal_file_is_not_parsed(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    paths.file.write_bytes(b"x" * (2 * 1024 * 1024 + 1))

    assert Journal(JsonlJournalStore(paths)).events() == ()


def test_control_characters_do_not_forge_a_line(tmp_path: Path) -> None:
    journal, paths = _journal(tmp_path)
    journal.record(Level.WARNING, "launch", "имя\nс новой строки\x00", "деталь\r\n")

    lines = paths.file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1

    event = Journal(JsonlJournalStore(paths)).events()[0]
    assert "\\x0a" in event.message
    assert "\\x00" in event.message
    # The detail is a tooltip/traceback field: line breaks stay readable, and
    # JSON still keeps the record on one line in the file.
    assert "\r\n" in event.detail


def test_a_read_only_state_directory_degrades_to_memory(tmp_path: Path) -> None:
    if os.getuid() == 0:
        pytest.skip("root ignores directory permissions")

    journal, paths = _journal(tmp_path)
    paths.directory.mkdir(parents=True)
    paths.directory.chmod(0o500)
    try:
        event = journal.record(Level.ERROR, "launch", "Не удалось открыть файл")

        assert event.message == "Не удалось открыть файл"
        messages = [item.message for item in journal.events()]
        assert messages == ["Не удалось открыть файл", "Журнал не сохраняется на диск"]

        journal.record(Level.INFO, "app", "ещё событие")
        assert [item.message for item in journal.events()].count(
            "Журнал не сохраняется на диск"
        ) == 1
    finally:
        paths.directory.chmod(0o700)


class _FailingStore:
    def __init__(self) -> None:
        self.appends = 0
        self.events: list[Event] = []

    def load(self) -> tuple[Event, ...]:
        return ()

    def append(self, event: Event) -> str | None:
        self.appends += 1
        return "read-only"

    def clear(self) -> str | None:
        return "read-only"


def test_a_failed_clear_keeps_the_events() -> None:
    journal = Journal(_FailingStore(), clock=clock)
    journal.record(Level.INFO, "app", "событие")
    before = journal.events()

    assert journal.clear() is False

    assert journal.events()[: len(before)] == before
    assert all(event.message != "Журнал очищен" for event in journal.events())


def test_subscribers_are_notified_after_a_record_and_a_clear() -> None:
    journal = Journal(MemoryJournalStore(), clock=clock)
    calls: list[int] = []
    journal.subscribe(lambda: calls.append(len(journal.events())))

    journal.record(Level.INFO, "app", "раз")
    journal.clear()

    assert calls == [1, 0, 1]


def test_loaded_history_precedes_the_current_session(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    old = Event(
        time=FIXED,
        level=Level.INFO,
        source="app",
        message="прошлый сеанс",
        session="aaaa1111",
    )
    JsonlJournalStore(paths).append(old)

    journal = Journal(JsonlJournalStore(paths), session="bbbb2222", clock=clock)
    journal.record(Level.INFO, "app", "текущий сеанс")

    assert [event.session for event in journal.events()] == ["aaaa1111", "bbbb2222"]


def test_preview_events_have_a_user_facing_source_label() -> None:
    from volna.journal import source_label

    assert source_label("preview") == "Превью"
