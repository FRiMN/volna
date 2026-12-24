"""Session operations shown in the bottom panel's «Операции» tab.

An operation is one action the user asked for that outlives the click: it has
a title, a progress measured in work items, and a state. The book is session
state — completed rows stay until the user clears them, and nothing here
touches the disk. Deletion is the first producer; copy and move will add
operations through the same methods.

The model is not thread-safe by itself. Workers report through
``GLib.idle_add`` so every mutation and every listener runs on the main loop;
that is also why a listener may rebuild a row without taking a lock.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from ..i18n import _


class OperationState(Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


_FINISHED = frozenset(
    {
        OperationState.DONE,
        OperationState.PARTIAL,
        OperationState.FAILED,
        OperationState.CANCELLED,
    }
)


@dataclass(slots=True)
class Operation:
    """One row of the panel: what runs, how far it got and how it ended.

    ``total`` and ``done`` are work items (deleted objects, later copied
    entries), not bytes: a progress bar needs a denominator the operation can
    report without reading the whole tree first. ``total == 0`` means the work
    has no measurable items — a mount waits for udisks — and the row shows «—»
    instead of a percentage. ``status`` is the row's last column and therefore
    a user-facing phrase, not an enum name. ``cancel`` is the operation's own
    stop hook when it has one (a mount is cancellable, a trash move is not);
    the panel shows the ✕ only for those.
    """

    id: int
    glyph: str
    title: str
    total: int
    state: OperationState = OperationState.QUEUED
    done: int = 0
    status: str = _("Queued")
    rate: str = ""
    detail: str = ""
    cancel: Callable[[], None] | None = None

    @property
    def finished(self) -> bool:
        return self.state in _FINISHED

    @property
    def fraction(self) -> float:
        if self.state is OperationState.DONE:
            return 1.0
        if self.state is OperationState.QUEUED or self.total <= 0:
            return 0.0
        return min(1.0, self.done / self.total)

    @property
    def percent_text(self) -> str:
        if self.state is OperationState.DONE:
            return "100 %"
        if self.total <= 0:
            return "—"
        return f"{round(self.fraction * 100)} %"


class OperationBook:
    """The session's operations, newest first.

    Listeners receive ``("added" | "changed" | "cleared", operation | None)``.
    The panel keys rows by ``operation.id`` and updates them in place, so a
    progress tick does not rebuild the list.
    """

    def __init__(self) -> None:
        self._operations: list[Operation] = []
        self._listeners: list[Callable[[str, Operation | None], None]] = []
        self._next_id = 1

    def subscribe(self, listener: Callable[[str, Operation | None], None]) -> None:
        self._listeners.append(listener)

    def operations(self) -> tuple[Operation, ...]:
        return tuple(self._operations)

    @property
    def has_finished(self) -> bool:
        return any(operation.finished for operation in self._operations)

    def add(
        self,
        glyph: str,
        title: str,
        *,
        total: int,
        rate: str = "",
        detail: str = "",
        cancel: Callable[[], None] | None = None,
    ) -> Operation:
        operation = Operation(
            id=self._next_id,
            glyph=glyph,
            title=title,
            total=max(0, total),
            rate=rate,
            detail=detail,
            cancel=cancel,
        )
        self._next_id += 1
        self._operations.insert(0, operation)
        self._notify("added", operation)
        return operation

    def start(self, operation_id: int) -> None:
        operation = self._find(operation_id)
        if operation is None or operation.state is not OperationState.QUEUED:
            return

        operation.state = OperationState.RUNNING
        operation.status = _("In progress")
        self._notify("changed", operation)

    def status(self, operation_id: int, status: str) -> None:
        """Change the phrase of a running operation («Ожидание ответа» …)."""
        operation = self._find(operation_id)
        if operation is None or operation.state is not OperationState.RUNNING:
            return

        operation.status = status
        self._notify("changed", operation)

    def progress(self, operation_id: int, done: int) -> None:
        operation = self._find(operation_id)
        if operation is None or operation.state is not OperationState.RUNNING:
            return

        operation.done = min(max(0, done), operation.total)
        self._notify("changed", operation)

    def finish(
        self,
        operation_id: int,
        state: OperationState,
        *,
        status: str,
        detail: str = "",
    ) -> None:
        operation = self._find(operation_id)
        if operation is None or operation.finished:
            return

        if state not in _FINISHED:
            raise ValueError("finish needs a terminal state")
        operation.state = state
        operation.status = status
        operation.detail = detail
        if state is OperationState.DONE:
            operation.done = operation.total
        self._notify("changed", operation)

    def clear_finished(self) -> None:
        remaining = [
            operation for operation in self._operations if not operation.finished
        ]
        if len(remaining) == len(self._operations):
            return

        self._operations = remaining
        self._notify("cleared", None)

    def _find(self, operation_id: int) -> Operation | None:
        for operation in self._operations:
            if operation.id == operation_id:
                return operation
        return None

    def _notify(self, kind: str, operation: Operation | None) -> None:
        for listener in tuple(self._listeners):
            listener(kind, operation)
