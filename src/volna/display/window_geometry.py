"""Main-window rectangle remembered in ``settings.json``.

Pure data, no GTK. Sizes are compact-grid px like the panel sizes, so the
window scales them with :func:`volna.size.px`; the position is in screen
pixels (X11 root coordinates) because a monitor layout is not a design metric.
The stored document is untrusted: every unusable value degrades to the design
default instead of blocking the start (design/decisions/platform/window-geometry.md).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

DEFAULT_WINDOW_WIDTH = 1440
DEFAULT_WINDOW_HEIGHT = 900
MIN_WINDOW_WIDTH = 900
MIN_WINDOW_HEIGHT = 600
MAX_WINDOW_WIDTH = 32768
MAX_WINDOW_HEIGHT = 32768

# A hand-edited file must not ask XMoveWindow for a coordinate outside X11's
# 32-bit window geometry; real multi-monitor desktops stay far below this.
POSITION_LIMIT = 1_000_000

# A restored window needs more than a one-pixel sliver of its frame on a
# monitor: at least the toolbar's height and enough width to grab it.
MIN_VISIBLE_WIDTH = 120
MIN_VISIBLE_HEIGHT = 40


@dataclass(frozen=True, slots=True)
class WindowGeometry:
    """The main window's size in compact px and position in screen pixels."""

    width: int = DEFAULT_WINDOW_WIDTH
    height: int = DEFAULT_WINDOW_HEIGHT
    x: int | None = None
    y: int | None = None

    def normalized(self) -> WindowGeometry:
        """Clamp the size into the range the window can layout."""
        width = max(MIN_WINDOW_WIDTH, min(MAX_WINDOW_WIDTH, self.width))
        height = max(MIN_WINDOW_HEIGHT, min(MAX_WINDOW_HEIGHT, self.height))
        x, y = self.x, self.y
        if x is None or y is None:
            x = y = None
        else:
            x = max(-POSITION_LIMIT, min(POSITION_LIMIT, x))
            y = max(-POSITION_LIMIT, min(POSITION_LIMIT, y))

        return replace(self, width=width, height=height, x=x, y=y)

    def to_mapping(self) -> dict[str, int | None]:
        return {"width": self.width, "height": self.height, "x": self.x, "y": self.y}

    @classmethod
    def from_mapping(cls, raw: object) -> WindowGeometry:
        """Decode stored geometry; anything unusable keeps the defaults."""
        if not isinstance(raw, Mapping):
            return cls()

        defaults = cls()
        width = _dimension(
            raw.get("width"),
            defaults.width,
            MIN_WINDOW_WIDTH,
            MAX_WINDOW_WIDTH,
        )
        height = _dimension(
            raw.get("height"),
            defaults.height,
            MIN_WINDOW_HEIGHT,
            MAX_WINDOW_HEIGHT,
        )
        x = _coordinate(raw.get("x"))
        y = _coordinate(raw.get("y"))
        if x is None or y is None:
            x = y = None

        return cls(width=width, height=height, x=x, y=y).normalized()


@dataclass(frozen=True, slots=True)
class ScreenRect:
    """A monitor rectangle in the same pixels as the stored position."""

    x: int
    y: int
    width: int
    height: int


def place_on_monitors(
    x: int | None,
    y: int | None,
    width: int,
    height: int,
    monitors: Sequence[ScreenRect],
    *,
    min_visible_width: int = MIN_VISIBLE_WIDTH,
    min_visible_height: int = MIN_VISIBLE_HEIGHT,
) -> tuple[int | None, int | None]:
    """Keep a usable part of the window on a current monitor.

    A position that still leaves the toolbar reachable stays exactly as saved.
    A window left on a disconnected monitor (or sent far outside the screen) is
    clamped into the nearest monitor, keeping its size; if it is wider or
    taller than that monitor, its top-left corner becomes the visible corner.
    """
    if x is None or y is None or not monitors:
        return x, y

    for monitor in monitors:
        overlap_width = _overlap(x, x + width, monitor.x, monitor.x + monitor.width)
        overlap_height = _overlap(y, y + height, monitor.y, monitor.y + monitor.height)
        if overlap_width >= min(min_visible_width, width) and overlap_height >= min(
            min_visible_height, height
        ):
            return x, y

    target = max(
        monitors,
        key=lambda monitor: (
            _overlap_area(x, y, width, height, monitor),
            -_center_distance(x, y, width, height, monitor),
        ),
    )
    max_x = target.x + max(0, target.width - width)
    max_y = target.y + max(0, target.height - height)

    return (
        max(target.x, min(max_x, x)),
        max(target.y, min(max_y, y)),
    )


def _overlap(start: int, end: int, other_start: int, other_end: int) -> int:
    return max(0, min(end, other_end) - max(start, other_start))


def _overlap_area(x: int, y: int, width: int, height: int, monitor: ScreenRect) -> int:
    overlap_width = _overlap(x, x + width, monitor.x, monitor.x + monitor.width)
    overlap_height = _overlap(y, y + height, monitor.y, monitor.y + monitor.height)
    return overlap_width * overlap_height


def _center_distance(
    x: int, y: int, width: int, height: int, monitor: ScreenRect
) -> float:
    window_center_x = x + width / 2
    window_center_y = y + height / 2
    monitor_center_x = monitor.x + monitor.width / 2
    monitor_center_y = monitor.y + monitor.height / 2
    return (window_center_x - monitor_center_x) ** 2 + (
        window_center_y - monitor_center_y
    ) ** 2


def _number(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if isinstance(raw, float) and not math.isfinite(raw):
        return None

    return float(raw)


def _dimension(raw: object, default: int, minimum: int, maximum: int) -> int:
    number = _number(raw)
    if number is None:
        return default

    return max(minimum, min(maximum, round(number)))


def _coordinate(raw: object) -> int | None:
    number = _number(raw)
    if number is None:
        return None

    return max(-POSITION_LIMIT, min(POSITION_LIMIT, round(number)))
