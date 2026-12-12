"""Directory change notifications through ``Gio.FileMonitor``.

One watcher per open tab, on that tab's directory only: not recursive, so a
change inside a subdirectory is not reported (that is the same scope Nautilus
uses, and it keeps the watch count at one per tab instead of the whole tree).

Events are not replayed as commands. The watcher reduces them to the set of
immediate children whose state may have changed and lets the refresh worker
read the *current* state: a created, written and deleted temp file inside one
quiet window leaves no trace, and a rename is just the old and the new path.
The signal is coalesced in a short window; the first event starts the timer and
later ones do not postpone it, so a steady stream still produces one batch per
window.

The directory itself is special: a deleted or renamed root, or an unmount,
cannot be explained by the child set, so the batch says ``lost`` and the tab
decides what to do (a full reconcile, then keep the last listing or recover).
An event that cannot be placed under the root says ``reconcile`` and asks for
a name-level re-read.

No GTK imports: ``Gio`` needs no display, so the watcher is testable headless.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from .trash import is_trash_location  # noqa: E402

_LOG = logging.getLogger("volna.watching")

# One quiet window before the batch is handed over. It is short enough to feel
# live and long enough to collapse the create/write/close sequence of one save.
DEBOUNCE_MS = 200


@dataclass(frozen=True, slots=True)
class WatchBatch:
    """The children whose state may have changed since the last batch.

    ``paths`` are the identifiers the listing uses: absolute paths for a local
    directory, URIs for the virtual trash. ``reconcile`` means the paths do not
    describe the change completely and the directory should be read by name.
    ``lost`` means the monitored directory itself is gone (deleted, renamed or
    unmounted); the tab keeps its last listing and reports the failure.
    """

    paths: frozenset[str] = frozenset()
    reconcile: bool = False
    lost: bool = False


class Watcher(Protocol):
    """What a tab needs from a watcher; tests provide a fake of this shape."""

    def cancel(self) -> None: ...


WatchFactory = Callable[[Path, str, Callable[[WatchBatch], None]], Watcher]


class DirectoryWatcher:
    """Watch one directory and report coalesced changes to its children."""

    def __init__(
        self,
        root: Gio.File,
        *,
        on_batch: Callable[[WatchBatch], None],
        debounce_ms: int = DEBOUNCE_MS,
    ) -> None:
        self._on_batch = on_batch
        self._debounce_ms = debounce_ms
        root_id = _identity(root)
        if root_id is None:
            raise ValueError(
                f"cannot identify the monitored location: {root.to_string()}"
            )
        self._root: str = root_id

        self._paths: set[str] = set()
        self._reconcile = False
        self._lost = False
        self._timer: int | None = None
        self._closed = False
        # ``Gio.Error`` propagates: the tab treats a monitor it cannot create
        # as a degraded feature, not as a crash (R-DEGRADE).
        self._monitor = root.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self._monitor.connect("changed", self._on_changed)

    def cancel(self) -> None:
        """Stop watching and drop a pending batch."""
        if self._closed:
            return

        self._closed = True
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        self._paths.clear()
        self._monitor.cancel()

    # -- signal handling ---------------------------------------------------

    def _on_changed(
        self,
        _monitor: Gio.FileMonitor,
        file: Gio.File | None,
        other: Gio.File | None,
        event: Gio.FileMonitorEvent,
    ) -> None:
        if self._closed:
            return

        if event in (
            Gio.FileMonitorEvent.PRE_UNMOUNT,
            Gio.FileMonitorEvent.UNMOUNTED,
        ):
            self._lost = True
            self._schedule()
            return

        if file is None:
            self._reconcile = True
            self._schedule()
            return

        path = _identity(file)
        if path is None:
            self._reconcile = True
            self._schedule()
            return

        if _same_root(path, self._root):
            self._on_root_event(event)
            return

        if not _is_direct_child(path, self._root):
            # Only immediate children are part of this listing; anything else
            # means the picture is incomplete and names must be read again.
            self._reconcile = True
            self._schedule()
            return

        self._paths.add(path)
        other_path = _identity(other) if other is not None else None
        if other_path is not None and _is_direct_child(other_path, self._root):
            self._paths.add(other_path)

        self._schedule()

    def _on_root_event(self, event: Gio.FileMonitorEvent) -> None:
        if event is Gio.FileMonitorEvent.CHANGED:
            return
        if event is Gio.FileMonitorEvent.ATTRIBUTE_CHANGED:
            # chmod/chown/times of the directory itself: the listing is the
            # same set of children.
            return
        if event is Gio.FileMonitorEvent.CREATED:
            self._reconcile = True
        else:
            # DELETED, RENAMED, MOVED_OUT: the watched inode is no longer the
            # directory this tab is reading.
            self._lost = True

        self._schedule()

    def _schedule(self) -> None:
        if self._timer is not None:
            return

        self._timer = GLib.timeout_add(self._debounce_ms, self._flush)

    def _flush(self) -> bool:
        self._timer = None
        if self._closed:
            return False

        lost = self._lost
        reconcile = self._reconcile
        paths = frozenset() if lost or reconcile else frozenset(self._paths)
        self._paths.clear()
        self._reconcile = False
        self._lost = False
        if paths or reconcile or lost:
            self._on_batch(WatchBatch(paths=paths, reconcile=reconcile, lost=lost))

        return False


def create_watcher(
    path: Path,
    trash_uri: str,
    on_batch: Callable[[WatchBatch], None],
) -> DirectoryWatcher:
    """The production factory: a local path or the virtual trash location."""
    root = (
        Gio.File.new_for_uri(trash_uri)
        if is_trash_location(path)
        else Gio.File.new_for_path(str(path))
    )
    return DirectoryWatcher(root, on_batch=on_batch)


def _identity(file: Gio.File) -> str | None:
    """The string the listing uses for this file: path first, URI for virtual."""
    path = file.get_path()
    if path is not None:
        return str(path)

    uri = file.get_uri()
    return str(uri) if uri is not None else None


def _same_root(path: str, root: str) -> bool:
    return path.rstrip("/") == root.rstrip("/")


def _is_direct_child(path: str, root: str) -> bool:
    prefix = root if root.endswith("/") else f"{root}/"
    if not path.startswith(prefix):
        return False

    # A path with another separator below the root belongs to a descendant;
    # the sibling prefix ``/a/b`` vs ``/a/bc`` is rejected by the prefix.
    return "/" not in path[len(prefix) :]
