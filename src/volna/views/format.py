"""Display formatting for listing rows — pure functions, no GTK."""

from __future__ import annotations

import time

from ..core import Counters

_UNITS = ("Б", "КиБ", "МиБ", "ГиБ", "ТиБ")
_EMPTY = "—"


def format_size(size: int | None) -> str:
    if size is None:
        return _EMPTY

    value = float(size)
    for unit in _UNITS:
        if value < 1024 or unit == _UNITS[-1]:
            if unit == "Б":
                return f"{int(value)} Б"
            return f"{value:.1f} {unit}".replace(".", ",")
        value /= 1024

    return f"{size} Б"


def format_folder_size(size: int, *, approximate: bool) -> str:
    """A directory's measured content size; ``~`` means the walk was cut short."""
    text = format_size(size)
    return f"~{text}" if approximate else text


def folder_size_tooltip(max_depth: int) -> str:
    """Why an approximate directory size is not its complete content."""
    return (
        "Примерно: учтены доступные файлы до глубины "
        f"{max_depth} и без перехода на другие тома"
    )


def format_counters(counters: Counters, *, approximate: bool = False) -> str:
    """The listing summary: the editor header and every group caption share it."""
    size = format_size(counters.total_size)
    if approximate:
        size = f"~{size}"
    return f"{counters.folders} папок · {counters.files} файлов ({size})"


def format_date(mtime: float | None) -> str:
    if mtime is None:
        return _EMPTY
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(mtime))
