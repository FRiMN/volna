"""One listing entry as a path, and the rule that bounds a file operation.

An entry's path comes from the listing and may be stale, so an operation that
the user aimed at a row — delete, rename — accepts a target only as a direct
child of the directory that listing shows. That check is the trust boundary:
a context menu must never be able to act on an arbitrary path just because an
entry's path was modified (R-BOUNDARY). The rule lives here, in one place,
because two operations already share it.
"""

from __future__ import annotations

import os
from pathlib import Path


def listed_child(path: Path, directory: Path) -> Path | None:
    """``path`` normalized, only if it is a direct child of ``directory``."""
    if "\x00" in os.fspath(path) or "\x00" in os.fspath(directory):
        # A NUL cannot appear in a real directory entry; a path that carries
        # one would be cut short by every syscall that takes it.
        return None

    try:
        child = Path(os.path.normpath(os.fspath(path)))
        parent = Path(os.path.normpath(os.fspath(directory)))
    except (OSError, ValueError):
        return None

    if not child.is_absolute() or not parent.is_absolute():
        return None
    if child == parent or child.parent != parent:
        return None
    return child
