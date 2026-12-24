"""Window panels: sizes, visibility, the left section and the bottom panel.

The layout is window state, not a view setting: it does not belong to a tab and
presets do not carry it. It lives in the top-level ``panels`` object of
``settings.json``, next to ``columns`` (D30), so a file written before the
feature reads as the defaults: both panels open, the left one on «Места», the
design sizes (design 05 §14). Read/write policy is D36 and D36b.

Sizes are compact-grid px, like the column widths: the window scales them with
:func:`volna.size.px`. The store keeps the *chosen* size while a panel is
hidden, so reopening it returns the width or height the user left.

Pure data, no GTK.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace

from ..i18n import _

# Left panel sections this build can show: stored id -> header label. The order
# is the rail order; an unknown id in the file falls back to «Места», so a file
# written by a build with more sections still starts.
LEFT_SECTIONS: dict[str, str] = {
    "places": _("Places"),
    "files": _("Files"),
    "bookmarks": _("Bookmarks"),
    "history": _("History"),
    "devices": _("Devices"),
    "network": _("Network"),
}

DEFAULT_LEFT_SECTION = "places"

# The design sizes (design 03 §3): a 280 px left panel and 140 px of bottom
# content under its 40 px header.
DEFAULT_LEFT_WIDTH = 280
DEFAULT_BOTTOM_HEIGHT = 140

# A panel keeps enough width for a place row and for the header's title and
# actions; the bottom keeps at least two operation rows.
LEFT_MIN_WIDTH = 200
BOTTOM_MIN_HEIGHT = 80

# The maxima do not raise the window's designed minimum (900x600,
# MainWindow.set_size_request): rail 40 + panel 640 + divider 5 + editor 200 =
# 885, and 40 toolbar + 1 + 40 header + 1 + 200 workspace + 5 divider + 40
# bottom header + 240 content + 1 + 28 status = 596. (The window is already
# wider than 900 because the toolbar asks for more; the panels do not add to
# that floor.) A drag therefore never makes the window impossible to shrink
# back to its designed minimum.
LEFT_MAX_WIDTH = 640
BOTTOM_MAX_HEIGHT = 240


@dataclass(frozen=True, slots=True)
class PanelState:
    """Which panels are open, what the left shows, and how big the panels are."""

    left_open: bool = True
    left_section: str = DEFAULT_LEFT_SECTION
    bottom_open: bool = True
    left_width: int = DEFAULT_LEFT_WIDTH
    bottom_height: int = DEFAULT_BOTTOM_HEIGHT

    def normalized(self) -> PanelState:
        """Clamp the sizes into the range the window can layout."""
        return replace(
            self,
            left_width=clamp_left_width(self.left_width),
            bottom_height=clamp_bottom_height(self.bottom_height),
        )

    def to_mapping(self) -> dict[str, object]:
        return {
            "left_open": self.left_open,
            "left_section": self.left_section,
            "bottom_open": self.bottom_open,
            "left_width": self.left_width,
            "bottom_height": self.bottom_height,
        }

    @classmethod
    def from_mapping(cls, raw: object) -> PanelState:
        """Decode stored layout; anything unusable keeps the default."""
        if not isinstance(raw, Mapping):
            return cls()

        defaults = cls()

        return cls(
            left_open=_bool(raw.get("left_open"), defaults.left_open),
            left_section=_section(raw.get("left_section"), defaults.left_section),
            bottom_open=_bool(raw.get("bottom_open"), defaults.bottom_open),
            left_width=_size(raw.get("left_width"), defaults.left_width),
            bottom_height=_size(raw.get("bottom_height"), defaults.bottom_height),
        ).normalized()


def clamp_left_width(value: int) -> int:
    return max(LEFT_MIN_WIDTH, min(LEFT_MAX_WIDTH, value))


def clamp_bottom_height(value: int) -> int:
    return max(BOTTOM_MIN_HEIGHT, min(BOTTOM_MAX_HEIGHT, value))


def _bool(raw: object, default: bool) -> bool:
    # Same lenience as the view snapshot: a hand-edited 0/1 still reads.
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)

    return default


def _section(raw: object, default: str) -> str:
    if isinstance(raw, str) and raw in LEFT_SECTIONS:
        return raw

    return default


def _size(raw: object, default: int) -> int:
    """A stored size; a hand-edited number is rounded, anything else ignored."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return default

    # JSON allows NaN and Infinity literals; rounding them raises, and a
    # settings file must never crash the start-up.
    if isinstance(raw, float) and not math.isfinite(raw):
        return default

    return round(raw)
