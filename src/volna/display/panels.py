"""Window panels: the left side panel, its section and the bottom panel.

The layout is window state, not a view setting: it does not belong to a tab and
presets do not carry it. It lives in the top-level ``panels`` object of
``settings.json``, next to ``columns`` (D30), so a file written before the
feature reads as the defaults: both panels open, the left one on «Места»
(design 05 §14). Read/write policy is D36 and D36b.

Pure data, no GTK.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

# Left panel sections this build can show: stored id -> header label. The order
# is the rail order; an unknown id in the file falls back to «Места», so a file
# written by a build with more sections still starts.
LEFT_SECTIONS: dict[str, str] = {
    "places": "Места",
    "files": "Файлы",
    "bookmarks": "Закладки",
    "history": "История",
    "devices": "Устройства",
    "network": "Сеть",
}

DEFAULT_LEFT_SECTION = "places"


@dataclass(frozen=True, slots=True)
class PanelState:
    """Which of the window's auxiliary panels are open and what the left shows."""

    left_open: bool = True
    left_section: str = DEFAULT_LEFT_SECTION
    bottom_open: bool = True

    def to_mapping(self) -> dict[str, object]:
        return {
            "left_open": self.left_open,
            "left_section": self.left_section,
            "bottom_open": self.bottom_open,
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
        )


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
