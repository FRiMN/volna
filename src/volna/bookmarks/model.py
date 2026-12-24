"""User bookmarks: named shortcuts to local directories.

Pure path and label policy shared by the store, the section and the window: no
GTK and no filesystem reads, so the rules are unit-tested without a display.
A bookmark is a location the user chose to keep, unlike a visited directory
(``history``) or a mounted volume (``devices``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..i18n import _
from ..naming import tab_title
from ..rebasing import rebase_path
from ..trash import is_trash_location

MAX_LABEL_LENGTH = 128


class BookmarkError(ValueError):
    """A path or a label the bookmark list cannot accept."""


def clean_label(raw: str) -> str:
    """Validate a user-typed bookmark name and return it as one clean line."""
    label = " ".join(raw.split())
    if not label:
        raise BookmarkError(_("Bookmark name cannot be empty"))
    if len(label) > MAX_LABEL_LENGTH:
        raise BookmarkError(
            _("Name is longer than %(length)d characters")
            % {"length": MAX_LABEL_LENGTH}
        )
    # ``split`` already folded whitespace; anything still below U+0020 is a
    # control character that would break the row's single line.
    if any(ord(character) < 32 or ord(character) == 127 for character in label):
        raise BookmarkError(_("Name contains an unprintable character"))

    return label


def local_directory(path: Path) -> Path:
    """Validate that ``path`` can be bookmarked and return it unchanged."""
    if is_trash_location(path):
        raise BookmarkError(_("The trash cannot be bookmarked"))
    if not path.is_absolute():
        raise BookmarkError(_("An absolute path is required"))
    if "\x00" in str(path):
        raise BookmarkError(_("Path contains an invalid character"))

    return path


def default_label(path: Path) -> str:
    """The name a bookmark gets when the user did not type one.

    A directory name may contain a newline or a control character; the row is
    one line, so they become separators in the default label, and an overlong
    name is cut to the same limit as a typed one.
    """
    label = _single_line(tab_title(path))
    if not label:
        label = _single_line(str(path))

    return (label or _("Directory"))[:MAX_LABEL_LENGTH]


def _single_line(text: str) -> str:
    """Turn control characters into separators and fold whitespace runs."""
    spaced = "".join(
        " " if ord(character) < 32 or ord(character) == 127 else character
        for character in text
    )

    return " ".join(spaced.split())


def _label_or_default(raw: object, path: Path) -> str:
    if isinstance(raw, str):
        try:
            return clean_label(raw)
        except BookmarkError:
            pass

    return default_label(path)


@dataclass(frozen=True, slots=True)
class Bookmark:
    """A directory the user keeps, with the label shown in the panel."""

    path: Path
    label: str

    def to_mapping(self) -> dict[str, str]:
        return {"path": str(self.path), "label": self.label}

    @classmethod
    def from_mapping(cls, raw: object) -> Bookmark | None:
        """Decode one stored entry; ``None`` when it cannot name a directory.

        A label that no longer passes validation falls back to the directory
        name: the path is the identity of the bookmark, the label is only how
        it reads.
        """
        if not isinstance(raw, Mapping):
            return None

        raw_path = raw.get("path")
        if not isinstance(raw_path, str) or not raw_path:
            return None

        try:
            path = local_directory(Path(raw_path))
        except (BookmarkError, OSError, ValueError):
            return None

        return cls(path, _label_or_default(raw.get("label"), path))


class BookmarkBook:
    """The ordered bookmark list; a path appears at most once.

    The order is the order the user added entries: the panel is a short list,
    and reordering is not part of the first version. Labels may repeat — two
    directories can both be called ``src`` — because the path disambiguates.
    """

    def __init__(self, bookmarks: Sequence[Bookmark] = ()) -> None:
        self._items: list[Bookmark] = []
        seen: set[Path] = set()
        for bookmark in bookmarks:
            if bookmark.path in seen:
                continue
            seen.add(bookmark.path)
            self._items.append(bookmark)

    @property
    def items(self) -> tuple[Bookmark, ...]:
        return tuple(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def find(self, path: Path) -> Bookmark | None:
        for bookmark in self._items:
            if bookmark.path == path:
                return bookmark

        return None

    def add(self, path: Path, label: str | None = None) -> Bookmark:
        """Keep ``path`` at the end of the list; raise if it is already there."""
        target = local_directory(path)
        existing = self.find(target)
        if existing is not None:
            raise BookmarkError(
                _("Already bookmarked: %(label)s") % {"label": existing.label}
            )

        name = default_label(target) if label is None else clean_label(label)
        bookmark = Bookmark(target, name)
        self._items.append(bookmark)

        return bookmark

    def rename(self, path: Path, label: str) -> Bookmark:
        """Give the bookmark at ``path`` a new label."""
        existing = self.find(path)
        if existing is None:
            raise BookmarkError(_("Bookmark not found"))

        renamed = Bookmark(existing.path, clean_label(label))
        self._items[self._items.index(existing)] = renamed

        return renamed

    def remove(self, path: Path) -> Bookmark | None:
        """Drop the bookmark at ``path``; ``None`` when it was not there."""
        existing = self.find(path)
        if existing is None:
            return None

        self._items.remove(existing)

        return existing

    def rewrite_prefix(self, old: Path, new: Path) -> int:
        """Move the bookmarks at or under ``old`` to ``new``; returns how many.

        A renamed directory keeps the label the user gave the bookmark: it is
        the path that moved, not the name the user chose. Paths stay unique,
        so a bookmark that lands on one already kept is dropped instead of
        duplicating the row (design/decisions/files/rename.md).
        """
        if old == new:
            return 0

        items: list[Bookmark] = []
        seen: set[Path] = set()
        changed = 0
        for bookmark in self._items:
            moved = rebase_path(bookmark.path, old, new)
            if moved is None:
                moved = bookmark.path
            if moved != bookmark.path:
                changed += 1
            if moved in seen:
                continue
            seen.add(moved)
            items.append(
                bookmark if moved == bookmark.path else Bookmark(moved, bookmark.label)
            )

        if changed:
            self._items = items

        return changed
