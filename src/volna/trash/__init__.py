"""Trash: the virtual location, its GIO scanner, restore, emptying and dialogs.

The package owns everything that talks to ``trash:///``; the window and the
directory tab only integrate these pieces with the rail, the listing and the
status bar. A second virtual location should replace the ``Path`` sentinel in
:mod:`volna.trash.location` with a real ``Location`` type
(design/decisions/panels/trash-place.md).
"""

from __future__ import annotations

from .location import TRASH_LOCATION, TRASH_URI, is_trash_location

__all__ = ["TRASH_LOCATION", "TRASH_URI", "is_trash_location"]
