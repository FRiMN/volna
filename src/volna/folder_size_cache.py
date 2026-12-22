"""Session cache of measured folder sizes, bounded and validated by mtime.

The measured value is already explicitly approximate; a session cache only
avoids walking the same tree again when the user returns to a directory or
opens it in another tab. A directory's own mtime is the cheap validity key:
adding, removing or renaming a child updates it. A size change inside a file
does not, so the cached number can still be stale for that case; the row menu's
explicit recalculation exists for that, and the value stays approximate
(design/decisions/core/folder-size-cache.md).

The cache lives for one application window and is touched only on its main
loop; workers never read it. It is deliberately bounded by count, not time:
an LRU has no sweep and cannot grow with a long walk of a huge tree.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Final

from .folder_size import DEFAULT_DEPTH, FolderSize

# Enough for many visited directories without turning an optional display
# layer into a second listing of the disk. Each entry holds one result and its
# validation keys; the bound is a count because a time-based sweep would need
# a timer and would still have to pay for eviction on the main loop.
DEFAULT_LIMIT: Final = 4096


@dataclass(frozen=True, slots=True)
class _CachedSize:
    result: FolderSize
    mtime: float | None
    depth: int


class FolderSizeCache:
    """LRU of folder sizes for one session, keyed by path and validated by mtime."""

    def __init__(self, *, limit: int = DEFAULT_LIMIT) -> None:
        if limit < 1:
            raise ValueError("limit must be at least one")

        self._limit = limit
        self._entries: OrderedDict[str, _CachedSize] = OrderedDict()

    def get(
        self,
        path: str,
        *,
        mtime: float | None,
        depth: int = DEFAULT_DEPTH,
    ) -> FolderSize | None:
        """Return the result only while path, directory mtime and depth match."""
        entry = self._entries.get(path)
        if entry is None:
            return None
        if entry.mtime != mtime or entry.depth != depth:
            # The directory moved on (or the policy changed): keeping the old
            # row would let a stale value survive a refresh that already saw
            # the new state.
            self._entries.pop(path, None)
            return None

        self._entries.move_to_end(path)
        return entry.result

    def put(
        self,
        result: FolderSize,
        *,
        mtime: float | None,
        depth: int = DEFAULT_DEPTH,
    ) -> None:
        """Store a fresh result, evicting the least recently used when full."""
        self._entries[result.path] = _CachedSize(result, mtime, depth)
        self._entries.move_to_end(result.path)
        while len(self._entries) > self._limit:
            self._entries.popitem(last=False)

    def discard(self, path: str) -> None:
        self._entries.pop(path, None)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
