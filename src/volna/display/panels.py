"""Window panels: the left side panel and the bottom panel (design 05 §1).

Visibility is window state, not a view setting: it does not belong to a tab and
presets do not carry it. It lives in the top-level ``panels`` object of
``settings.json``, next to ``columns`` (D30), so a file written before the
feature reads as the defaults: both panels open (design 05 §14).

Pure data, no GTK.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PanelState:
    """Which of the window's auxiliary panels are open."""

    left_open: bool = True
    bottom_open: bool = True

    def to_mapping(self) -> dict[str, bool]:
        return {"left_open": self.left_open, "bottom_open": self.bottom_open}

    @classmethod
    def from_mapping(cls, raw: object) -> PanelState:
        """Decode stored visibility; anything unusable keeps the default."""
        if not isinstance(raw, Mapping):
            return cls()

        defaults = cls()

        return cls(
            left_open=_bool(raw.get("left_open"), defaults.left_open),
            bottom_open=_bool(raw.get("bottom_open"), defaults.bottom_open),
        )


def _bool(raw: object, default: bool) -> bool:
    # Same lenience as the view snapshot: a hand-edited 0/1 still reads.
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)

    return default
