"""Runtime requirements that Python package metadata cannot express.

The package metadata pins Python (``requires-python``) but cannot pin GTK: the
typelib namespace is always ``Gtk 4.0``, regardless of the library's minor
version, so ``gi.require_version("Gtk", "4.12")`` fails even on GTK 4.14. The
minimum is checked from ``Gtk.get_major_version()``/``get_minor_version()`` in
the composition root (``main.py``) and recorded in
``design/decisions/platform/gtk-floor.md``.
"""

from __future__ import annotations

from typing import Final

#: Minimum GTK 4 minor version. ``Gtk.ListView.scroll_to`` (4.12) is used by
#: the «Значки» mode and the «Файлы» tree; ``Gtk.TreeListModel`` needs 4.8.
MIN_GTK: Final[tuple[int, int]] = (4, 12)


def gtk_version_supported(major: int, minor: int) -> bool:
    """Whether the running GTK satisfies :data:`MIN_GTK`."""
    return (major, minor) >= MIN_GTK


def gtk_requirement() -> str:
    """Human-readable minimum, e.g. ``"4.12"``."""
    return ".".join(str(part) for part in MIN_GTK)
