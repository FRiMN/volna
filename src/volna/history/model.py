"""Per-tab back/forward history of visited directories.

Pure list-and-cursor policy over ``pathlib.Path``: no GTK and no filesystem
reads, so the navigation rules are unit-tested without a display. Each tab owns
one instance and only mirrors ``current`` into its path widget and listing.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from ..rebasing import rebase_path


class NavigationHistory:
    """Visited directories of one tab with a cursor for back/forward.

    The history always holds at least the start path, so ``current`` is total.
    Visiting drops the forward branch, like a browser: going back and then to a
    new directory forgets where the back button could have led.
    """

    def __init__(self, start: Path) -> None:
        self._entries: list[Path] = [start]
        self._index = 0

    @property
    def current(self) -> Path:
        """Directory the tab shows now."""
        return self._entries[self._index]

    @property
    def entries(self) -> tuple[Path, ...]:
        """Visited directories in visit order: back branch, current, forward."""
        return tuple(self._entries)

    @property
    def index(self) -> int:
        """Position of :attr:`current` in :attr:`entries`."""
        return self._index

    @property
    def can_back(self) -> bool:
        """Whether an earlier directory is remembered."""
        return self._index > 0

    @property
    def can_forward(self) -> bool:
        """Whether ``back`` left a directory that can be returned to."""
        return self._index < len(self._entries) - 1

    @property
    def can_up(self) -> bool:
        """Whether the current directory has a parent (false only at a root)."""
        return self.current.parent != self.current

    def visit(self, path: Path) -> Path:
        """Make ``path`` the current directory and return it.

        Visiting the current directory changes nothing: the forward branch is
        kept, so re-opening the shown directory costs no way forward.
        """
        if path == self.current:
            return self.current

        del self._entries[self._index + 1 :]
        self._entries.append(path)
        self._index = len(self._entries) - 1

        return self.current

    def back(self) -> Path | None:
        """Step to the previously visited directory; ``None`` if there is none."""
        if not self.can_back:
            return None

        self._index -= 1

        return self.current

    def forward(self) -> Path | None:
        """Step to the directory ``back`` left; ``None`` if there is none."""
        if not self.can_forward:
            return None

        self._index += 1

        return self.current

    def jump(self, index: int) -> Path | None:
        """Move the cursor to ``index``; ``None`` if unknown or already there.

        A jump keeps both branches, unlike :meth:`visit`: it is how the history
        panel opens an entry without forgetting the directories ahead of it.
        """
        if not 0 <= index < len(self._entries) or index == self._index:
            return None

        self._index = index

        return self.current

    def up(self) -> Path | None:
        """Visit the parent directory; ``None`` at a filesystem root.

        ``up`` is an ordinary visit, so a following ``back`` returns to the
        child directory.
        """
        if not self.can_up:
            return None

        return self.visit(self.current.parent)

    def rewrite_prefix(self, old: Path, new: Path) -> bool:
        """Move every remembered directory from under ``old`` to ``new``.

        Renaming a directory changes where everything inside it lives, not the
        user's trail: the cursor and the forward branch stay exactly where they
        were, only the paths move (design/decisions/files/rename.md). Returns
        whether any entry changed.
        """
        if old == new:
            return False

        entries: list[Path] = []
        changed = False
        for entry in self._entries:
            moved = rebase_path(entry, old, new)
            if moved is None:
                entries.append(entry)
                continue
            entries.append(moved)
            changed = changed or moved != entry

        if changed:
            self._entries = entries

        return changed


class RecentVisit(NamedTuple):
    """A directory with the position of its latest visit in the history."""

    path: Path
    position: int


def recent_visits(entries: Sequence[Path]) -> tuple[RecentVisit, ...]:
    """Unique directories, the most recent visit first.

    A revisit raises the directory instead of adding a row: the panel answers
    "where have I been", not "which back/forward steps did I take". The index
    position points at the latest visit, so opening a row can jump there
    without the forward branch being truncated.
    """
    latest: dict[Path, int] = {}
    for index, path in enumerate(entries):
        latest[path] = index

    return tuple(
        RecentVisit(path, index)
        for path, index in sorted(
            latest.items(), key=lambda item: item[1], reverse=True
        )
    )
