"""Content zoom: one percent ladder for the cells of «Значки» and «Столбцы».

The zoom stores the percentage itself (design/decisions/view/content-zoom-max.md):
80 % makes the cells smaller than the reference, 100 % is the reference size and
200 % doubles the icons and the column's name budget. Thirteen fixed 10 % steps
keep the slider predictable; «Подробности» keep their standard 24 px rows — a
table is read by its columns, not by icon size.

Files written before the percentage ladder stored the zoom on a 0..100 scale
(0 = 80 %, 50 = 100 %, 100 = 120 %); the stores migrate them from schema 1.
"""

from __future__ import annotations

from typing import Final

# Stored percentages, in the order the slider shows them.
ZOOM_STEPS: Final = tuple(range(80, 201, 10))
DEFAULT_ZOOM: Final = 100
MIN_ZOOM: Final = ZOOM_STEPS[0]
MAX_ZOOM: Final = ZOOM_STEPS[-1]

# Base-grid metrics at 100 % (design/spec/04-components.md §6.2, §7): the tile
# icon, the column icon and the name budget that sets the column's width.
_TILE_ICON: Final = 60
_COLUMN_ICON: Final = 48
_COLUMN_NAME_CHARS: Final = 28


def snap_zoom(value: int) -> int:
    """Clamp a stored value and snap it to the nearest ladder step."""
    value = max(MIN_ZOOM, min(MAX_ZOOM, value))

    # A tie goes to the larger step: dragging right should not stop on the
    # lower neighbour of the thumb's position.
    return min(ZOOM_STEPS, key=lambda step: (abs(step - value), -step))


def tile_icon_size(zoom: int) -> int:
    """Tile icon in base-grid px: 48 at 80 %, 60 at 100 %, 120 at 200 %."""
    return _scaled(_TILE_ICON, zoom)


def column_icon_size(zoom: int) -> int:
    """Column row icon in base-grid px: 38 at 80 %, 48 at 100 %, 96 at 200 %."""
    return _scaled(_COLUMN_ICON, zoom)


def column_name_chars(zoom: int) -> int:
    """The column's name budget; it is what sets the column width.

    The width is requested in characters, not pixels: the name budget scales
    with the desktop font (design/spec/02 §10), so it must scale with the
    content zoom the same way instead of being pinned to a px value.
    """
    return _scaled(_COLUMN_NAME_CHARS, zoom)


def legacy_zoom_percent(value: int) -> int:
    """Map the schema-1 0..100 ladder to the current percent ladder.

    The old five steps were 80/90/100/110/120 %, so every stored step has an
    exact counterpart. Values between the old steps are snapped to a 10 % step.
    """
    value = max(0, min(100, value))

    return snap_zoom(round(80 + value * 0.4))


def _scaled(base: int, zoom: int) -> int:
    """Round half up: the values are content sizes, not measurements."""
    return max(1, int(base * _factor(zoom) + 0.5))


def _factor(zoom: int) -> float:
    return snap_zoom(zoom) / 100.0
