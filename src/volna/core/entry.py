"""Entry — one directory record as read from the OS (no GTK imports)."""

from __future__ import annotations

import stat
from dataclasses import dataclass, field
from enum import Enum


def is_executable_mode(mode: int) -> bool:
    """Whether ``st_mode`` is a regular file with at least one execute bit.

    Any of the three execute bits is enough (the ``ls -F`` convention): the
    kernel still decides at launch time, and a file that only its owner may run
    is marked too. Directories are never executable entries here.
    """
    return stat.S_ISREG(mode) and bool(mode & 0o111)


class Kind(Enum):
    """Entry kind, taken from ``dirent.d_type`` without an extra stat."""

    DIR = "dir"
    FILE = "file"
    SYMLINK = "symlink"
    OTHER = "other"


@dataclass(slots=True)
class Entry:
    """A directory entry with precomputed sort keys.

    ``size`` and ``mtime`` stay ``None`` until the stat phase fills them in.
    """

    name: str
    path: str
    kind: Kind
    size: int | None = None
    mtime: float | None = None
    mode: int | None = None
    # Set only for virtual trash entries: the path the item came from.
    origin: str | None = None
    # The optional folder-size layer's content size for a directory. ``size``
    # stays the filesystem metadata; this field is cleared when the layer is
    # off, so sort and grouping fall back to the ordinary metadata.
    folder_size: int | None = None
    # Whether the measured folder size stopped at its depth/tom/error limit;
    # the same ``~`` hint the listing row shows.
    folder_size_approximate: bool = False
    name_key: str = field(init=False)

    def __post_init__(self) -> None:
        self.name_key = self.name.casefold()

    @property
    def is_dir(self) -> bool:
        return self.kind is Kind.DIR

    @property
    def is_hidden(self) -> bool:
        """Whether the name follows the hidden-entry (dotfile) convention."""
        return self.name.startswith(".")

    @property
    def measured_size(self) -> int | None:
        """The size sort/grouping use: measured folder content when present."""
        if self.is_dir and self.folder_size is not None:
            return self.folder_size
        return self.size

    @property
    def is_executable(self) -> bool:
        """Whether the stat phase found a regular file with an execute bit."""
        return self.mode is not None and is_executable_mode(self.mode)

    def same_metadata(self, other: Entry) -> bool:
        """Whether both entries would look the same in a listing.

        Compares everything a row shows or sorts by. The model uses this to
        skip a patch that carries the current state already, so a spurious
        filesystem event does not trigger a re-render.
        """
        return (
            self.path == other.path
            and self.name == other.name
            and self.kind is other.kind
            and self.size == other.size
            and self.mtime == other.mtime
            and self.mode == other.mode
            and self.origin == other.origin
        )
