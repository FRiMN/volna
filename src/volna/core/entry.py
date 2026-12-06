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
    def is_executable(self) -> bool:
        """Whether the stat phase found a regular file with an execute bit."""
        return self.mode is not None and is_executable_mode(self.mode)
