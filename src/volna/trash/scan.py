"""Read ``trash:///`` through GIO into the ordinary listing batches.

The trash is a virtual location: it has no file-system path and no ``stat``
phase. GIO's trash backend already returns type, size, deletion date and the
original path for every item, so one enumerator pass is enough; the second
``STATS`` batch exists only because :class:`~volna.core.model.DirModel` counts
sizes from that phase.

GVfs is what makes ``trash:///`` span the home and per-volume trashes; without
it the enumeration fails and the tab shows the ordinary scan-error state.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from ..core.entry import Entry, Kind  # noqa: E402
from ..core.scanner import (  # noqa: E402
    DIRENT_BATCH,
    Batch,
    Phase,
    ScanError,
)
from .location import TRASH_URI  # noqa: E402

_LOG = logging.getLogger("volna.trash")

_ATTRIBUTES = ",".join(
    (
        Gio.FILE_ATTRIBUTE_STANDARD_NAME,
        Gio.FILE_ATTRIBUTE_STANDARD_TYPE,
        Gio.FILE_ATTRIBUTE_STANDARD_SIZE,
        Gio.FILE_ATTRIBUTE_TIME_MODIFIED,
        Gio.FILE_ATTRIBUTE_TRASH_DELETION_DATE,
        Gio.FILE_ATTRIBUTE_TRASH_ORIG_PATH,
    )
)


class TrashScanner:
    """A :class:`DirScanner`-shaped scanner for the virtual trash location."""

    def __init__(self, *, uri: str = TRASH_URI) -> None:
        self._uri = uri
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    def scan(
        self,
        path: str,
        generation: int,
        emit: Callable[[Batch], None],
    ) -> None:
        """Synchronous enumeration; ``emit`` receives the batches."""
        self._cancel.clear()
        try:
            enumerator = Gio.File.new_for_uri(self._uri).enumerate_children(
                _ATTRIBUTES,
                Gio.FileQueryInfoFlags.NONE,
                None,
            )
        except GLib.Error as exc:
            raise ScanError(path, exc.message) from exc

        entries: list[Entry] = []
        batch: list[Entry] = []
        try:
            while True:
                if self._cancel.is_set():
                    return

                try:
                    info = enumerator.next_file(None)
                except GLib.Error as exc:
                    raise ScanError(path, exc.message) from exc
                if info is None:
                    break

                child = enumerator.get_child(info)
                uri = child.get_uri() if child is not None else None
                entry = _entry_from_info(info, uri or info.get_name())
                entries.append(entry)
                batch.append(entry)
                if len(batch) >= DIRENT_BATCH:
                    emit(Batch(generation, Phase.DIRENT, batch))
                    batch = []
        finally:
            try:
                enumerator.close(None)
            except GLib.Error:
                _LOG.debug("closing the trash enumerator failed", exc_info=True)

        if self._cancel.is_set():
            return

        if batch:
            emit(Batch(generation, Phase.DIRENT, batch))
        if entries:
            emit(Batch(generation, Phase.STATS, entries))

    def start(
        self,
        path: str,
        generation: int,
        emit: Callable[[Batch], None],
        *,
        on_done: Callable[[], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
    ) -> threading.Thread:
        """Run :meth:`scan` on a daemon thread, like :class:`DirScanner`."""
        thread = threading.Thread(
            target=self._run,
            args=(path, generation, emit, on_done, on_error),
            name=f"volna-trash-{generation}",
            daemon=True,
        )
        self._thread = thread
        thread.start()
        return thread

    def _run(
        self,
        path: str,
        generation: int,
        emit: Callable[[Batch], None],
        on_done: Callable[[], None] | None,
        on_error: Callable[[BaseException], None] | None,
    ) -> None:
        try:
            self.scan(path, generation, emit)
        except Exception as exc:  # noqa: BLE001 — surfaced through on_error
            if on_error is not None:
                on_error(exc)
            return

        if on_done is not None:
            on_done()

    def cancel(self) -> None:
        self._cancel.set()

    def join(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()


def has_trash_items(uri: str = TRASH_URI) -> bool:
    """Whether the trash has at least one child.

    The trash backend maintains ``trash::item-count``, which is the cheap probe
    for the rail icon. Other backends (a temporary directory in tests) may not
    expose it; then the function falls back to stopping after the first child.
    """
    root = Gio.File.new_for_uri(uri)
    try:
        info = root.query_info(
            Gio.FILE_ATTRIBUTE_TRASH_ITEM_COUNT,
            Gio.FileQueryInfoFlags.NONE,
            None,
        )
    except GLib.Error as exc:
        raise ScanError(uri, exc.message) from exc

    if info.has_attribute(Gio.FILE_ATTRIBUTE_TRASH_ITEM_COUNT):
        return info.get_attribute_uint32(Gio.FILE_ATTRIBUTE_TRASH_ITEM_COUNT) > 0
    return _has_child(root, uri)


def _has_child(root: Gio.File, uri: str) -> bool:
    try:
        enumerator = root.enumerate_children(
            Gio.FILE_ATTRIBUTE_STANDARD_NAME,
            Gio.FileQueryInfoFlags.NONE,
            None,
        )
    except GLib.Error as exc:
        raise ScanError(uri, exc.message) from exc

    try:
        try:
            info = enumerator.next_file(None)
        except GLib.Error as exc:
            raise ScanError(uri, exc.message) from exc
        return info is not None
    finally:
        try:
            enumerator.close(None)
        except GLib.Error:
            _LOG.debug("closing the trash probe failed", exc_info=True)


def _entry_from_info(info: Gio.FileInfo, uri: str) -> Entry:
    kind = _kind(info)
    size = None if kind is Kind.DIR else info.get_size()
    return Entry(
        name=info.get_name(),
        path=uri,
        kind=kind,
        size=size if size is not None and size >= 0 else None,
        mtime=_deletion_time(info),
        origin=info.get_attribute_byte_string(Gio.FILE_ATTRIBUTE_TRASH_ORIG_PATH),
    )


def _kind(info: Gio.FileInfo) -> Kind:
    file_type = info.get_file_type()
    if file_type is Gio.FileType.DIRECTORY:
        return Kind.DIR
    if file_type is Gio.FileType.SYMBOLIC_LINK:
        return Kind.SYMLINK
    if file_type is Gio.FileType.REGULAR:
        return Kind.FILE
    return Kind.OTHER


def _deletion_time(info: Gio.FileInfo) -> float | None:
    """When the item was trashed; the original mtime is only a fallback."""
    raw = info.get_attribute_string(Gio.FILE_ATTRIBUTE_TRASH_DELETION_DATE)
    if raw:
        try:
            return datetime.fromisoformat(raw).timestamp()
        except ValueError:
            _LOG.debug("unparsable trash deletion date %r", raw)

    modified = info.get_modification_date_time()
    if modified is None:
        return None
    return float(modified.to_unix())
