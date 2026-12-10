"""Session memory of a directory's reading position.

The position is the listing item nearest the reading edge of the viewport (the
top edge, or the left one in «Столбцы») and its distance from that edge. It is
per tab and lives for the session only: not a display setting, never written to
``settings.json``.

The memory is keyed by directory, not by view mode or widget: the item path
survives a re-render, a different row height and a mode switch, while a raw
scroll offset would not. A directory is remembered when the tab leaves it; an
item that has since vanished is not guessed at.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ReadingPosition:
    """An item at the reading edge and how far it sits from that edge.

    ``offset`` is in pixels. ``None`` means «bring the item into view» rather
    than restore an exact place: the item is known but the distance is not, as
    when an ancestor directory is opened and the folder just left is revealed.
    """

    path: str
    offset: float | None = None


class ScrollMemory:
    """Reading positions of visited directories, for one tab's session."""

    def __init__(self) -> None:
        self._positions: dict[Path, ReadingPosition] = {}

    def remember(self, directory: Path, position: ReadingPosition | None) -> None:
        """Store ``position`` for ``directory``; ``None`` forgets the entry."""
        if position is None:
            self._positions.pop(directory, None)
            return

        self._positions[directory] = position

    def position(self, directory: Path) -> ReadingPosition | None:
        """The remembered position of ``directory``, if it was visited."""
        return self._positions.get(directory)


def child_on_path(ancestor: Path, descendant: Path) -> Path | None:
    """The child of ``ancestor`` that leads down to ``descendant``.

    ``None`` when ``descendant`` is not below ``ancestor`` (an unrelated
    directory, the directory itself, or the virtual trash location). Going up
    several levels uses the same rule: the listing scrolls to the folder on the
    path it came from, not to the directory that was left two levels down.
    """
    if ancestor == descendant:
        return None

    try:
        relative = descendant.relative_to(ancestor)
    except ValueError:
        return None

    if not relative.parts:
        return None

    return ancestor / relative.parts[0]
