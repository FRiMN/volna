"""Listing deletes: one queued «Операции» row per request, one job at a time.

A tab's item menu asks for a delete; the request becomes a row of «Операции»
and waits its turn, so a second delete does not race the first one through the
trash. The irreversible path (Shift) asks for confirmation in the delete
dialog first: the dialog belongs to this module, and what happens after the
confirmation is decided here.

What stays in the window is the tab policy: which listings forget the removed
entries and what the status bar says while a job runs. The module reports
through :class:`DeleteHost` instead of reaching into tabs and the status bar.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Protocol

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from .files.delete import (  # noqa: E402
    DeleteKind,
    DeleteResult,
    DeleteTarget,
    delete_summary,
    delete_title,
)
from .files.dialog import FileDeleteDialog  # noqa: E402
from .journal import Journal, Level  # noqa: E402
from .operations import OperationBook, OperationState  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .trash import is_trash_location  # noqa: E402
from .views.item import ListingItem  # noqa: E402

_LOG = logging.getLogger("volna.delete_actions")

Deleter = Callable[[Sequence[DeleteTarget], Path, bool], Sequence[DeleteResult]]


@dataclass(frozen=True, slots=True)
class _DeleteRequest:
    """One queued delete: the operation row and the work it stands for."""

    operation_id: int
    targets: tuple[DeleteTarget, ...]
    directory: Path
    permanent: bool


class DeleteHost(Protocol):
    """What listing deletes need from the window that owns them."""

    @property
    def closing(self) -> bool:
        """True once the window has started to close; no UI updates then."""
        ...

    def update_status(self) -> None:
        """Refresh the status bar after the operation's row changed."""
        ...

    def active_tab(self) -> DirectoryTab | None:
        """The tab the user is looking at; its directory bounds the request."""
        ...

    def tabs(self) -> Sequence[DirectoryTab]:
        """Every open tab; a finished delete drops the entries from its views."""
        ...

    def trash_changed(self) -> None:
        """Something was moved to the trash: refresh its presence."""
        ...


class DeleteActions:
    """Run listing deletes as queued operations, one at a time."""

    def __init__(
        self,
        host: DeleteHost,
        *,
        parent: Gtk.Window,
        operations: OperationBook,
        journal: Journal,
        deleter: Deleter,
    ) -> None:
        self._host = host
        self._operations = operations
        self._journal = journal
        self._deleter = deleter
        self._queue: deque[_DeleteRequest] = deque()
        self._running = False
        self._note: str | None = None
        self.dialog = FileDeleteDialog(parent)

    @property
    def busy(self) -> bool:
        """A delete is running; the status bar shows its own text."""
        return self._running

    def take_note(self) -> str | None:
        """The finished job's summary, once: the status bar shows it as a note."""
        note = self._note
        self._note = None
        return note

    def request(self, items: Sequence[ListingItem], permanent: bool) -> None:
        """A tab's item menu asks to delete; confirm the irreversible path."""
        source = self._host.active_tab()
        if source is None or not items:
            return
        if is_trash_location(source.path):
            return

        targets = tuple(
            DeleteTarget(Path(item.path), item.name, item.is_dir) for item in items
        )
        # The menu belongs to this listing; a stale row must not delete a path
        # outside the directory the user was looking at.
        if any(target.path.parent != source.path for target in targets):
            return

        if permanent:
            confirm = partial(self.start, targets, source.path, permanent)
            if len(targets) == 1:
                self.dialog.open_single(
                    name=targets[0].name,
                    is_dir=targets[0].is_dir,
                    on_confirm=confirm,
                )
            else:
                # A set asks once for the whole set: one dialog per object
                # would turn a deliberate Shift+Delete into a wall of modals.
                self.dialog.open_set(count=len(targets), on_confirm=confirm)
            return

        self.start(targets, source.path, permanent)

    def start(
        self,
        targets: Sequence[DeleteTarget],
        directory: Path,
        permanent: bool,
    ) -> None:
        """Queue one delete as an operation; a second request waits its turn."""
        if self._host.closing or not targets:
            return

        queued = tuple(targets)
        operation = self._operations.add(
            "trash",
            delete_title(queued),
            total=len(queued),
            detail=os.fspath(directory),
        )
        self._queue.append(_DeleteRequest(operation.id, queued, directory, permanent))
        self._pump()

    def close(self) -> None:
        """Drop the dialog with the window; a queued job stops at the boundary."""
        self.dialog.close()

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
            name="volna-delete",
            daemon=True,
        ).start()

    def _run(self, request: _DeleteRequest) -> None:
        """Delete one target at a time so the row's counter can move."""
        results: list[DeleteResult] = []
        for index, target in enumerate(request.targets, start=1):
            try:
                results.extend(
                    self._deleter(
                        (target,),
                        request.directory,
                        request.permanent,
                    )
                )
            except Exception as exc:  # noqa: BLE001 — one target, not the batch
                _LOG.exception("delete failed")
                results.append(DeleteResult(target, DeleteKind.FAILED, str(exc)))
            GLib.idle_add(self._on_progress, request.operation_id, index)

        GLib.idle_add(
            self._on_done,
            request.operation_id,
            tuple(results),
            request.directory,
            request.permanent,
        )

    def _on_progress(self, operation_id: int, done: int) -> bool:
        if not self._host.closing:
            self._operations.progress(operation_id, done)
        return False

    def _on_done(
        self,
        operation_id: int,
        results: Sequence[DeleteResult],
        directory: Path,
        permanent: bool,
    ) -> bool:
        if self._host.closing:
            return False

        self._running = False
        removed = {os.fspath(result.target.path) for result in results if result.done}
        for tab in self._host.tabs():
            if tab.path == directory:
                tab.forget_entries(removed)

        failures = [result for result in results if not result.done]
        if not failures:
            level = Level.INFO
        elif len(failures) < len(results):
            level = Level.WARNING
        else:
            level = Level.ERROR
        detail = (failures[0].error or "") if len(results) == 1 and failures else ""
        note = delete_summary(results, permanent)
        self._journal.record(level, "files", note, detail)
        if len(results) > 1:
            for result in failures:
                self._journal.record(
                    Level.ERROR,
                    "files",
                    _("Не удалось удалить: %(name)s") % {"name": result.target.name},
                    result.error or "",
                )

        self._finish(operation_id, results, permanent)
        if not permanent:
            self._host.trash_changed()
        self._note = note
        self._pump()
        self._host.update_status()
        return False

    def _finish(
        self,
        operation_id: int,
        results: Sequence[DeleteResult],
        permanent: bool,
    ) -> None:
        failures = [result for result in results if not result.done]
        if not results:
            state = OperationState.FAILED
            status = _("Не удалось")
        elif not failures:
            state = OperationState.DONE
            status = _("Удалено") if permanent else _("В корзину")
        elif len(failures) < len(results):
            state = OperationState.PARTIAL
            status = _("Частично")
        else:
            state = OperationState.FAILED
            status = _("Не удалось")

        detail = "\n".join(result.error or "" for result in failures if result.error)
        self._operations.finish(operation_id, state, status=status, detail=detail)
