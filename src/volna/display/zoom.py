"""Content zoom: one size ladder for the cells of «Значки» and «Столбцы».

The design (design/decisions/view/content-zoom.md) keeps one content size
control instead of the old binary density: five steps from 80 % to 120 % of the
cell metrics. «Подробности» keep their standard 24 px rows — a table is read by
its columns, not by icon size.

The stored value keeps the 0..100 range of ``settings.json`` (50 = 100 %), so
the ladder is data, not a new format: a file written before the control existed
keeps its value and a legacy ``compact`` flag is migrated by
:meth:`ViewSettings.from_mapping`.
"""

from __future__ import annotations

from typing import Final

# Stored values, in the order the slider shows them.
ZOOM_STEPS: Final = (0, 25, 50, 75, 100)
DEFAULT_ZOOM: Final = 50

# The ladder spans 80..120 % of the reference cell metrics.
_MIN_PERCENT: Final = 80.0
_MAX_PERCENT: Final = 120.0

# Base-grid metrics at 100 % (design/spec/04-components.md §6.2, §7): the tile
# icon, the column icon and the name budget that sets the column's width.
_TILE_ICON: Final = 60
_COLUMN_ICON: Final = 48
_COLUMN_NAME_CHARS: Final = 28


def snap_zoom(value: int) -> int:
    """Clamp a stored value and snap it to the nearest ladder step."""
    value = max(0, min(100, value))

    return min(ZOOM_STEPS, key=lambda step: abs(step - value))


def zoom_percent(zoom: int) -> int:
    """The user-facing size of the content, 80..120 %."""
    factor = _factor(zoom)

    return int(round(factor * 100))


def tile_icon_size(zoom: int) -> int:
    """Tile icon in base-grid px: 48 at 80 %, 60 at 100 %, 72 at 120 %."""
    return _scaled(_TILE_ICON, zoom)


def column_icon_size(zoom: int) -> int:
    """Column row icon in base-grid px: 38 at 80 %, 48 at 100 %, 58 at 120 %."""
    return _scaled(_COLUMN_ICON, zoom)


def column_name_chars(zoom: int) -> int:
    """The column's name budget; it is what sets the column width.

    The width is requested in characters, not pixels: the name budget scales
    with the desktop font (design/spec/02 §10), so it must scale with the
    content zoom the same way instead of being pinned to a px value.
    """
    return _scaled(_COLUMN_NAME_CHARS, zoom)


def _scaled(base: int, zoom: int) -> int:
    """Round half up: the values are content sizes, not measurements."""
    return max(1, int(base * _factor(zoom) + 0.5))


def _factor(zoom: int) -> float:
    step = snap_zoom(zoom)
    return (_MIN_PERCENT + (step / 100.0) * (_MAX_PERCENT - _MIN_PERCENT)) / 100.0
