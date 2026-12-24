"""The journal's event model and the in-memory ring the UI renders.

The journal is a user-facing feed of meaningful events and errors, not a copy
of the developer log: the message is short and Russian, the detail is the
technical reason. Persistence is a store behind :class:`JournalStore`, so the
model works the same with a file or with memory only.

Events may be recorded from worker threads (a failed background operation), so
the ring is lock-protected and subscribers are notified outside the lock. A
subscriber that needs GTK must schedule its work on the main loop itself.
"""

from __future__ import annotations

import logging
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from ..i18n import _
from ..text import one_line

_LOG = logging.getLogger("volna.journal")


class Level(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class Event:
    """One journal record: what happened, when and how serious it is."""

    time: datetime
    level: Level
    source: str
    message: str
    detail: str = ""
    session: str = ""


class JournalStore(Protocol):
    """Persistence behind the journal; every method degrades instead of raising."""

    def load(self) -> tuple[Event, ...]:
        """Events already on disk, oldest first; an unreadable store is empty."""
        ...

    def append(self, event: Event) -> str | None:
        """Persist one event; ``None`` on success, otherwise the reason."""
        ...

    def clear(self) -> str | None:
        """Remove every stored event; ``None`` on success, otherwise the reason."""
        ...


class Journal:
    """A bounded event feed shared by the window, its tabs and the app."""

    def __init__(
        self,
        store: JournalStore,
        *,
        session: str | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._session = session or secrets.token_hex(4)
        self._clock = clock or datetime.now
        self._events: list[Event] = list(store.load())
        self._lock = threading.Lock()
        self._subscribers: list[Callable[[], None]] = []
        # A full disk or a read-only state directory must not turn every event
        # into a warning: one entry per session explains the degraded mode.
        self._persist_warned = False

    @property
    def session(self) -> str:
        return self._session

    def events(self) -> tuple[Event, ...]:
        """Every event, oldest first: loaded history followed by this session."""
        with self._lock:
            return tuple(self._events)

    def subscribe(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` after a record or a clear; it may run off the UI thread."""
        with self._lock:
            self._subscribers.append(callback)

    def record(
        self,
        level: Level,
        source: str,
        message: str,
        detail: str = "",
    ) -> Event:
        """Append one event and persist it, best effort."""
        event = Event(
            time=self._now(),
            level=Level(level),
            source=source,
            message=one_line(message),
            # The detail is the technical reason: a traceback keeps its line
            # breaks for the tooltip and the copied text. JSON escapes them in
            # the file, so one event still occupies one line there.
            detail=detail,
            session=self._session,
        )
        self._append(event, persist=True)
        return event

    def clear(self) -> bool:
        """Delete the stored events and the feed; ``False`` keeps both intact."""
        error = self._store.clear()
        if error is not None:
            _LOG.warning("cannot clear the journal: %s", error)
            return False

        with self._lock:
            self._events.clear()
        self._notify()
        # The marker explains why the tab is empty on the next open; a clear
        # that cannot be persisted still leaves the in-memory line visible.
        self.record(Level.INFO, "journal", _("Journal cleared"))
        return True

    def _now(self) -> datetime:
        now = self._clock()
        return now.astimezone() if now.tzinfo is None else now

    def _append(self, event: Event, *, persist: bool) -> None:
        with self._lock:
            self._events.append(event)

        error = self._store.append(event) if persist else None
        if error is not None and not self._persist_warned:
            self._persist_warned = True
            with self._lock:
                self._events.append(
                    Event(
                        time=self._now(),
                        level=Level.WARNING,
                        source="journal",
                        message=_("The journal is not saved to disk"),
                        detail=error,
                        session=self._session,
                    )
                )

        self._notify()

    def _notify(self) -> None:
        with self._lock:
            subscribers = tuple(self._subscribers)

        for callback in subscribers:
            try:
                callback()
            except Exception:  # noqa: BLE001 — a broken subscriber is not the journal
                _LOG.exception("journal subscriber failed")
