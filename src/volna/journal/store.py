"""JSONL persistence for the journal.

One event per line, one line per event: the file can be read with ``tail`` and
survives a crash mid-write. A malformed or truncated line is skipped on load
instead of losing the rest. Rotation keeps the size predictable: the current
file plus one backup, the backup holding the older events.

Every failure is reported as a string instead of an exception: the journal is a
diagnostic aid, so a full disk or a read-only state directory must not take the
file manager down with it (AGENTS R-RECOVER).
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ..smallfile import read_small_text
from ..text import one_line
from .model import Event, JournalStore, Level

_LOG = logging.getLogger("volna.journal")

#: Rotate before the file grows past this size; two files bound the history.
FILE_LIMIT = 1024 * 1024
#: Read cap for one journal file: the rotated backup plus a slightly larger
#: record in flight, never an arbitrary huge foreign file.
MAX_READ_BYTES = 2 * FILE_LIMIT
_SCHEMA = 1


@dataclass(frozen=True, slots=True)
class JournalPaths:
    """Where the journal lives in the XDG state directory."""

    directory: Path
    file: Path
    backup: Path

    @classmethod
    def default(cls, environ: Mapping[str, str] | None = None) -> JournalPaths | None:
        """Resolve XDG state paths; ``None`` when neither base nor home exists."""
        env = os.environ if environ is None else environ
        base = env.get("XDG_STATE_HOME")
        if base:
            directory = Path(base) / "volna"
        else:
            home = env.get("HOME")
            if not home:
                return None
            directory = Path(home) / ".local" / "state" / "volna"

        return cls(
            directory=directory,
            file=directory / "journal.jsonl",
            backup=directory / "journal.jsonl.1",
        )


def event_to_mapping(event: Event) -> dict[str, object]:
    """The stored form of one event; ``v`` lets a later format be recognised."""
    data: dict[str, object] = {
        "v": _SCHEMA,
        "ts": event.time.isoformat(timespec="milliseconds"),
        "level": event.level.value,
        "source": event.source,
        "message": event.message,
        "session": event.session,
    }
    if event.detail:
        data["detail"] = event.detail
    return data


def event_from_mapping(raw: object) -> Event | None:
    """Parse one stored event; ``None`` for a foreign or malformed line."""
    if not isinstance(raw, dict):
        return None
    if raw.get("v", _SCHEMA) != _SCHEMA:
        return None

    stamp = raw.get("ts")
    level = raw.get("level")
    source = raw.get("source")
    message = raw.get("message")
    if (
        not isinstance(stamp, str)
        or not isinstance(level, str)
        or not isinstance(source, str)
        or not isinstance(message, str)
    ):
        return None

    try:
        when = datetime.fromisoformat(stamp)
        parsed_level = Level(level)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.astimezone()

    detail = raw.get("detail")
    session = raw.get("session")
    return Event(
        time=when,
        level=parsed_level,
        source=one_line(source),
        message=one_line(message),
        detail=detail if isinstance(detail, str) else "",
        session=one_line(session) if isinstance(session, str) else "",
    )


class MemoryJournalStore:
    """Store for tests and for a session without a writable state directory."""

    def __init__(self, events: Iterable[Event] = ()) -> None:
        self._events = list(events)

    def load(self) -> tuple[Event, ...]:
        return tuple(self._events)

    def append(self, event: Event) -> str | None:
        self._events.append(event)
        return None

    def clear(self) -> str | None:
        self._events.clear()
        return None


class JsonlJournalStore:
    """Append-only JSONL file with one rotated backup."""

    def __init__(self, paths: JournalPaths, *, limit: int = FILE_LIMIT) -> None:
        self._paths = paths
        self._limit = limit

    def load(self) -> tuple[Event, ...]:
        events: list[Event] = []
        # The backup holds the older half; the order is oldest first.
        for path in (self._paths.backup, self._paths.file):
            events.extend(self._read(path))
        return tuple(events)

    def append(self, event: Event) -> str | None:
        payload = (
            json.dumps(
                event_to_mapping(event), ensure_ascii=False, separators=(",", ":")
            )
            + "\n"
        ).encode("utf-8")

        try:
            self._paths.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            self._rotate(len(payload))
            descriptor = os.open(
                self._paths.file,
                os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                0o600,
            )
            with os.fdopen(descriptor, "ab") as handle:
                handle.write(payload)
        except OSError as exc:
            return str(exc)
        return None

    def clear(self) -> str | None:
        for path in (self._paths.backup, self._paths.file):
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                return str(exc)
        return None

    def _read(self, path: Path) -> list[Event]:
        text, problem = read_small_text(path, MAX_READ_BYTES, errors="replace")
        if problem == "missing":
            return []
        if problem is not None:
            _LOG.warning("cannot read the journal %s: %s", path, problem)
            return []
        assert text is not None

        events: list[Event] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                # A crash may leave a half-written last line; the rest is fine.
                continue
            event = event_from_mapping(raw)
            if event is not None:
                events.append(event)
        return events

    def _rotate(self, incoming: int) -> None:
        try:
            size = self._paths.file.stat().st_size
        except FileNotFoundError:
            return
        except OSError as exc:
            _LOG.warning("cannot size the journal %s: %s", self._paths.file, exc)
            return

        if size + incoming <= self._limit:
            return

        try:
            os.replace(self._paths.file, self._paths.backup)
        except OSError as exc:
            # Keep the event even when the old file cannot be moved aside: the
            # size cap is secondary to not losing the record.
            _LOG.warning("cannot rotate the journal %s: %s", self._paths.file, exc)


def create_journal_store(
    environ: Mapping[str, str] | None = None,
) -> JournalStore:
    """A file store in the XDG state directory, or memory when there is none."""
    paths = JournalPaths.default(environ)
    if paths is None:
        _LOG.warning("no state directory for the journal; it lives in memory")
        return MemoryJournalStore()
    return JsonlJournalStore(paths)
