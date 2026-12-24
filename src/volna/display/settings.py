"""Display settings: what a tab shows and how its listing is ordered.

Pure data, no GTK. A directory tab owns one immutable snapshot; the View
panel edits it through ``DirectoryTab.update_view_settings``.
"""

from __future__ import annotations

import logging
import math
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import Enum, IntEnum, StrEnum
from importlib import resources
from typing import Any, TypeVar, cast

from ..core import SortKey
from ..folder_size import DEFAULT_DEPTH
from ..i18n import _
from .grouping import Grouping
from .zoom import (
    DEFAULT_ZOOM,
    MAX_ZOOM,
    MIN_ZOOM,
    legacy_zoom_percent,
    snap_zoom,
)

_LOG = logging.getLogger("volna.display.theme")

_THEME_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_THEME_FIELDS = frozenset({"id", "label", "dark", "source", "author"})


@dataclass(frozen=True, slots=True)
class ThemeSource:
    """Attribution of an inspired palette, shown next to the theme selector."""

    url: str
    author: str


@dataclass(frozen=True, slots=True)
class Theme:
    """One palette, loaded from ``themes/manifest.toml``.

    ``id`` is both the stored ``settings.json`` value and the stem of
    ``themes/<id>.css``, so a record cannot store one token and load another
    file. The manifest order is the settings-window order; ``source``
    is set only for a palette inspired by an external theme.
    """

    id: str
    label: str
    is_dark: bool
    source: ThemeSource | None = None


class ThemeDataError(ValueError):
    """``themes/manifest.toml`` is not the data the app expects."""


def parse_themes(text: str) -> tuple[Theme, ...]:
    """Decode the manifest; any invalid record raises ``ThemeDataError``.

    The file is static package data, so every rule here is a packaging test
    that runs at import: a typo in a key must not silently drop a property.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ThemeDataError(f"invalid TOML: {exc}") from exc

    unknown = set(data) - {"theme"}
    if unknown:
        raise ThemeDataError(f"unknown top-level keys: {sorted(unknown)}")

    records = data.get("theme")
    if not isinstance(records, list):
        raise ThemeDataError("themes/manifest.toml must contain a [[theme]] list")

    themes: list[Theme] = []
    ids: set[str] = set()
    labels: set[str] = set()
    for number, record in enumerate(records, start=1):
        theme = _parse_theme(number, record)
        if theme.id in ids:
            raise ThemeDataError(f"theme #{number}: duplicate id {theme.id!r}")
        if theme.label in labels:
            raise ThemeDataError(f"theme #{number}: duplicate label {theme.label!r}")
        ids.add(theme.id)
        labels.add(theme.label)
        themes.append(theme)

    if not themes:
        raise ThemeDataError("themes/manifest.toml lists no themes")

    return tuple(themes)


def _parse_theme(number: int, record: object) -> Theme:
    if not isinstance(record, dict):
        raise ThemeDataError(f"theme #{number} is not a table")

    unknown = set(record) - _THEME_FIELDS
    if unknown:
        raise ThemeDataError(f"theme #{number}: unknown keys {sorted(unknown)}")

    theme_id = record.get("id")
    if not isinstance(theme_id, str) or not _THEME_ID.fullmatch(theme_id):
        raise ThemeDataError(f"theme #{number}: id must be lowercase words with dashes")

    label = record.get("label")
    if not isinstance(label, str) or not label.strip():
        raise ThemeDataError(f"theme #{number}: label must be a non-empty string")

    dark = record.get("dark")
    if not isinstance(dark, bool):
        raise ThemeDataError(f"theme #{number}: dark must be true or false")

    source = record.get("source")
    author = record.get("author")
    if (source is None) != (author is None):
        raise ThemeDataError(f"theme #{number}: source and author go together")

    origin = None
    if source is not None:
        if not isinstance(source, str) or not source.strip():
            raise ThemeDataError(f"theme #{number}: source must be a URL")
        if not isinstance(author, str) or not author.strip():
            raise ThemeDataError(f"theme #{number}: author must be a name")
        origin = ThemeSource(source, author)

    return Theme(id=theme_id, label=label, is_dark=dark, source=origin)


def load_themes() -> tuple[Theme, ...]:
    """Read the shipped manifest; a broken file keeps the app usable.

    The manifest travels inside the package, so a failure is a packaging bug
    rather than user input. The app still starts (AGENTS §R-DEGRADE): it logs
    and falls back to the two built-in palettes.
    """
    try:
        text = _manifest_text()
        return parse_themes(text)
    except (OSError, UnicodeDecodeError, ThemeDataError) as exc:
        _LOG.error("cannot load themes/manifest.toml: %s; using the built-in pair", exc)
        return _FALLBACK_THEMES


def _manifest_text() -> str:
    return (
        resources.files("volna")
        .joinpath("themes", "manifest.toml")
        .read_text(encoding="utf-8")
    )


# A missing or broken manifest must not leave the settings window empty.
_FALLBACK_THEMES = (
    Theme("dark", "Dark", True),
    Theme("light", "Light", False),
)

THEMES: tuple[Theme, ...] = load_themes()
THEMES_BY_ID: Mapping[str, Theme] = {theme.id: theme for theme in THEMES}
DEFAULT_THEME = THEMES_BY_ID.get("dark", THEMES[0])


def theme_from_value(raw: object) -> Theme:
    """Decode a stored value; unknown data falls back to the default."""
    if isinstance(raw, str):
        theme = THEMES_BY_ID.get(raw)
        if theme is not None:
            return theme

    return DEFAULT_THEME


class FileIcons(StrEnum):
    """How a listing paints a file's face (an application-wide choice).

    Enum order is the settings-window order: from our own glyphs to the
    desktop icon theme's icons. The middle mode is the default — the desktop's icon for a
    known type, our neutral glyph when the theme only knows the type generically
    (design/decisions/view/file-type-icons.md).
    """

    OWN = "own"
    TYPES = "types"
    ALL = "all"

    @property
    def label(self) -> str:
        """Display name for the settings-window select field."""
        return _FILE_ICONS_LABELS[self]

    @property
    def hint(self) -> str:
        """What the chosen variant means, shown under the field."""
        return _FILE_ICONS_HINTS[self]


_FILE_ICONS_LABELS: dict[FileIcons, str] = {
    FileIcons.OWN: _("Own icons"),
    FileIcons.TYPES: _("Type icons from the system theme"),
    FileIcons.ALL: _("All icons from the system theme"),
}

_FILE_ICONS_HINTS: dict[FileIcons, str] = {
    FileIcons.OWN: (
        _(
            "All files look the same: the type does not affect the icon. Folders and executable files keep their markers."
        )
    ),
    FileIcons.TYPES: (
        _(
            "A file gets its type's icon from the system icon theme. The desktop settings choose that theme; the application theme does not affect it. If the type only has a generic icon, our icon stays."
        )
    ),
    FileIcons.ALL: (
        _(
            "The type's icon, or the theme's generic icon if the system icon theme does not distinguish the type. Unknown files also get an icon from the system theme."
        )
    ),
}

DEFAULT_FILE_ICONS = FileIcons.TYPES


class InterfaceLanguage(StrEnum):
    """Interface language choice (an application-wide setting).

    ``system`` follows the process locale; an explicit choice overrides it and
    takes effect on the next launch because the UI is built in one language.
    """

    SYSTEM = "system"
    RU = "ru"
    EN = "en"

    @property
    def label(self) -> str:
        """Display name for the settings-window select field."""
        return _INTERFACE_LANGUAGE_LABELS[self]

    @property
    def hint(self) -> str:
        """What the chosen variant means, shown under the field."""
        return _INTERFACE_LANGUAGE_HINTS[self]


_INTERFACE_LANGUAGE_LABELS: dict[InterfaceLanguage, str] = {
    InterfaceLanguage.SYSTEM: _("System"),
    InterfaceLanguage.RU: _("Russian"),
    InterfaceLanguage.EN: _("English"),
}

_INTERFACE_LANGUAGE_HINTS: dict[InterfaceLanguage, str] = {
    InterfaceLanguage.SYSTEM: _("Follow the language of the system locale."),
    InterfaceLanguage.RU: _("Russian interface."),
    InterfaceLanguage.EN: _("English interface."),
}

DEFAULT_INTERFACE_LANGUAGE = InterfaceLanguage.SYSTEM
INTERFACE_LANGUAGES = tuple(InterfaceLanguage)


def interface_language_from_value(raw: object) -> InterfaceLanguage:
    """Decode a stored value; absent or unknown values follow the system."""
    if isinstance(raw, str):
        try:
            return InterfaceLanguage(raw)
        except ValueError:
            return DEFAULT_INTERFACE_LANGUAGE

    return DEFAULT_INTERFACE_LANGUAGE


class StartupDirectory(StrEnum):
    """Which directory a new window opens in (an application-wide choice)."""

    HOME = "home"
    LAST = "last"

    @property
    def label(self) -> str:
        """Display name for the settings-window select field."""
        return _STARTUP_DIRECTORY_LABELS[self]

    @property
    def hint(self) -> str:
        """What the chosen variant means, shown under the field."""
        return _STARTUP_DIRECTORY_HINTS[self]


_STARTUP_DIRECTORY_LABELS: dict[StartupDirectory, str] = {
    StartupDirectory.HOME: _("Home folder"),
    StartupDirectory.LAST: _("Last folder"),
}

_STARTUP_DIRECTORY_HINTS: dict[StartupDirectory, str] = {
    StartupDirectory.HOME: _("Each launch opens the home folder."),
    StartupDirectory.LAST: (
        _(
            "Launch opens the folder where the window was closed. If it no longer exists, the home folder opens."
        )
    ),
}

DEFAULT_STARTUP_DIRECTORY = StartupDirectory.HOME


def startup_directory_from_value(raw: object) -> StartupDirectory:
    """Decode a stored value; unknown data falls back to the default."""
    if isinstance(raw, str):
        try:
            return StartupDirectory(raw)
        except ValueError:
            return DEFAULT_STARTUP_DIRECTORY

    return DEFAULT_STARTUP_DIRECTORY


class FolderSizeDepth(IntEnum):
    """How many directory levels below the measured folder the walk enters.

    Stored in ``settings.json`` as an integer, so the file stays readable and
    old builds ignore the additive key. The choices are a bounded policy, not
    an open number: every extra level multiplies the background work, and the
    value is a display/performance trade-off with a visible hint.
    """

    ONE = 1
    TWO = 2
    THREE = 3
    FOUR = 4
    FIVE = 5

    @classmethod
    def from_value(cls, raw: object) -> FolderSizeDepth:
        """Decode a stored depth; junk falls back to the default."""
        if isinstance(raw, bool) or not isinstance(raw, int):
            return cls(DEFAULT_DEPTH)
        try:
            return cls(raw)
        except ValueError:
            return cls(DEFAULT_DEPTH)


DEFAULT_FOLDER_SIZE_DEPTH = FolderSizeDepth(DEFAULT_DEPTH)
FOLDER_SIZE_DEPTHS = tuple(FolderSizeDepth)


def folder_size_depth_from_value(raw: object) -> FolderSizeDepth:
    """Decode the stored depth, keeping the settings module's naming."""
    return FolderSizeDepth.from_value(raw)


class FolderIcons(StrEnum):
    """Where a directory's face comes from (an application-wide choice).

    Independent of :class:`FileIcons`: the folder is the listing's landmark,
    so taking it from the desktop icon theme is a separate decision
    (design/decisions/view/folder-icons.md).
    """

    OWN = "own"
    THEME = "theme"

    @property
    def label(self) -> str:
        """Display name for the settings-window select field."""
        return _FOLDER_ICONS_LABELS[self]

    @property
    def hint(self) -> str:
        """What the chosen variant means, shown under the field."""
        return _FOLDER_ICONS_HINTS[self]


_FOLDER_ICONS_LABELS: dict[FolderIcons, str] = {
    FolderIcons.OWN: _("Own icons"),
    FolderIcons.THEME: _("Icons from the system theme"),
}

_FOLDER_ICONS_HINTS: dict[FolderIcons, str] = {
    FolderIcons.OWN: _("All folders are drawn with the application's blue icon."),
    FolderIcons.THEME: (
        _(
            "A folder gets its icon from the system icon theme (chosen in the desktop settings), and the folder preview is drawn over it. If the theme has no folder icon, our icon stays."
        )
    ),
}

DEFAULT_FOLDER_ICONS = FolderIcons.OWN


# Free space below this many bytes turns the number red in the devices panel.
# A volume smaller than the threshold compares against 10 % of its capacity
# instead, so a small card is not permanently red (panels/device-free-space).
class LowSpaceThreshold(IntEnum):
    """Presets for the free-space number's red threshold, in GiB.

    Stored in ``settings.json`` as GiB: a small integer a user can edit, not a
    byte count that only code can read. Enum order is the settings-window order.
    """

    ONE = 1
    FIVE = 5
    TEN = 10
    TWENTY = 20
    FIFTY = 50
    HUNDRED = 100

    @property
    def label(self) -> str:
        """Display name of the choice, e.g. «10 ГиБ»."""
        return _("%(value)d GiB") % {"value": self.value}

    @property
    def hint(self) -> str:
        """Explanation of what the choice means for the device list."""
        return _(
            "The free space number in the Devices list turns red when at most %(value)d GiB is free. A volume whose capacity does not exceed the threshold is compared with 10 %% of its capacity."
        ) % {"value": self.value}

    @classmethod
    def from_value(cls, raw: object) -> LowSpaceThreshold:
        """Decode a stored GiB value; junk falls back to 10 GiB."""
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return cls.TEN
        if isinstance(raw, float) and not math.isfinite(raw):
            return cls.TEN
        try:
            return cls(round(raw))
        except ValueError:
            return cls.TEN


DEFAULT_LOW_SPACE_THRESHOLD = LowSpaceThreshold.TEN
LOW_SPACE_THRESHOLDS = tuple(LowSpaceThreshold)
# A volume no larger than the threshold compares against this share of
# capacity, so a small card is not permanently red (panels/device-free-space).
_SMALL_VOLUME_SHARE = 0.10


# Free space at or below the threshold turns the number red in the devices panel.
def low_space_threshold_from_value(raw: object) -> LowSpaceThreshold:
    """Decode the stored threshold, keeping the settings module's naming."""
    return LowSpaceThreshold.from_value(raw)


def is_low_space(free: int, total: int, gib: int) -> bool:
    """Whether free space is low against a threshold given in GiB.

    A volume whose capacity does not exceed the threshold compares against 10 %
    of its capacity. Without that branch a volume exactly at the threshold would
    count its whole capacity as low, so it could never leave the red state.
    """
    threshold = gib * 1024**3
    effective = int(total * _SMALL_VOLUME_SHARE) if total <= threshold else threshold
    return free <= effective


def folder_icons_from_value(raw: object) -> FolderIcons:
    """Decode a stored value; unknown data falls back to the default."""
    if isinstance(raw, str):
        try:
            return FolderIcons(raw)
        except ValueError:
            return DEFAULT_FOLDER_ICONS

    return DEFAULT_FOLDER_ICONS


def file_icons_from_value(raw: object) -> FileIcons:
    """Decode a stored value; unknown data falls back to the default.

    A boolean is the first build's switch (``true`` meant type icons), so a
    settings file written by it still reads instead of resetting the choice.
    """
    if isinstance(raw, bool):
        return FileIcons.TYPES if raw else FileIcons.OWN

    if isinstance(raw, str):
        try:
            return FileIcons(raw)
        except ValueError:
            return DEFAULT_FILE_ICONS

    return DEFAULT_FILE_ICONS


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
    ViewMode.DETAILS: _("Details"),
    ViewMode.COLUMNS: _("Columns"),
    ViewMode.ICONS: _("Icons"),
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
    zoom_modes: frozenset[ViewMode]

    def preferred_mode(self) -> ViewMode:
        for mode in _MODE_PREFERENCE:
            if mode in self.modes:
                return mode
        return ViewMode.DETAILS


DEFAULT_CAPABILITIES = ViewCapabilities(
    modes=frozenset(MODE_ORDER),
    grouping=True,
    zoom_modes=frozenset({ViewMode.ICONS, ViewMode.COLUMNS}),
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
    # «Папки отдельной группой» (design/decisions/product/group-folders.md,
    # issue #93): off — folders follow the grouping criterion like files; on —
    # every folder is one leading «Папки» group. Does not apply to «Без
    # группировки»; the stored value stays and the panel disables the control.
    group_folders: bool = False
    sort_key: SortKey = SortKey.MTIME
    reverse: bool = True  # True = descending, matching the design default
    folders_first: bool = True
    show_hidden: bool = False
    # «Показывать имена целиком» (design/decisions/view/name-ellipsis.md). The flag
    # only affects «Столбцы» and «Значки»; the details table always truncates.
    show_full_names: bool = False
    # «Превью файлов и папок» (design/decisions/view/thumbnails.md and
    # design/decisions/view/folder-thumbnails.md): the glyph is replaced by the
    # file's or folder's preview in «Значках» и «Столбцах». On by default — the
    # glyph is painted first, so a preview that never comes costs a queue slot,
    # not a blank tile.
    show_thumbnails: bool = True
    # «Масштаб» (design/decisions/view/content-zoom-max.md): the percentage
    # itself, 50..200 %, where 100 renders the reference size.
    zoom: int = DEFAULT_ZOOM

    def normalized(self, capabilities: ViewCapabilities) -> ViewSettings:
        """Clamp a stored snapshot to what this build can render."""
        mode = (
            self.view_mode
            if self.view_mode in capabilities.modes
            else capabilities.preferred_mode()
        )
        grouping = self.grouping if capabilities.grouping else Grouping.NONE
        zoom = snap_zoom(self.zoom)

        return replace(self, view_mode=mode, grouping=grouping, zoom=zoom)

    def merged(self, capabilities: ViewCapabilities, **changes: object) -> ViewSettings:
        """Apply UI changes to a copy and normalize the result."""
        return replace(self, **cast("dict[str, Any]", changes)).normalized(capabilities)

    def to_mapping(self) -> dict[str, object]:
        return {
            "view_mode": self.view_mode.value,
            "grouping": self.grouping.value,
            "group_folders": self.group_folders,
            "sort_key": self.sort_key.value,
            "reverse": self.reverse,
            "folders_first": self.folders_first,
            "show_hidden": self.show_hidden,
            "show_full_names": self.show_full_names,
            "show_thumbnails": self.show_thumbnails,
            "zoom": self.zoom,
        }

    @classmethod
    def from_mapping(cls, raw: object, *, legacy_zoom: bool = False) -> ViewSettings:
        """Decode a JSON mapping; never raises on user data.

        ``legacy_zoom`` selects the schema-1 zoom scale (0..100, 50 = 100 %);
        the stores pass it for documents written before schema 2.
        """
        if not isinstance(raw, Mapping):
            return cls()

        defaults = cls()

        return cls(
            view_mode=_enum(ViewMode, raw.get("view_mode"), defaults.view_mode),
            grouping=_enum(Grouping, raw.get("grouping"), defaults.grouping),
            group_folders=_bool(raw.get("group_folders"), defaults.group_folders),
            sort_key=_enum(SortKey, raw.get("sort_key"), defaults.sort_key),
            reverse=_bool(raw.get("reverse"), defaults.reverse),
            folders_first=_bool(raw.get("folders_first"), defaults.folders_first),
            show_hidden=_bool(raw.get("show_hidden"), defaults.show_hidden),
            show_full_names=_bool(raw.get("show_full_names"), defaults.show_full_names),
            show_thumbnails=_bool(raw.get("show_thumbnails"), defaults.show_thumbnails),
            zoom=_read_zoom(raw, defaults.zoom, legacy=legacy_zoom),
        )


DEFAULT_VIEW_SETTINGS = ViewSettings()


def _clamp_zoom(value: int) -> int:
    return max(MIN_ZOOM, min(MAX_ZOOM, value))


def _read_zoom(raw: Mapping[object, object], default: int, *, legacy: bool) -> int:
    """Read ``zoom`` in the current percent scale or in the schema-1 scale."""
    if not legacy:
        return _zoom(raw.get("zoom"), default)

    # Only the zoom scale changed. The removed ``compact`` flag is not
    # migrated: the dense layout is gone and its preference has no successor.
    old = max(0, min(100, _zoom_number(raw.get("zoom"), 50)))

    return legacy_zoom_percent(old)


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
    return _clamp_zoom(_zoom_number(raw, default))


def _zoom_number(raw: object, default: int) -> int:
    """A finite, rounded number; junk falls back to ``default``."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return default

    # JSON allows NaN and Infinity literals; rounding them raises, and a
    # settings file must never crash the start-up.
    if isinstance(raw, float) and not math.isfinite(raw):
        return default

    return round(raw)
