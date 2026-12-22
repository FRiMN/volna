"""Background scheduler for the listing's approximate directory sizes.

The scheduler is deliberately separate from the listing scanner: it is an
optional layer, it has its own lifetime, and a slow directory must not delay
the names the user can click. Two workers take paths from one queue; a new
listing (or closing the tab) cancels the old walk and drops its results. The
dispatch callable is injected so the core stays GTK-free (production passes
``GLib.idle_add``; tests drive the queue directly).
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Iterable
from typing import Any

from .folder_size import DEFAULT_DEPTH, FolderSize, measure_folder

_LOG = logging.getLogger("volna.folder-size")
_WORKERS = 2

BatchCallback = Callable[[int, tuple[FolderSize, ...]], None]
Dispatch = Callable[..., Any]


class FolderSizeService:
    """Measure directories on daemon workers and deliver results in batches."""

    def __init__(
        self,
        *,
        dispatch: Dispatch,
        max_depth: int = DEFAULT_DEPTH,
        workers: int = _WORKERS,
    ) -> None:
        if workers < 1:
            raise ValueError("workers must be at least one")

        self._dispatch = dispatch
        self._max_depth = max_depth
        self._workers = workers
        self._condition = threading.Condition()
        # Worker -> the epoch it serves. A new listing starts new workers even
        # while an old one is still blocked in a slow filesystem call; the
        # stale worker exits on its own when that call returns.
        self._threads: dict[threading.Thread, int] = {}
        self._pending: deque[str] = deque()
        self._pending_paths: set[str] = set()
        self._results: list[FolderSize] = []
        self._epoch = 0
        self._generation = 0
        self._cancel = threading.Event()
        self._on_batch: BatchCallback | None = None
        self._flush_scheduled = False
        self._closed = False

    # -- public lifecycle --------------------------------------------

    def start(
        self,
        generation: int,
        paths: Iterable[str],
        on_batch: BatchCallback,
    ) -> None:
        """Replace the current walk with ``paths`` for ``generation``."""
        with self._condition:
            if self._closed:
                return

            self._cancel.set()
            self._epoch += 1
            self._cancel = threading.Event()
            self._generation = generation
            self._on_batch = on_batch
            self._pending.clear()
            self._pending_paths.clear()
            self._results.clear()
            # An old flush may still be queued; it carries the old epoch and
            # will discard itself. New results need their own flush.
            self._flush_scheduled = False
            self._enqueue(paths)
            if self._pending:
                self._ensure_workers(self._epoch)
            self._condition.notify_all()

    def add(self, generation: int, paths: Iterable[str]) -> None:
        """Queue more paths for the current listing, without cancelling it."""
        with self._condition:
            if self._closed or self._on_batch is None or generation != self._generation:
                return

            self._enqueue(paths)
            self._ensure_workers(self._epoch)
            self._condition.notify_all()

    def set_depth(self, max_depth: int) -> None:
        """Change the depth used by later walks; the caller restarts work."""
        if max_depth < 0:
            raise ValueError("max_depth must not be negative")
        with self._condition:
            self._max_depth = max_depth

    def cancel(self) -> None:
        """Stop the walk and drop queued and in-flight results."""
        with self._condition:
            self._cancel.set()
            self._epoch += 1
            self._pending.clear()
            self._pending_paths.clear()
            self._results.clear()
            self._on_batch = None
            self._flush_scheduled = False
            self._condition.notify_all()

    def close(self) -> None:
        """Stop accepting work; workers finish or exit without delivering."""
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._cancel.set()
            self._epoch += 1
            self._pending.clear()
            self._pending_paths.clear()
            self._results.clear()
            self._on_batch = None
            self._condition.notify_all()

    # -- queue and workers --------------------------------------------

    def _enqueue(self, paths: Iterable[str]) -> None:
        for path in paths:
            if not path or path in self._pending_paths:
                continue
            self._pending.append(path)
            self._pending_paths.add(path)

    def _ensure_workers(self, epoch: int) -> None:
        current = sum(1 for value in self._threads.values() if value == epoch)
        while current < self._workers:
            name = f"volna-folder-size-{len(self._threads) + 1}"
            thread = threading.Thread(
                target=self._work,
                args=(epoch,),
                name=name,
                daemon=True,
            )
            self._threads[thread] = epoch
            current += 1
            thread.start()

    def _work(self, epoch: int) -> None:
        current = threading.current_thread()
        while True:
            with self._condition:
                while True:
                    if self._closed or epoch != self._epoch:
                        self._threads.pop(current, None)
                        return
                    if self._pending:
                        break
                    self._condition.wait()
                path = self._pending.popleft()
                self._pending_paths.discard(path)
                cancel = self._cancel

            try:
                result = measure_folder(
                    path,
                    max_depth=self._max_depth,
                    cancel=cancel,
                )
            except Exception as exc:  # noqa: BLE001 — optional layer degrades
                _LOG.warning("cannot measure %s: %s", path, exc)
                continue

            if result is None or cancel.is_set():
                continue

            schedule = False
            with self._condition:
                if self._closed or epoch != self._epoch:
                    continue
                self._results.append(result)
                if not self._flush_scheduled:
                    self._flush_scheduled = True
                    schedule = True
            if schedule:
                self._dispatch(self._flush, epoch)

    def _flush(self, epoch: int) -> None:
        with self._condition:
            if self._closed or epoch != self._epoch:
                return
            results = tuple(self._results)
            self._results.clear()
            self._flush_scheduled = False
            on_batch = self._on_batch
            generation = self._generation
        if results and on_batch is not None:
            on_batch(generation, results)
