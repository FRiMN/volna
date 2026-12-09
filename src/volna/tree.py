"""Directory-tree data: the immediate subdirectories of one directory.

Pure filesystem reading with no GTK imports, so the listing rules are tested
without a display: only directories are listed, hidden entries are included and
symlinks to directories count as directories. The widget in ``files_panel``
owns expansion and selection.
"""

from __future__ import annotations

import os
from pathlib import Path


def subdirectories(path: Path) -> list[Path]:
    """Immediate subdirectories of ``path``, sorted by name.

    Raises ``OSError`` when the directory cannot be read. A symlink that cannot
    be followed (dangling, permission denied) is left out as a non-directory.
    """
    children: list[Path] = []
    with os.scandir(path) as entries:
        for entry in entries:
            try:
                is_dir = entry.is_dir(follow_symlinks=True)
            except OSError:
                continue

            if is_dir:
                children.append(Path(entry.path))

    children.sort(key=lambda child: child.name.casefold())
    return children


def has_subdirectories(path: Path) -> bool:
    """Whether ``path`` has at least one immediate subdirectory.

    Stops at the first one, so a large directory answers fast. An unreadable
    directory or a regular file reads as empty: the tree shows it as a leaf.
    """
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=True):
                        return True
                except OSError:
                    continue
    except OSError:
        return False

    return False
