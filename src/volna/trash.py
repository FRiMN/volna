"""The virtual trash location.

``trash:///`` is a GIO location, not a file-system path: it merges the home
trash with the per-volume trashes and is enumerated by the GVfs trash backend.
The tab and its history still carry a :class:`Path`, so the location is a
sentinel there; every file-system operation checks :func:`is_trash_location`
before it touches the value. The full URI is what the toolbar shows and copies.

A second virtual location should replace this sentinel with a real ``Location``
type (design/decisions/panels/trash-place.md).
"""

from __future__ import annotations

from pathlib import Path

TRASH_URI = "trash:///"

# ``Path`` normalises the URI to ``trash:``. The exact spelling does not matter
# as long as every caller uses this constant and not a literal.
TRASH_LOCATION = Path(TRASH_URI)


def is_trash_location(path: Path) -> bool:
    """Whether ``path`` is the virtual trash location rather than a directory."""
    return path == TRASH_LOCATION


def location_label(path: Path) -> str:
    """The value shown in the toolbar, tooltips and history for a location."""
    return TRASH_URI if is_trash_location(path) else str(path)
