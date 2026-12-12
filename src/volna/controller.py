"""DirectoryController — async glue between the filesystem and DirModel.

Two producers feed one model: the scanner for a full listing and a refresh
worker for the changes a watcher reports. No GTK imports here: the UI passes
``dispatch`` (``GLib.idle_add``) so results land on the main loop; tests pass a
queue-based dispatcher.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from .core import Batch, DirModel, DirScanner, Entry, Phase, ScanState, StatPool
from .core.refresh import RefreshResult, diff_snapshot, reconcile, refresh_paths
from .trash import TRASH_URI, is_trash_location
from .trash.scan import TrashScanner

Dispatch = Callable[..., Any]


class DirectoryController:
    """Runs one scan at a time, plus at most one refresh for the same listing."""

    def __init__(
        self,
        model: DirModel,
        *,
        dispatch: Dispatch,
        stat_pool: StatPool | None = None,
        trash_uri: str = TRASH_URI,
    ) -> None:
        self._model = model
        self._dispatch = dispatch
        self._stat_pool = stat_pool or StatPool()
        self._trash_uri = trash_uri
        self._scanner: DirScanner | TrashScanner | None = None
        self._refresh_thread: threading.Thread | None = None
        self._refresh_generation = -1
        self._refresh_cancel: threading.Event | None = None
        self._refresh_epoch = 0

    def open(self, path: str) -> int:
        self._cancel_refresh()
        if self._scanner is not None:
            self._scanner.cancel()

        generation = self._model.begin_scan(path)
        scanner: DirScanner | TrashScanner
        if is_trash_location(Path(path)):
            scanner = TrashScanner(uri=self._trash_uri)
        else:
            scanner = DirScanner(stat_pool=self._stat_pool)
        self._scanner = scanner
        scanner.start(
            path,
            generation,
            emit=lambda batch: self._dispatch(self._model.ingest, batch),
            on_done=lambda: self._dispatch(self._model.finish_scan, generation),
            on_error=lambda exc: self._dispatch(self._model.fail_scan, generation, exc),
        )
        return generation

    def request_refresh(
        self,
        generation: int,
        *,
        paths: Iterable[str] | None = None,
        reconcile: bool = False,
        full: bool = False,
        on_result: Callable[[RefreshResult], None],
        on_error: Callable[[BaseException], None],
    ) -> bool:
        """Start a background re-read; False when one is already running.

        ``paths`` is the targeted form: the watcher named these children.
        ``reconcile`` reads the names again and keeps the metadata of entries
        that did not change; ``full`` additionally re-stats all of them, which
        is what the manual refresh uses. The trash always goes through a full
        enumeration: it has no filesystem paths to ``lstat``.

        ``on_result``/``on_error`` run on the dispatch target, never on the
        worker. A result from an older generation is dropped: the tab has
        already moved on, and the model refuses a patch from another scan.
        """
        if self._model.state is not ScanState.READY:
            return False

        running = self._refresh_thread
        if (
            running is not None
            and running.is_alive()
            and self._refresh_generation == generation
        ):
            return False

        # A running read for another listing is stale; let it finish on its
        # own, its epoch will keep the delivery away from this one.
        if self._refresh_cancel is not None:
            self._refresh_cancel.set()

        self._refresh_epoch += 1
        epoch = self._refresh_epoch
        cancel = threading.Event()
        self._refresh_cancel = cancel
        self._refresh_generation = generation
        old = tuple(self._model.all_entries()) if reconcile else ()
        thread = threading.Thread(
            target=self._run_refresh,
            args=(
                epoch,
                generation,
                tuple(paths or ()),
                reconcile,
                full,
                cancel,
                old,
                on_result,
                on_error,
            ),
            name=f"volna-refresh-{generation}",
            daemon=True,
        )
        self._refresh_thread = thread
        thread.start()
        return True

    def join(self, timeout: float | None = None) -> None:
        if self._scanner is not None:
            self._scanner.join(timeout)
        if self._refresh_thread is not None:
            self._refresh_thread.join(timeout)

    def close(self) -> None:
        # Cancel only: a join would block the GTK main loop for up to a second
        # while a worker is inside a slow stat/readdir call. The daemon workers
        # stop at their next cancellation check on their own.
        self._cancel_refresh()
        if self._scanner is not None:
            self._scanner.cancel()
            self._scanner = None
        self._stat_pool.close()

    # -- refresh worker ----------------------------------------------------

    def _cancel_refresh(self) -> None:
        self._refresh_epoch += 1
        if self._refresh_cancel is not None:
            self._refresh_cancel.set()
        self._refresh_cancel = None
        self._refresh_thread = None

    def _run_refresh(
        self,
        epoch: int,
        generation: int,
        paths: tuple[str, ...],
        reconcile_names: bool,
        full: bool,
        cancel: threading.Event,
        old: tuple[Entry, ...],
        on_result: Callable[[RefreshResult], None],
        on_error: Callable[[BaseException], None],
    ) -> None:
        try:
            if is_trash_location(Path(self._model.path)):
                result = diff_snapshot(
                    old,
                    self._read_trash(),
                    generation=generation,
                )
            elif reconcile_names:
                result = reconcile(
                    self._model.path,
                    old,
                    generation=generation,
                    stat_all=full,
                    cancel=cancel,
                )
            else:
                result = refresh_paths(
                    paths,
                    self._model.path,
                    generation=generation,
                    cancel=cancel,
                )
        except Exception as exc:  # noqa: BLE001 — reported on the main loop
            self._dispatch(self._deliver_error, epoch, on_error, exc)
            return

        if cancel.is_set():
            self._dispatch(self._deliver_cancelled, epoch)
            return

        self._dispatch(self._deliver_result, epoch, on_result, result)

    def _read_trash(self) -> list[Entry]:
        """Enumerate ``trash:///``; the virtual listing has no ``lstat``."""
        entries: list[Entry] = []

        def collect(batch: Batch) -> None:
            if batch.phase is Phase.DIRENT:
                entries.extend(batch.entries)

        TrashScanner(uri=self._trash_uri).scan(self._model.path, 0, collect)
        return entries

    def _deliver_result(
        self,
        epoch: int,
        callback: Callable[[RefreshResult], None],
        result: RefreshResult,
    ) -> None:
        if epoch != self._refresh_epoch:
            # A newer read owns the controller; this one belongs to a listing
            # the tab has already left.
            return

        self._forget_refresh()
        if (
            result.generation != self._model.generation
            or self._model.state is not ScanState.READY
        ):
            return

        callback(result)

    def _deliver_error(
        self,
        epoch: int,
        callback: Callable[[BaseException], None],
        error: BaseException,
    ) -> None:
        if epoch != self._refresh_epoch:
            return

        self._forget_refresh()
        callback(error)

    def _deliver_cancelled(self, epoch: int) -> None:
        if epoch == self._refresh_epoch:
            self._forget_refresh()

    def _forget_refresh(self) -> None:
        self._refresh_thread = None
        self._refresh_cancel = None
