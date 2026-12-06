"""Widths of the «Подробности» size and date columns (design/spec/04 §6.2).

Global, not per tab (design/decisions/view/column-widths.md): one layout for every
tab, and presets do not carry the widths. Values are compact-grid px; a view
scales them with :func:`volna.size.px`. The widths live in the top-level
``columns`` object of ``settings.json``, so a file written before the feature
reads as the design defaults.

Pure data, no GTK.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace

# Design widths from the «Подробности» table.
DEFAULT_SIZE_WIDTH = 96
DEFAULT_DATE_WIDTH = 168

# Bounds keep a whole value visible at 100 %: a ten-character size
# («1023,9 ГиБ») and a sixteen-character date («31.12.2026 23:59») plus the
# cell's horizontal padding. GTK's resize gesture clamps only at zero
# (``set_fixed_width (MAX (x - drag_x, 0))``, gtkcolumnview.c), so without this
# bound a dragged column can collapse to nothing.
SIZE_MIN_WIDTH = 80
SIZE_MAX_WIDTH = 240
DATE_MIN_WIDTH = 128
DATE_MAX_WIDTH = 400


@dataclass(frozen=True, slots=True)
class ColumnWidths:
    """The two numeric column widths of the details table."""

    size: int = DEFAULT_SIZE_WIDTH
    date: int = DEFAULT_DATE_WIDTH

    def normalized(self) -> ColumnWidths:
        """Clamp both widths into the readable range."""
        return replace(
            self,
            size=clamp_size(self.size),
            date=clamp_date(self.date),
        )

    def to_mapping(self) -> dict[str, int]:
        return {"size": self.size, "date": self.date}

    @classmethod
    def from_mapping(cls, raw: object) -> ColumnWidths:
        """Decode stored widths; missing or unusable values keep the defaults."""
        if not isinstance(raw, Mapping):
            return cls()

        defaults = cls()

        return cls(
            size=_width(raw.get("size"), defaults.size),
            date=_width(raw.get("date"), defaults.date),
        ).normalized()


def clamp_size(value: int) -> int:
    return max(SIZE_MIN_WIDTH, min(SIZE_MAX_WIDTH, value))


def clamp_date(value: int) -> int:
    return max(DATE_MIN_WIDTH, min(DATE_MAX_WIDTH, value))


def _width(raw: object, default: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return default

    # JSON allows NaN and Infinity literals; rounding them raises, and a
    # settings file must never crash the start-up.
    if isinstance(raw, float) and not math.isfinite(raw):
        return default

    return round(raw)
