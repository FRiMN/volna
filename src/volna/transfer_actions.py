"""Listing copy and move: an in-app clipboard and a queue of «Операции» rows.

``Ctrl+C`` / ``Ctrl+X`` (or the row menu) put a set of paths into a clipboard
that belongs to the session; ``Ctrl+V`` (or the main menu) pastes it into the
active tab's directory. Nothing goes to the system clipboard: another program
cannot hand the window a path it never checked, and the window gives none out
(design/decisions/files/copy-move.md).

A paste becomes one row of «Операции»; one transfer runs at a time and the next
one waits its turn (R-BACKPRESSURE). The row's ✕ stops the transfer between two
objects or portions: finished objects stay, a half-written file is removed.

What stays in the window is the tab policy: which listings forget moved entries
and which ones re-read quietly. The module reports through :class:`TransferHost`.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GLib  # noqa: E402

from .files.transfer import (  # noqa: E402
    TransferKind,
    TransferOutcome,
    TransferResult,
    TransferTarget,
    transfer_summary,
    transfer_target,
    transfer_title,
)
from .journal import Journal, Level  # noqa: E402
from .operations import OperationBook, OperationState  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .text import one_line  # noqa: E402
from .transfer_dnd import DragSession  # noqa: E402
from .trash import is_trash_location  # noqa: E402
from .views.item import ListingItem  # noqa: E402

_LOG = logging.getLogger("volna.transfer_actions")

Transferer = Callable[..., TransferResult]


@dataclass(slots=True)
class Clipboard:
    """What ``Ctrl+C`` / ``Ctrl+X`` took: the kind, the source and the paths."""

    kind: TransferKind
    source: Path
    targets: tuple[TransferTarget, ...]


@dataclass(slots=True)
class _Request:
    operation_id: int
    kind: TransferKind
    targets: tuple[TransferTarget, ...]
    source: Path
    destination: Path
    cancellable: Gio.Cancellable


class TransferHost(Protocol):
    """What listing transfers need from the window that owns them."""

    @property
    def closing(self) -> bool:
        """True once the window has started to close; no UI updates then."""
        ...

    def update_status(self) -> None:
        """Refresh the status bar after the operation's row changed."""
        ...

    def active_tab(self) -> DirectoryTab | None:
        """The tab the user is looking at; its directory receives a paste."""
        ...

    def tabs(self) -> Sequence[DirectoryTab]:
        """Every open tab; a finished transfer refreshes the affected ones."""
        ...


class TransferActions:
    """Run copies and moves as queued operations, one at a time."""

    def __init__(
        self,
        host: TransferHost,
        *,
        operations: OperationBook,
        journal: Journal,
        transferer: Transferer = transfer_target,
    ) -> None:
        self._host = host
        self._operations = operations
        self._journal = journal
        self._transferer = transferer
        self._queue: deque[_Request] = deque()
        self._running = False
        self._note: str | None = None
        self._clipboard: Clipboard | None = None
        # The drag that runs in this window; a drop zone reports into it.
        self.session = DragSession(self._dropped)

    @property
    def clipboard(self) -> Clipboard | None:
        return self._clipboard

    @clipboard.setter
    def clipboard(self, board: Clipboard | None) -> None:
        self._clipboard = board
        self._paint_cut()

    def _paint_cut(self) -> None:
        """Dim what a cut holds, in the tab that shows its source directory."""
        board = self._clipboard
        cut = (
            frozenset(os.fspath(target.path) for target in board.targets)
            if board is not None and board.kind is TransferKind.MOVE
            else frozenset()
        )
        for tab in self._host.tabs():
            tab.show_cut(
                cut if board is not None and tab.path == board.source else frozenset()
            )

    @property
    def busy(self) -> bool:
        """A transfer is running; the status bar shows its own text."""
        return self._running

    @property
    def can_paste(self) -> bool:
        return self.clipboard is not None

    def take_note(self) -> str | None:
        """The finished job's summary, once: the status bar shows it as a note."""
        note = self._note
        self._note = None
        return note

    def copy(self, items: Sequence[ListingItem]) -> None:
        self._take(TransferKind.COPY, items)

    def cut(self, items: Sequence[ListingItem]) -> None:
        self._take(TransferKind.MOVE, items)

    def paste(self) -> None:
        """Queue the clipboard's set into the active tab's directory."""
        board = self.clipboard
        tab = self._host.active_tab()
        if board is None or tab is None or self._host.closing:
            return
        if is_trash_location(tab.path) or is_trash_location(board.source):
            # The trash has its own operations; a paste there would bypass them.
            return

        self.start(board.kind, board.targets, board.source, tab.path)

    def start(
        self,
        kind: TransferKind,
        targets: Sequence[TransferTarget],
        source: Path,
        destination: Path,
    ) -> None:
        """Queue one transfer as an operation; a second one waits its turn."""
        if self._host.closing or not targets:
            return

        queued = tuple(targets)
        cancellable = Gio.Cancellable()
        operation = self._operations.add(
            "file" if kind is TransferKind.COPY else "fwd",
            transfer_title(kind, queued),
            total=self._measure(queued),
            detail=os.fspath(destination),
            cancel=cancellable.cancel,
        )
        self._queue.append(
            _Request(operation.id, kind, queued, source, destination, cancellable)
        )
        self._pump()

    def close(self) -> None:
        """Stop what runs and what waits; the window is going away."""
        for request in self._queue:
            request.cancellable.cancel()

    def _dropped(self, destination: Path, copy: bool) -> None:
        """A drop zone accepted the running drag: queue it like a paste.

        A plain drag moves and Ctrl copies; a drop does not touch the
        clipboard, which belongs to Ctrl+C / Ctrl+X.
        """
        payload = self.session.payload
        if payload is None or self._host.closing:
            return

        kind = TransferKind.COPY if copy else TransferKind.MOVE
        self.start(kind, payload.targets, payload.source, destination)

    def _take(self, kind: TransferKind, items: Sequence[ListingItem]) -> None:
        tab = self._host.active_tab()
        if tab is None or not items or is_trash_location(tab.path):
            return

        targets = tuple(
            TransferTarget(Path(item.path), item.name, item.is_dir) for item in items
        )
        # A stale row must not put a path outside the listed directory in.
        if any(target.path.parent != tab.path for target in targets):
            return

        self.clipboard = Clipboard(kind, tab.path, targets)

    @staticmethod
    def _measure(targets: Sequence[TransferTarget]) -> int:
        """Objects for a set; bytes for one regular file, so the bar moves."""
        if len(targets) == 1 and not targets[0].is_dir:
            try:
                info = os.lstat(targets[0].path)
            except OSError:
                return 1
            if os.path.isfile(targets[0].path) and not os.path.islink(targets[0].path):
                return max(info.st_size, 1)

        return len(targets)

    def _pump(self) -> None:
        if self._running or self._host.closing or not self._queue:
            return

        request = self._queue.popleft()
        self._running = True
        self._operations.start(request.operation_id)
        self._host.update_status()
        threading.Thread(
            target=self._run,
            args=(request,),
            name="volna-transfer",
            daemon=True,
        ).start()

    def _run(self, request: _Request) -> None:
        results: list[TransferResult] = []
        bytes_mode = len(request.targets) == 1 and not request.targets[0].is_dir
        for index, target in enumerate(request.targets, start=1):
            if request.cancellable.is_cancelled():
                results.append(TransferResult(target, TransferOutcome.CANCELLED))
                continue

            try:
                result = self._transferer(
                    request.kind,
                    target,
                    request.source,
                    request.destination,
                    request.cancellable,
                    self._byte_progress(request) if bytes_mode else None,
                )
            except Exception as exc:  # noqa: BLE001 — one object, not the batch
                _LOG.exception("transfer failed")
                result = TransferResult(target, TransferOutcome.FAILED, str(exc))

            results.append(result)
            if not bytes_mode:
                GLib.idle_add(self._on_progress, request.operation_id, index)

        GLib.idle_add(self._on_done, request, tuple(results))

    def _byte_progress(self, request: _Request) -> Callable[[int, int], None]:
        def report(done: int, _total: int) -> None:
            GLib.idle_add(self._on_progress, request.operation_id, done)

        return report

    def _on_progress(self, operation_id: int, done: int) -> bool:
        if not self._host.closing:
            self._operations.progress(operation_id, done)
        return False

    def _on_done(self, request: _Request, results: Sequence[TransferResult]) -> bool:
        if self._host.closing:
            return False

        self._running = False
        moved = request.kind is TransferKind.MOVE
        done = [result for result in results if result.done]
        failures = [result for result in results if not result.done]
        cancelled = bool(failures) and all(
            result.outcome is TransferOutcome.CANCELLED for result in failures
        )

        for tab in self._host.tabs():
            if moved and tab.path == request.source and request.destination != tab.path:
                tab.forget_entries(os.fspath(result.target.path) for result in done)
            if tab.path == request.destination:
                tab.refresh_now()

        board = self.clipboard
        if moved and board is not None and board.targets == request.targets:
            if not failures:
                self.clipboard = None
            else:
                # Failed objects stay for a retry; finished ones are gone.
                kept = tuple(result.target for result in failures)
                self.clipboard = Clipboard(board.kind, board.source, kept)

        note = transfer_summary(request.kind, results)
        if not failures:
            level = Level.INFO
        elif done:
            level = Level.WARNING
        else:
            level = Level.WARNING if cancelled else Level.ERROR
        detail = failures[0].error or "" if len(results) == 1 and failures else ""
        self._journal.record(level, "files", note, detail)
        if len(results) > 1:
            for result in failures:
                if result.outcome is TransferOutcome.CANCELLED:
                    continue
                self._journal.record(
                    Level.ERROR,
                    "files",
                    f"Не удалось: {one_line(result.target.name)}",
                    result.error or "",
                )

        self._finish(request.operation_id, results, cancelled)
        self._note = note
        self._pump()
        self._host.update_status()
        return False

    def _finish(
        self,
        operation_id: int,
        results: Sequence[TransferResult],
        cancelled: bool,
    ) -> None:
        failures = [result for result in results if not result.done]
        if cancelled:
            state, status = OperationState.CANCELLED, "Отменено"
        elif not failures:
            state, status = OperationState.DONE, "Готово"
        elif len(failures) < len(results):
            state, status = OperationState.PARTIAL, "Частично"
        else:
            state, status = OperationState.FAILED, "Не удалось"

        detail = "\n".join(
            f"{result.target.name}: {result.error}"
            for result in failures
            if result.error
        )
        self._operations.finish(operation_id, state, status=status, detail=detail)
