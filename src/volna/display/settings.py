"""Display settings: what a tab shows and how its listing is ordered.

Pure data, no GTK. A directory tab owns one immutable snapshot; the View
panel edits it through ``DirectoryTab.update_view_settings``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import Enum, StrEnum
from typing import Any, TypeVar, cast

from ..core import SortKey
from .grouping import Grouping


class Theme(StrEnum):
    """Application colour theme; persisted once, outside the per-tab snapshot.

    The first two entries are «Волна»'s own palettes; the rest are inspired by
    Omarchy themes (design/decisions/product/theme-palettes.md). The value is
    the ``palette-<value>.css`` suffix, so it is also the settings-file token.
    """

    DARK = "dark"
    LIGHT = "light"
    AQUARELLE = "aquarelle"
    BAUHAUS_DESSAU = "bauhaus-dessau"
    BAUHAUS_WEIMAR = "bauhaus-weimar"
    BAUHAUS = "bauhaus"
    BEBOP = "bebop"
    BERSERK_1997 = "berserk-1997"
    BELLEROPHON = "bellerophon"
    BUBBLEGUM = "bubblegum"
    CATCH_THE_RAINBOW = "catch-the-rainbow"
    CTHULHU_COLOUR_OUT_OF_SPACE = "cthulhu-colour-out-of-space"
    CTHULHU_DEEP_ONE = "cthulhu-deep-one"
    CTHULHU_RLYEH = "cthulhu-rlyeh"
    HALF_LIFE_CAGED = "half-life-caged"

    @property
    def label(self) -> str:
        """Display name for the settings window."""
        return _THEME_LABELS[self]

    @property
    def is_dark(self) -> bool:
        """Whether the palette wants the toolkit's dark preference.

        Also used by the palette tests: only light palettes carry the glyph
        ink filter.
        """
        return self in _DARK_THEMES

    @property
    def source(self) -> ThemeSource | None:
        """Where an inspired palette comes from; ``None`` for our own."""
        return _THEME_SOURCES.get(self)

    @classmethod
    def from_value(cls, raw: object) -> Theme:
        """Decode a stored value; unknown data falls back to the default."""
        if isinstance(raw, str):
            try:
                return cls(raw)
            except ValueError:
                pass

        return DEFAULT_THEME


@dataclass(frozen=True, slots=True)
class ThemeSource:
    """Attribution shown next to the theme selector and in the palette file.

    The inspired palettes are derived from MIT-licensed (or equivalently
    permissive) Omarchy themes; the settings window links to the repository so
    the origin stays visible.
    """

    url: str
    author: str


_THEME_LABELS: dict[Theme, str] = {
    Theme.DARK: "Тёмная",
    Theme.LIGHT: "Светлая",
    Theme.AQUARELLE: "Aquarelle",
    Theme.BAUHAUS_DESSAU: "Bauhaus Dessau",
    Theme.BAUHAUS_WEIMAR: "Bauhaus Weimar",
    Theme.BAUHAUS: "Bauhaus",
    Theme.BEBOP: "Bebop",
    Theme.BERSERK_1997: "Berserk 1997",
    Theme.BELLEROPHON: "Bellerophon",
    Theme.BUBBLEGUM: "Bubblegum",
    Theme.CATCH_THE_RAINBOW: "Catch the Rainbow",
    Theme.CTHULHU_COLOUR_OUT_OF_SPACE: "Cthulhu: Colour Out of Space",
    Theme.CTHULHU_DEEP_ONE: "Cthulhu: Deep One",
    Theme.CTHULHU_RLYEH: "Cthulhu: R'lyeh",
    Theme.HALF_LIFE_CAGED: "Half-Life Caged",
}

_DARK_THEMES: frozenset[Theme] = frozenset(
    {
        Theme.DARK,
        Theme.BAUHAUS_WEIMAR,
        Theme.BAUHAUS,
        Theme.BEBOP,
        Theme.BERSERK_1997,
        Theme.BELLEROPHON,
        Theme.CTHULHU_COLOUR_OUT_OF_SPACE,
        Theme.CTHULHU_DEEP_ONE,
        Theme.CTHULHU_RLYEH,
        Theme.HALF_LIFE_CAGED,
    }
)

_THEME_SOURCES: dict[Theme, ThemeSource] = {
    Theme.AQUARELLE: ThemeSource(
        url="https://github.com/itscallssh/omarchy-aquarelle-theme",
        author="Saman Shirdel",
    ),
    Theme.BAUHAUS_DESSAU: ThemeSource(
        url="https://github.com/elwoodradley/omarchy-bauhaus-dessau-theme",
        author="Lucas Wood",
    ),
    Theme.BAUHAUS_WEIMAR: ThemeSource(
        url="https://github.com/elwoodradley/omarchy-bauhaus-weimar-theme",
        author="Lucas Wood",
    ),
    Theme.BAUHAUS: ThemeSource(
        url="https://github.com/mwaltzer/omarchy-bauhaus-theme",
        author="mcw",
    ),
    Theme.BEBOP: ThemeSource(
        url="https://github.com/dalejandrot/omarchy-bebop-theme",
        author="dalejandrot",
    ),
    Theme.BERSERK_1997: ThemeSource(
        url="https://github.com/gustavohariel/omarchy-berserk-1997-theme",
        author="Gustavo Hariel",
    ),
    Theme.BELLEROPHON: ThemeSource(
        url="https://github.com/janooh37-hue/omarchy-bellerophon-theme",
        author="Ahmed Al Ali",
    ),
    Theme.BUBBLEGUM: ThemeSource(
        url="https://github.com/peterholko/omarchy-bubblegum-theme",
        author="Peter Holko",
    ),
    Theme.CATCH_THE_RAINBOW: ThemeSource(
        url="https://github.com/agriby-chaniago/omarchy-catch-the-rainbow-theme",
        author="Agriby D. Chaniago",
    ),
    Theme.CTHULHU_COLOUR_OUT_OF_SPACE: ThemeSource(
        url="https://github.com/sonderbydk/omarchy-cthulhu-colour-out-of-space-theme",
        author="Peter Sønderby-Wagner",
    ),
    Theme.CTHULHU_DEEP_ONE: ThemeSource(
        url="https://github.com/sonderbydk/omarchy-cthulhu-deep-one-theme",
        author="Peter Sønderby-Wagner",
    ),
    Theme.CTHULHU_RLYEH: ThemeSource(
        url="https://github.com/sonderbydk/omarchy-cthulhu-rlyeh-theme",
        author="Peter Sønderby-Wagner",
    ),
    Theme.HALF_LIFE_CAGED: ThemeSource(
        url="https://github.com/AlxWolfenstein97/omarchy-half-life-caged-theme",
        author="Alex Wolfenstein",
    ),
}

DEFAULT_THEME = Theme.DARK


class ViewMode(StrEnum):
    """Listing renderer; each mode is one module in ``volna.views``."""

    DETAILS = "details"
    COLUMNS = "columns"
    ICONS = "icons"

    @property
    def label(self) -> str:
        """Display name for controls (the View panel radio group)."""
        return _MODE_LABELS[self]


_MODE_LABELS: dict[ViewMode, str] = {
    ViewMode.DETAILS: "Подробности",
    ViewMode.COLUMNS: "Столбцы",
    ViewMode.ICONS: "Значки",
}

# Presentation order for controls: the mockup lists modes «Значки / Столбцы /
# Подробности»; the enum order reflects nothing user-facing.
MODE_ORDER: tuple[ViewMode, ...] = (
    ViewMode.ICONS,
    ViewMode.COLUMNS,
    ViewMode.DETAILS,
)

# Modes whose group headers collapse (design/grouping.md §12, owner decision
# 2026-11-17): «Столбцы» group by whole columns and keep static captions.
COLLAPSE_MODES: frozenset[ViewMode] = frozenset({ViewMode.DETAILS, ViewMode.ICONS})


# Preference order used when a stored mode is not available in this build.
_MODE_PREFERENCE = (ViewMode.DETAILS, ViewMode.COLUMNS, ViewMode.ICONS)


@dataclass(frozen=True, slots=True)
class ViewCapabilities:
    """What the current build can actually render and apply."""

    modes: frozenset[ViewMode]
    grouping: bool
    density: bool
    zoom_modes: frozenset[ViewMode]

    def preferred_mode(self) -> ViewMode:
        for mode in _MODE_PREFERENCE:
            if mode in self.modes:
                return mode
        return ViewMode.DETAILS


DEFAULT_CAPABILITIES = ViewCapabilities(
    modes=frozenset(MODE_ORDER),
    grouping=True,
    density=True,
    zoom_modes=frozenset(),
)


@dataclass(frozen=True, slots=True)
class ViewSettings:
    """One tab's snapshot of the display fields.

    Fields the current build cannot apply are still stored: they keep presets
    and the settings file forward-compatible. ``normalized`` is the gate that
    maps a snapshot onto real capabilities.
    """

    view_mode: ViewMode = ViewMode.DETAILS
    grouping: Grouping = Grouping.DATE
    sort_key: SortKey = SortKey.MTIME
    reverse: bool = True  # True = descending, matching the design default
    folders_first: bool = True
    show_hidden: bool = False
    # «Показывать имена целиком» (design/decisions/view/name-ellipsis.md). The flag
    # only affects «Столбцы» and «Значки»; the details table always truncates.
    show_full_names: bool = False
    compact: bool = False
    zoom: int = 50  # 0..100; 50 renders as "100 %"

    def normalized(self, capabilities: ViewCapabilities) -> ViewSettings:
        """Clamp a stored snapshot to what this build can render."""
        mode = (
            self.view_mode
            if self.view_mode in capabilities.modes
            else capabilities.preferred_mode()
        )
        grouping = self.grouping if capabilities.grouping else Grouping.NONE
        zoom = _clamp_zoom(self.zoom)

        return replace(self, view_mode=mode, grouping=grouping, zoom=zoom)

    def merged(self, capabilities: ViewCapabilities, **changes: object) -> ViewSettings:
        """Apply UI changes to a copy and normalize the result."""
        return replace(self, **cast("dict[str, Any]", changes)).normalized(capabilities)

    def to_mapping(self) -> dict[str, object]:
        return {
            "view_mode": self.view_mode.value,
            "grouping": self.grouping.value,
            "sort_key": self.sort_key.value,
            "reverse": self.reverse,
            "folders_first": self.folders_first,
            "show_hidden": self.show_hidden,
            "show_full_names": self.show_full_names,
            "compact": self.compact,
            "zoom": self.zoom,
        }

    @classmethod
    def from_mapping(cls, raw: object) -> ViewSettings:
        """Decode a JSON mapping; never raises on user data."""
        if not isinstance(raw, Mapping):
            return cls()

        defaults = cls()

        return cls(
            view_mode=_enum(ViewMode, raw.get("view_mode"), defaults.view_mode),
            grouping=_enum(Grouping, raw.get("grouping"), defaults.grouping),
            sort_key=_enum(SortKey, raw.get("sort_key"), defaults.sort_key),
            reverse=_bool(raw.get("reverse"), defaults.reverse),
            folders_first=_bool(raw.get("folders_first"), defaults.folders_first),
            show_hidden=_bool(raw.get("show_hidden"), defaults.show_hidden),
            show_full_names=_bool(raw.get("show_full_names"), defaults.show_full_names),
            compact=_bool(raw.get("compact"), defaults.compact),
            zoom=_zoom(raw.get("zoom"), defaults.zoom),
        )


DEFAULT_VIEW_SETTINGS = ViewSettings()


def _clamp_zoom(value: int) -> int:
    return max(0, min(100, value))


# Bound is the plain ``Enum``, not ``StrEnum``: ``SortKey`` is a domain enum
# that lives in core and must stay free of settings-layer types.
EnumT = TypeVar("EnumT", bound=Enum)


def _enum(enum_type: type[EnumT], raw: object, default: EnumT) -> EnumT:
    if isinstance(raw, enum_type):
        return raw
    if isinstance(raw, str):
        try:
            return enum_type(raw)
        except ValueError:
            return default

    return default


def _bool(raw: object, default: bool) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)

    return default


def _zoom(raw: object, default: int) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return default

    # JSON allows NaN and Infinity literals; rounding them raises, and a
    # settings file must never crash the start-up.
    if isinstance(raw, float) and not math.isfinite(raw):
        return default

    return _clamp_zoom(round(raw))
