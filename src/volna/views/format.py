"""Display formatting for listing rows — pure functions, no GTK."""

from __future__ import annotations

import time

from ..core import Counters
from ..i18n import _, language, ngettext

_UNITS = ("B", "KiB", "MiB", "GiB", "TiB")
_EMPTY = "—"
_DATE_FORMATS = {
    "ru": "%d.%m.%Y %H:%M",
    "en": "%Y-%m-%d %H:%M",
}


def _unit(unit: str) -> str:
    """The localized unit label; explicit calls keep them extractable."""
    if unit == "B":
        return _("B")
    if unit == "KiB":
        return _("KiB")
    if unit == "MiB":
        return _("MiB")
    if unit == "GiB":
        return _("GiB")
    return _("TiB")


def _decimal(value: float) -> str:
    """One decimal place with the separator of the active language."""
    text = f"{value:.1f}"
    return text.replace(".", ",") if language() == "ru" else text


def format_size(size: int | None) -> str:
    if size is None:
        return _EMPTY

    value = float(size)
    for unit in _UNITS:
        if value < 1024 or unit == _UNITS[-1]:
            if unit == "B":
                return f"{int(value)} {_unit(unit)}"
            return f"{_decimal(value)} {_unit(unit)}"
        value /= 1024

    return f"{size} {_unit(_UNITS[0])}"


def format_folder_size(size: int, *, approximate: bool) -> str:
    """A directory's measured content size; ``~`` means the walk was cut short."""
    text = format_size(size)
    return f"~{text}" if approximate else text


def folder_size_tooltip(max_depth: int) -> str:
    """Why an approximate directory size is not its complete content."""
    return _(
        "Approximately: available files up to depth %(depth)d are counted, without crossing into other volumes"
    ) % {"depth": max_depth}


def format_counters(counters: Counters, *, approximate: bool = False) -> str:
    """The listing summary: the editor header and every group caption share it."""
    size = format_size(counters.total_size)
    if approximate:
        size = f"~{size}"
    folders = ngettext(
        "%(count)d folder",
        "%(count)d folders",
        counters.folders,
    ) % {"count": counters.folders}
    files = ngettext(
        "%(count)d file",
        "%(count)d files",
        counters.files,
    ) % {"count": counters.files}
    return _("%(folders)s · %(files)s (%(size)s)") % {
        "folders": folders,
        "files": files,
        "size": size,
    }


def format_date(mtime: float | None) -> str:
    if mtime is None:
        return _EMPTY
    return time.strftime(
        _DATE_FORMATS.get(language(), _DATE_FORMATS["en"]),
        time.localtime(mtime),
    )
