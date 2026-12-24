"""Listing copy and move: the system clipboard and a queue of «Операции» rows.

``Ctrl+C`` / ``Ctrl+X`` (or the row menu) put a set of paths into the system
clipboard with ``text/uri-list``, a text fallback and cut markers; ``Ctrl+V``
(or the main menu) pastes the clipboard's files into the active tab's
directory (design/decisions/files/clipboard-dnd.md). A paste becomes one row
of «Операции»; one transfer runs at a time and the next one waits its turn
(R-BACKPRESSURE). The row's ✕ stops the transfer between two objects or
portions: finished objects stay, a half-written file is removed.

What stays in the window is the tab policy: which listings forget moved entries
and which ones re-read quietly. The module reports through :class:`TransferHost`.
"""

from __future__ import annotations

import logging
import os
import stat
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import gi

from .i18n import _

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
from .transfer_clipboard import ClipboardRead, SystemClipboard  # noqa: E402
from .transfer_dnd import DragSession, DropRequest  # noqa: E402
from .trash import is_trash_location  # noqa: E402
from .views.item import ListingItem  # noqa: E402

_LOG = logging.getLogger("volna.transfer_actions")

Transferer = Callable[..., TransferResult]


@dataclass(frozen=True, slots=True)
class TransferEntry:
    """One object and the directory that vouched for it (listing or its parent)."""

    target: TransferTarget
    source: Path


@dataclass(slots=True)
class Clipboard:
    """The current file clipboard: the kind and the entries it holds."""

    kind: TransferKind
    entries: tuple[TransferEntry, ...]


@dataclass(slots=True)
class _Request:
    operation_id: int
    kind: TransferKind
    entries: tuple[TransferEntry, ...]
    destination: Path
    cancellable: Gio.Cancellable
    from_clipboard: bool = False
    clipboard_generation: int | None = None


class TransferHost(Protocol):
    """What listing transfers need from the window that owns them."""

    @property
    def closing(self) -> bool:
        """True once the window has started to close; no UI updates then."""
        ...

    def update_status(self) -> None:
        """Refresh the status bar after the operation's row changed."""
        ...

    def set_paste_enabled(self, enabled: bool) -> None:
        """Enable the «Вставить» action when the clipboard holds files."""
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
        self._system = SystemClipboard()
        self._system.connect_changed(self._on_system_changed)
        # The drag that runs in this window; a drop zone reports into it.
        self.session = DragSession(self._dropped)

    @property
    def clipboard(self) -> Clipboard | None:
        return self._clipboard

    @clipboard.setter
    def clipboard(self, board: Clipboard | None) -> None:
        self._clipboard = board
        self._paint_cut()
        self._host.set_paste_enabled(self.can_paste)

    def _paint_cut(self) -> None:
        """Dim what a cut holds; views mark the entries they show."""
        board = self._clipboard
        cut = (
            frozenset(os.fspath(entry.target.path) for entry in board.entries)
            if board is not None and board.kind is TransferKind.MOVE
            else frozenset()
        )
        for tab in self._host.tabs():
            tab.show_cut(cut)

    @property
    def busy(self) -> bool:
        """A transfer is running; the status bar shows its own text."""
        return self._running

    @property
    def can_paste(self) -> bool:
        return self._system.has_files()

    def sync_paste_state(self) -> None:
        """Reflect the clipboard's current formats after the window is built."""
        self._host.set_paste_enabled(self.can_paste)

    def take_note(self) -> str | None:
        """The finished job's summary, once: the status bar shows it as a note."""
        note = self._note
        self._note = None
        return note

    def copy(self, items: Sequence[ListingItem]) -> None:
        self._take(TransferKind.COPY, items)

    def cut(self, items: Sequence[ListingItem]) -> None:
        self._take(TransferKind.MOVE, items)

    def copy_names(self, items: Sequence[ListingItem]) -> None:
        """Put base names in the clipboard as plain text, not as files."""
        tab = self._host.active_tab()
        if tab is None or not items or is_trash_location(tab.path):
            return

        targets = tuple(
            TransferTarget(Path(item.path), item.name, item.is_dir) for item in items
        )
        if any(target.path.parent != tab.path for target in targets):
            return

        if not self._system.copy_names(target.name for target in targets):
            return
        self.clipboard = None
        self._note = (
            _("Имя скопировано") if len(targets) == 1 else _("Имена скопированы")
        )
        self._host.update_status()

    def copy_text(self, text: str) -> bool:
        """Put plain text in the system clipboard and drop file semantics."""
        if not self._system.copy_text(text):
            return False
        self.clipboard = None
        return True

    def paste(self) -> None:
        """Queue the clipboard's set into the active tab's directory."""
        tab = self._host.active_tab()
        if tab is None or self._host.closing or is_trash_location(tab.path):
            return

        destination = tab.path
        board = self._clipboard
        if board is not None and self._system.is_ours():
            self._enqueue(
                board.kind,
                board.entries,
                destination,
                from_clipboard=True,
                clipboard_generation=self._system.generation,
            )
            return

        self._system.read_files(
            lambda read, generation: self._on_paste_read(read, generation, destination)
        )

    def _on_paste_read(
        self, read: ClipboardRead, generation: int, destination: Path
    ) -> None:
        if self._host.closing:
            return
        if read.error is not None:
            self._journal.record(
                Level.WARNING, "files", _("Буфер обмена не прочитан"), read.error
            )
            return
        self._note_ignored(read.ignored, _("буфер обмена"))
        if not read.paths or is_trash_location(destination):
            return

        self._prepare_external(
            read.paths,
            read.kind,
            destination,
            from_clipboard=True,
            clipboard_generation=generation,
        )

    def start(
        self,
        kind: TransferKind,
        targets: Sequence[TransferTarget],
        source: Path,
        destination: Path,
    ) -> None:
        """Queue one transfer of listing targets; retained for internal callers."""
        entries = tuple(TransferEntry(target, source) for target in targets)
        self._enqueue(
            kind,
            entries,
            destination,
            from_clipboard=False,
            clipboard_generation=None,
        )

    def close(self) -> None:
        """Stop what runs and what waits; the window is going away."""
        for request in self._queue:
            request.cancellable.cancel()
        self._system.close()

    def _dropped(self, request: DropRequest) -> None:
        """A drop zone accepted a drag: queue it like a paste.

        A drop does not touch the clipboard, which belongs to Ctrl+C / Ctrl+X.
        """
        if self._host.closing or not request.paths:
            return
        self._note_ignored(request.ignored, _("перетаскивание"))

        if request.targets and request.source is not None:
            entries = tuple(
                TransferEntry(target, request.source) for target in request.targets
            )
            self._enqueue(
                request.kind,
                entries,
                request.destination,
                from_clipboard=False,
                clipboard_generation=None,
            )
            return

        self._prepare_external(
            request.paths,
            request.kind,
            request.destination,
            from_clipboard=False,
            clipboard_generation=None,
        )

    def _prepare_external(
        self,
        paths: Sequence[Path],
        kind: TransferKind,
        destination: Path,
        *,
        from_clipboard: bool,
        clipboard_generation: int | None,
    ) -> None:
        """Stat foreign paths off the main loop, then queue the transfer."""

        def work() -> None:
            entries = tuple(_entry_for_path(path) for path in paths)
            GLib.idle_add(
                self._enqueue_prepared,
                kind,
                entries,
                destination,
                from_clipboard,
                clipboard_generation,
            )

        threading.Thread(
            target=work,
            name="volna-transfer-prepare",
            daemon=True,
        ).start()

    def _enqueue_prepared(
        self,
        kind: TransferKind,
        entries: tuple[TransferEntry, ...],
        destination: Path,
        from_clipboard: bool,
        clipboard_generation: int | None,
    ) -> bool:
        if not self._host.closing:
            self._enqueue(
                kind,
                entries,
                destination,
                from_clipboard=from_clipboard,
                clipboard_generation=clipboard_generation,
            )
        return False

    def _enqueue(
        self,
        kind: TransferKind,
        entries: tuple[TransferEntry, ...],
        destination: Path,
        *,
        from_clipboard: bool,
        clipboard_generation: int | None,
    ) -> None:
        if self._host.closing or not entries:
            return

        targets = tuple(entry.target for entry in entries)
        cancellable = Gio.Cancellable()
        operation = self._operations.add(
            "file" if kind is TransferKind.COPY else "fwd",
            transfer_title(kind, targets),
            total=self._measure(targets),
            detail=os.fspath(destination),
            cancel=cancellable.cancel,
        )
        self._queue.append(
            _Request(
                operation.id,
                kind,
                entries,
                destination,
                cancellable,
                from_clipboard,
                clipboard_generation,
            )
        )
        self._pump()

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

        if not self._system.copy_files(
            [target.path for target in targets],
            cut=kind is TransferKind.MOVE,
        ):
            return

        self.clipboard = Clipboard(
            kind,
            tuple(TransferEntry(target, tab.path) for target in targets),
        )

    def _on_system_changed(self) -> None:
        if self._host.closing:
            return
        self._clipboard = None
        self._paint_cut()
        self._host.set_paste_enabled(self.can_paste)
        if self.can_paste:
            self._refresh_from_system()

    def _refresh_from_system(self) -> None:
        self._system.read_files(
            lambda read, generation: self._on_system_read(read, generation)
        )

    def _on_system_read(self, read: ClipboardRead, generation: int) -> None:
        if (
            self._host.closing
            or generation != self._system.generation
            or self._clipboard is not None
        ):
            return
        if read.error is not None:
            self._journal.record(
                Level.WARNING, "files", _("Буфер обмена не прочитан"), read.error
            )
            return
        self._note_ignored(read.ignored, _("буфер обмена"))
        if not read.paths:
            return
        self.clipboard = Clipboard(
            read.kind,
            tuple(
                TransferEntry(
                    TransferTarget(path, path.name, False),
                    path.parent,
                )
                for path in read.paths
            ),
        )

    def _note_ignored(self, count: int, where: str) -> None:
        if count:
            self._journal.record(
                Level.WARNING,
                "files",
                _("Пропущено путей: %(count)d") % {"count": count},
                where,
            )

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
        bytes_mode = len(request.entries) == 1 and not request.entries[0].target.is_dir
        for index, entry in enumerate(request.entries, start=1):
            if request.cancellable.is_cancelled():
                results.append(TransferResult(entry.target, TransferOutcome.CANCELLED))
                continue

            try:
                result = self._transferer(
                    request.kind,
                    entry.target,
                    entry.source,
                    request.destination,
                    request.cancellable,
                    self._byte_progress(request) if bytes_mode else None,
                )
            except Exception as exc:  # noqa: BLE001 — one object, not the batch
                _LOG.exception("transfer failed")
                result = TransferResult(entry.target, TransferOutcome.FAILED, str(exc))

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
            if moved:
                removed = [
                    os.fspath(result.target.path)
                    for entry, result in zip(request.entries, results, strict=True)
                    if result.done
                    and tab.path == entry.source
                    and request.destination != tab.path
                ]
                if removed:
                    tab.forget_entries(removed)
            if tab.path == request.destination:
                tab.refresh_now()

        if request.from_clipboard and moved:
            self._finish_clipboard_move(request, results)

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
                    _("Не удалось: %(name)s") % {"name": one_line(result.target.name)},
                    result.error or "",
                )

        self._finish(request.operation_id, results, cancelled)
        self._note = note
        self._pump()
        self._host.update_status()
        return False

    def _finish_clipboard_move(
        self,
        request: _Request,
        results: Sequence[TransferResult],
    ) -> None:
        """Clear or narrow the clipboard only if it still holds this paste."""
        if (
            request.clipboard_generation is None
            or self._system.generation != request.clipboard_generation
        ):
            return

        kept = tuple(
            entry
            for entry, result in zip(request.entries, results, strict=True)
            if not result.done
        )
        if not kept:
            self._system.clear()
            self.clipboard = None
            return

        if self._system.copy_files(
            [entry.target.path for entry in kept],
            cut=True,
        ):
            self.clipboard = Clipboard(TransferKind.MOVE, kept)

    def _finish(
        self,
        operation_id: int,
        results: Sequence[TransferResult],
        cancelled: bool,
    ) -> None:
        failures = [result for result in results if not result.done]
        if cancelled:
            state, status = OperationState.CANCELLED, _("Отменено")
        elif not failures:
            state, status = OperationState.DONE, _("Готово")
        elif len(failures) < len(results):
            state, status = OperationState.PARTIAL, _("Частично")
        else:
            state, status = OperationState.FAILED, _("Не удалось")

        detail = "\n".join(
            f"{result.target.name}: {result.error}"
            for result in failures
            if result.error
        )
        self._operations.finish(operation_id, state, status=status, detail=detail)


def _entry_for_path(path: Path) -> TransferEntry:
    """One foreign path as a target; stat runs on the preparing thread."""
    try:
        info = os.lstat(path)
        is_dir = stat.S_ISDIR(info.st_mode)
    except OSError:
        is_dir = False
    return TransferEntry(
        TransferTarget(path, path.name, is_dir),
        path.parent,
    )
