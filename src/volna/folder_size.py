"""Depth-limited directory sizes: a cheap, explicitly approximate layer.

The listing already knows each child's own ``st_size``. This module answers a
different question for a folder row: how much regular-file content is under
it. The walk is bounded by depth so a folder such as ``~`` cannot turn into an
unbounded recursive scan, and it never follows symlinks or crosses onto another
filesystem. A sum that stopped for either reason is marked approximate so the
UI can show it as such (design/decisions/core/folder-size.md).
"""

from __future__ import annotations

import os
import stat
import threading
from dataclasses import dataclass
from typing import Final

# Three directory levels below the measured folder: deep enough for the usual
# project tree, small enough that a background walk does not become a second
# full-disk scan. The value is a policy constant, not a per-render choice.
DEFAULT_DEPTH: Final = 3


@dataclass(frozen=True, slots=True)
class FolderSize:
    """The content size of one directory, and whether the walk was cut short."""

    path: str
    size: int
    approximate: bool


def measure_folder(
    path: str,
    *,
    max_depth: int = DEFAULT_DEPTH,
    cancel: threading.Event | None = None,
) -> FolderSize | None:
    """Sum regular-file sizes under ``path``, entering at most ``max_depth`` levels.

    Depth 0 is the measured folder itself: its own files are counted, and each
    child directory is entered while ``depth < max_depth``. A directory at the
    limit is not entered; its existence marks the sum approximate. The same
    happens for an unreadable nested directory, a child that vanished during
    the walk, and a directory on another filesystem. A missing/unreadable root
    yields ``None``: there is no useful lower bound to show.

    Only ``st_size`` is read, never file content, so a FIFO or device cannot
    block the walk. Symlinks are not followed (including a root symlink).
    """
    if max_depth < 0:
        raise ValueError("max_depth must not be negative")

    try:
        root = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    if not stat.S_ISDIR(root.st_mode):
        return None

    total = 0
    approximate = False
    stack: list[tuple[str, int]] = [(path, 0)]

    while stack:
        if cancel is not None and cancel.is_set():
            return None

        current, depth = stack.pop()
        try:
            entries = os.scandir(current)
        except OSError:
            if depth == 0:
                return None
            approximate = True
            continue

        try:
            with entries:
                for entry in entries:
                    if cancel is not None and cancel.is_set():
                        return None
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            if depth >= max_depth:
                                approximate = True
                                continue
                            # A mounted volume is part of the visible tree but
                            # not of this filesystem's stored data; walking it
                            # could also block a background worker indefinitely.
                            child = os.stat(entry.path, follow_symlinks=False)
                            if child.st_dev != root.st_dev:
                                approximate = True
                                continue
                            stack.append((entry.path, depth + 1))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        approximate = True
        except OSError:
            if depth == 0:
                return None
            approximate = True

    return FolderSize(path, total, approximate)
