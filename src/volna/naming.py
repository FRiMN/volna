"""Display names, icons and location labels for directory tabs and rows.

Pure path/kind → presentation policy, no GTK: tests cover it without a display
and the views only wire the results into widgets.
"""

from __future__ import annotations

from pathlib import Path

from .app_info import APP_NAME
from .i18n import _
from .trash import TRASH_URI, is_trash_location

_HOME_TITLE = _("Домашняя папка")
_TRASH_TITLE = _("Корзина")
_DOWNLOAD_NAMES = ("Загрузки", "Downloads")

_FOLDER_GLYPH = "folder-filled"
_FILE_GLYPH = "file"
_EXECUTABLE_GLYPH = "file-exec"


def tab_title(path: Path) -> str:
    """Tab label for a directory: friendly for known locations, basename otherwise."""
    if is_trash_location(path):
        return _TRASH_TITLE
    if path == Path.home():
        return _HOME_TITLE
    if path == Path("/"):
        return "/"
    return path.name or str(path)


def location_label(path: Path) -> str:
    """The value shown in the toolbar, tooltips and history for a location."""
    return TRASH_URI if is_trash_location(path) else str(path)


def window_title(path: Path) -> str:
    """The OS window title: the full location plus the app name (issue #148).

    Unlike ``tab_title`` this is never shortened to a basename: the task
    switcher and the window list are the only places that read it, and they
    need the path to tell two Volna windows apart. The trash keeps its
    friendly name: ``trash:///`` is a URI, not a place the user sees.
    """
    location = _TRASH_TITLE if is_trash_location(path) else location_label(path)
    return f"{location} — {APP_NAME}"


def tab_icon(path: Path) -> str:
    """Icon name (from ``volna/icons``) representing the directory."""
    if is_trash_location(path):
        return "trash"
    if path == Path.home():
        return "home"
    if path.parent == Path.home() and path.name in _DOWNLOAD_NAMES:
        return "down"
    return "folder"


def content_icon(is_dir: bool, executable: bool = False) -> str:
    """Glyph for a listing row: the blue folder or the neutral document.

    Only the listing rows use the saturated folder: the design keeps it our one
    coloured glyph, files differ by shape (see design spec §6). An executable
    file keeps the document outline but carries a ``>_`` prompt, so the marker
    reads at both 16 px and tile sizes without a second colour.

    A plain file whose name implies a type does not always show this glyph: the
    views ask the desktop's icon theme first while «Иконки типов файлов» is on,
    and come back here when the theme has no icon for the type
    (design/decisions/view/file-type-icons.md).
    """
    if is_dir:
        return _FOLDER_GLYPH

    return _EXECUTABLE_GLYPH if executable else _FILE_GLYPH


def content_icon_label(is_dir: bool, executable: bool = False) -> str:
    """Accessible name for the row glyph (the table has no «Тип» column yet)."""
    if is_dir:
        return _("Папка")

    return _("Исполняемый файл") if executable else _("Файл")
