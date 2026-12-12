"""Re-reads for a loaded directory listing: targeted paths and reconciles.

Two ways to follow changes without scanning the directory again:

* :func:`refresh_paths` re-reads the children named by filesystem events;
* :func:`reconcile` reads the names again and keeps the metadata of the
  entries that are still there, re-reading only new or retyped ones.

Both return a :class:`RefreshResult` that ``DirModel.apply_refresh`` applies in
place. The scanner stays the only reader of a directory for a full scan; this
module repeats its per-entry rules so a refreshed row is indistinguishable from
a scanned one (symlinks: kind from ``lstat``, values from the target's
``stat``).

No GTK imports here: the worker may run on a thread, and tests need no display.
"""

from __future__ import annotations

import errno
import os
import stat
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .entry import Entry, Kind
from .scanner import iter_dirents

# The path is gone. Any other OSError means its current state is unknown and
# the old entry must stay: a transient EACCES is not a deletion.
_GONE = frozenset({errno.ENOENT, errno.ENOTDIR})


@dataclass(frozen=True, slots=True)
class RefreshResult:
    """What a re-read found, tagged with the generation it belongs to."""

    generation: int
    removed: tuple[str, ...] = ()
    updated: tuple[Entry, ...] = ()


def read_entry(path: str) -> Entry:
    """Read one directory child the way the scanner does.

    Raises ``OSError`` when the path cannot be read at all. ``ENOENT`` and
    ``ENOTDIR`` mean the entry is gone; anything else means its state is
    unknown and the caller keeps the old record.
    """
    info = os.lstat(path)
    kind = _kind(info.st_mode)
    size: int | None = info.st_size
    mtime: float | None = info.st_mtime
    mode: int | None = info.st_mode
    if kind is Kind.SYMLINK:
        # The scanner's stat phase follows the link; a broken link keeps the
        # empty values, exactly like a failed entry in StatPool.
        try:
            target = os.stat(path)
        except OSError:
            size = mtime = mode = None
        else:
            size = target.st_size
            mtime = target.st_mtime
            mode = target.st_mode

    return Entry(
        name=os.path.basename(path),
        path=path,
        kind=kind,
        size=size,
        mtime=mtime,
        mode=mode,
    )


def refresh_paths(
    paths: Iterable[str],
    directory: str,
    *,
    generation: int,
    cancel: threading.Event | None = None,
) -> RefreshResult:
    """Re-read the named children of ``directory``.

    Only direct children are accepted: a path from outside the directory is
    ignored, so a malformed event cannot patch an unrelated listing. A path
    that vanished is reported as removed; one that cannot be read is left to
    the old record.
    """
    root = os.path.normpath(directory)
    removed: list[str] = []
    updated: list[Entry] = []
    for path in sorted(set(paths)):
        if cancel is not None and cancel.is_set():
            break
        if os.path.normpath(os.path.dirname(path)) != root:
            continue
        try:
            entry = read_entry(path)
        except OSError as exc:
            if exc.errno in _GONE:
                removed.append(path)
            continue
        updated.append(entry)

    return RefreshResult(generation, tuple(removed), tuple(updated))


def reconcile(
    directory: str,
    old: Sequence[Entry],
    *,
    generation: int,
    stat_all: bool = False,
    cancel: threading.Event | None = None,
) -> RefreshResult:
    """Read the names again, keeping metadata of entries that did not change.

    Without ``stat_all`` an entry whose name and kind are unchanged keeps its
    loaded metadata: a cheap structure check for monitor recovery, an
    activation check or a poll. With ``stat_all`` every entry is ``stat``ed,
    which is what the manual refresh needs to pick up size and date changes
    that happened without an event.
    """
    discovered: list[Entry] = []
    for batch in iter_dirents(directory, 0, cancel=cancel):
        discovered.extend(batch.entries)

    if cancel is not None and cancel.is_set():
        return RefreshResult(generation)

    old_by_path = {entry.path: entry for entry in old}
    new_paths = {entry.path for entry in discovered}
    removed = [path for path in old_by_path if path not in new_paths]
    updated: list[Entry] = []
    for entry in discovered:
        if cancel is not None and cancel.is_set():
            break
        previous = old_by_path.get(entry.path)
        if not stat_all and previous is not None and previous.kind is entry.kind:
            continue

        try:
            fresh = read_entry(entry.path)
        except OSError as exc:
            if exc.errno in _GONE:
                # Vanished between readdir and stat: it is not there now.
                removed.append(entry.path)
                continue
            if previous is None or previous.kind is not entry.kind:
                # A new path with unknown metadata still belongs in the
                # listing; the next reconcile tries the values again.
                updated.append(entry)
            continue

        if previous is None or not previous.same_metadata(fresh):
            updated.append(fresh)

    return RefreshResult(generation, tuple(removed), tuple(updated))


def diff_snapshot(
    old: Sequence[Entry],
    new: Sequence[Entry],
    *,
    generation: int,
) -> RefreshResult:
    """Compare two complete listings, as the trash refresh does."""
    old_by_path = {entry.path: entry for entry in old}
    new_by_path = {entry.path: entry for entry in new}
    removed = tuple(path for path in old_by_path if path not in new_by_path)
    updated = tuple(
        entry
        for entry in new
        if (previous := old_by_path.get(entry.path)) is None
        or not previous.same_metadata(entry)
    )
    return RefreshResult(generation, removed, updated)


def _kind(mode: int) -> Kind:
    """The kind the scanner takes from ``d_type``, reproduced from ``st_mode``."""
    if stat.S_ISLNK(mode):
        return Kind.SYMLINK
    if stat.S_ISDIR(mode):
        return Kind.DIR
    if stat.S_ISREG(mode):
        return Kind.FILE
    return Kind.OTHER
