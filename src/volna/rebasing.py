"""A path moved with the directory that contained it.

Renaming a directory changes the path of everything inside it: the current
directory of an open tab, an entry of the navigation history, a bookmark. They
all answer the same question — is this path at or under the old directory, and
what is it under the new one — so the rule is written once
(design/decisions/files/rename.md).
"""

from __future__ import annotations

from pathlib import Path


def rebase_text(value: str, old: str, new: str) -> str | None:
    """``value`` moved from under ``old`` to ``new``; ``None`` if elsewhere."""
    if value == old:
        return new

    prefix = old if old.endswith("/") else old + "/"
    if not value.startswith(prefix):
        return None

    return new.rstrip("/") + "/" + value[len(prefix) :]


def rebase_path(path: Path, old: Path, new: Path) -> Path | None:
    """The :class:`Path` form of :func:`rebase_text`."""
    if path == old:
        return new
    if old not in path.parents:
        return None

    return new / path.relative_to(old)
