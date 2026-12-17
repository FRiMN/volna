"""Pick the children a folder preview shows, then stop.

A folder preview is a glance at what is inside, not an index: it shows at most
four media children, newest modification first. The scan is bounded by both a
dirent count and a wall-clock budget because a parent listing can contain a
directory with a hundred thousand entries, or a directory on a mount that
answers slowly. Stopping early is not an error; the result says whether the
scan was complete, so the caller can tell "these are all the media" from "these
are the newest I saw" (R-DECODE).

Only direct, regular children count. Symlinks are not followed, directories are
not recursed into and hidden names are skipped: the preview of the shared
thumbnail cache or of a source tree must not turn into a traversal of the tree.

A directory the filesystem keeps for itself is not a preview source at all:
``lost+found`` lives at the root of an ext4 volume with mode 0700 and root as
its owner, so an unprivileged scan can only fail with directory_unreadable.
Asking for its face would just spend a worker and a journal record.
"""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass

from .media import MediaKind, media_kind

# A wide listing is no reason to spend a worker on one folder. Local ext4
# reads 512 dirents in well under a millisecond; the wall-clock budget is for
# the shared/network case, where a single next() can block.
SCAN_LIMIT = 512
SCAN_BUDGET = 0.05
# At 48/60 px a 2x2 grid of product photos is not readable; two cards are.
FOLDER_TILES = 2
# Names the filesystem reserves for its own housekeeping. They are not user
# content, and a preview would only add a failure record to the journal.
HOUSEKEEPING_NAMES = frozenset({"lost+found"})


def is_folder_previewable(path: str) -> bool:
    """Whether a folder may be asked for a face at all."""
    name = os.path.basename(os.path.normpath(path))

    return name not in HOUSEKEEPING_NAMES


@dataclass(frozen=True, slots=True)
class FolderChild:
    """One direct child that can appear in a folder preview."""

    path: str
    mtime: float
    kind: MediaKind


@dataclass(frozen=True, slots=True)
class FolderScan:
    """The newest children, and whether the directory was read to the end."""

    children: tuple[FolderChild, ...]
    total_media: int
    complete: bool


def scan_folder(
    path: str,
    *,
    limit: int = SCAN_LIMIT,
    budget: float = SCAN_BUDGET,
    max_tiles: int = FOLDER_TILES,
) -> FolderScan:
    """Return the newest ``max_tiles`` media children of ``path``.

    Raises ``OSError`` when the directory cannot be read; the caller turns that
    into the folder's failure reason. A child whose own ``stat`` fails is
    skipped: a dangling entry is not a reason to lose the whole preview.
    """
    limit = max(1, limit)
    max_tiles = max(1, max_tiles)
    deadline = time.monotonic() + max(0.0, budget)
    seen = 0
    complete = True
    found: list[FolderChild] = []
    total = 0

    with os.scandir(path) as entries:
        for entry in entries:
            if seen >= limit or time.monotonic() >= deadline:
                complete = False
                break

            seen += 1
            if entry.name.startswith("."):
                continue
            # ``follow_symlinks=False`` is deliberate: a symlink can point at a
            # device, a FIFO or another tree, and the preview only needs the
            # directory's own regular files.
            if not entry.is_file(follow_symlinks=False):
                continue

            kind = media_kind(entry.name)
            if kind is None:
                continue

            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                # The child is still a media name we could not inspect: the
                # scan can no longer claim to have seen every child, so a
                # collage from what is left stays out of the shared cache.
                complete = False
                continue

            # ``is_file`` and the stat are two syscalls: a name can be swapped
            # for a symlink or a device in between. Only a regular inode goes
            # into the preview.
            if not stat.S_ISREG(info.st_mode):
                continue

            total += 1
            found.append(FolderChild(path=entry.path, mtime=info.st_mtime, kind=kind))

    found.sort(key=lambda child: (-child.mtime, os.path.basename(child.path)))

    return FolderScan(
        children=tuple(found[:max_tiles]),
        total_media=total,
        complete=complete,
    )
