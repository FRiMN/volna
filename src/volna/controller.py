"""DirectoryController — async glue between DirScanner and DirModel.

No GTK imports here: the UI passes ``dispatch`` (``GLib.idle_add``) so scanner
batches land on the main loop; tests pass a queue-based dispatcher.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from .core import DirModel, DirScanner, StatPool
from .trash import TRASH_URI, is_trash_location
from .trash.scan import TrashScanner

Dispatch = Callable[..., Any]


class DirectoryController:
    """Runs one scan at a time, feeding batches into a ``DirModel``."""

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

    def open(self, path: str) -> int:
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

    def join(self, timeout: float | None = None) -> None:
        if self._scanner is not None:
            self._scanner.join(timeout)

    def close(self) -> None:
        # Cancel only: a join would block the GTK main loop for up to a second
        # while the scanner is inside a slow stat/readdir call. The daemon
        # scanner stops at its next cancellation check on its own.
        if self._scanner is not None:
            self._scanner.cancel()
            self._scanner = None
        self._stat_pool.close()
