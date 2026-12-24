"""Last-view persistence: one versioned JSON document in the XDG config dir.

The file holds the display snapshot of the tab that was active when the app
closed, the shared column widths (D30) and the panel layout (D36, D36b). It is
user data, so every failure degrades to defaults instead of raising: the app
must always start (AGENTS §14, §32).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol

from ..i18n import _
from ..paths import SettingsPaths as SettingsPaths
from ..smallfile import read_small_text
from .column_widths import ColumnWidths
from .files import preserve_invalid, write_atomically
from .panels import PanelState
from .places import PlacesState
from .settings import (
    DEFAULT_FILE_ICONS,
    DEFAULT_FOLDER_ICONS,
    DEFAULT_FOLDER_SIZE_DEPTH,
    DEFAULT_INTERFACE_LANGUAGE,
    DEFAULT_LOW_SPACE_THRESHOLD,
    DEFAULT_STARTUP_DIRECTORY,
    DEFAULT_THEME,
    FileIcons,
    FolderIcons,
    FolderSizeDepth,
    InterfaceLanguage,
    StartupDirectory,
    Theme,
    ViewSettings,
    file_icons_from_value,
    folder_icons_from_value,
    folder_size_depth_from_value,
    interface_language_from_value,
    low_space_threshold_from_value,
    startup_directory_from_value,
    theme_from_value,
)
from .window_geometry import WindowGeometry

SCHEMA_VERSION = 2
MAX_DOCUMENT_BYTES = 1 << 20

_LOG = logging.getLogger("volna.display.store")

_READ_FAILED = _("Failed to read settings, using defaults")
_CORRUPT = _("The settings file is corrupted; using defaults")
_NEWER = _("Settings were created by a newer version; defaults are used")
_NOT_A_FILE = _("Settings were not read: not a regular file")
_TOO_LARGE = _("The settings file is too large and was not read")


@dataclass(frozen=True, slots=True)
class SettingsDocument:
    view: ViewSettings | None = None
    # Application appearance, outside the per-tab snapshot and the presets:
    # one choice for the whole app (product/light-theme-switch.md).
    theme: Theme = DEFAULT_THEME
    # Interface language: ``system`` follows the process locale, an explicit
    # ``ru``/``en`` overrides it on the next launch.
    language: InterfaceLanguage = DEFAULT_INTERFACE_LANGUAGE
    # Global table layout, outside the per-tab view snapshot (D30). A file
    # without the key reads as the design defaults.
    columns: ColumnWidths = field(default_factory=ColumnWidths)
    # Window panel layout (visibility and the left section), also outside the
    # per-tab snapshot (D36, D36b).
    panels: PanelState = field(default_factory=PanelState)
    # Which fixed «Места» rows are hidden. Another window-level choice outside
    # the per-tab snapshot (design/decisions/panels/places.md).
    places: PlacesState = field(default_factory=PlacesState)
    # «Иконки типов файлов»: which face a listing paints — our glyphs, the
    # desktop's icons for known types, or those plus the theme's generic
    # fallbacks (design/decisions/view/file-type-icons.md). An application
    # choice like the theme, not a view snapshot: a preset must not repaint
    # every listing's faces. A file without the key reads as the default mode.
    file_icons: FileIcons = DEFAULT_FILE_ICONS
    # «Иконки папок»: our blue folder or the desktop's (folder-icons decision).
    # Independent of the file mode: the folder is the listing's landmark.
    folder_icons: FolderIcons = DEFAULT_FOLDER_ICONS
    # «Свободно<N>»: the GiB threshold at which a device row's free space
    # turns red, chosen in the settings window (panels/device-free-space).
    low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value
    # Which directory a new window opens in. Separate from the view snapshot:
    # a preset must not change where the application starts. Absent or unknown
    # values read as HOME (product/startup-directory.md).
    startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY
    # The active tab's path at close time, used only when startup_directory is
    # LAST and the directory still exists. Stored as text; not a GIO location.
    last_directory: str | None = None
    # Optional directory-size layer: off by default, with a bounded depth.
    # Application-wide, like the startup choice: a preset must not start
    # background walks. Both keys are additive and old files read as off/3.
    folder_size_enabled: bool = False
    folder_size_depth: FolderSizeDepth = DEFAULT_FOLDER_SIZE_DEPTH
    # The main window's size and screen position
    # (design/decisions/platform/window-geometry.md).
    window: WindowGeometry = field(default_factory=WindowGeometry)
    issues: tuple[str, ...] = ()


class ViewSettingsStore(Protocol):
    def load(self) -> SettingsDocument: ...

    def save(
        self,
        view: ViewSettings,
        columns: ColumnWidths,
        panels: PanelState,
        theme: Theme,
        file_icons: FileIcons = DEFAULT_FILE_ICONS,
        folder_icons: FolderIcons = DEFAULT_FOLDER_ICONS,
        low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
        places: PlacesState | None = None,
        startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY,
        last_directory: str | None = None,
        window: WindowGeometry | None = None,
        folder_size_enabled: bool = False,
        folder_size_depth: FolderSizeDepth = DEFAULT_FOLDER_SIZE_DEPTH,
        language: InterfaceLanguage = DEFAULT_INTERFACE_LANGUAGE,
    ) -> bool:
        """Persist the last view, the column widths, the panel layout, the
        theme, both icon modes, the device threshold, the hidden places,
        the startup choice, the folder-size choice and the window geometry;
        ``False`` means the caller stays in memory."""
        ...


class MemoryViewSettingsStore:
    """Fallback store for tests and environments without a config directory."""

    def __init__(
        self,
        view: ViewSettings | None = None,
        columns: ColumnWidths | None = None,
        panels: PanelState | None = None,
        *,
        theme: Theme = DEFAULT_THEME,
        file_icons: FileIcons = DEFAULT_FILE_ICONS,
        folder_icons: FolderIcons = DEFAULT_FOLDER_ICONS,
        low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
        places: PlacesState | None = None,
        issues: tuple[str, ...] = (),
        startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY,
        last_directory: str | None = None,
        window: WindowGeometry | None = None,
        folder_size_enabled: bool = False,
        folder_size_depth: FolderSizeDepth = DEFAULT_FOLDER_SIZE_DEPTH,
        language: InterfaceLanguage = DEFAULT_INTERFACE_LANGUAGE,
    ) -> None:
        self._view = view
        self._columns = columns or ColumnWidths()
        self._panels = panels or PanelState()
        self._theme = theme
        self._file_icons = file_icons
        self._folder_icons = folder_icons
        self._low_space_gib = low_space_gib
        self._places = places if places is not None else PlacesState()
        self._issues = issues
        self._startup_directory = startup_directory
        self._last_directory = last_directory
        self._window = window if window is not None else WindowGeometry()
        self._folder_size_enabled = folder_size_enabled
        self._folder_size_depth = folder_size_depth
        self._language = language

    def load(self) -> SettingsDocument:
        return SettingsDocument(
            view=self._view,
            columns=self._columns,
            panels=self._panels,
            theme=self._theme,
            file_icons=self._file_icons,
            folder_icons=self._folder_icons,
            low_space_gib=self._low_space_gib,
            places=self._places,
            startup_directory=self._startup_directory,
            last_directory=self._last_directory,
            window=self._window,
            folder_size_enabled=self._folder_size_enabled,
            folder_size_depth=self._folder_size_depth,
            language=self._language,
            issues=self._issues,
        )

    def save(
        self,
        view: ViewSettings,
        columns: ColumnWidths,
        panels: PanelState,
        theme: Theme,
        file_icons: FileIcons = DEFAULT_FILE_ICONS,
        folder_icons: FolderIcons = DEFAULT_FOLDER_ICONS,
        low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
        places: PlacesState | None = None,
        startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY,
        last_directory: str | None = None,
        window: WindowGeometry | None = None,
        folder_size_enabled: bool = False,
        folder_size_depth: FolderSizeDepth = DEFAULT_FOLDER_SIZE_DEPTH,
        language: InterfaceLanguage = DEFAULT_INTERFACE_LANGUAGE,
    ) -> bool:
        self._view = view
        self._columns = columns
        self._panels = panels
        self._theme = theme
        self._file_icons = file_icons
        self._folder_icons = folder_icons
        self._low_space_gib = low_space_gib
        self._places = places if places is not None else PlacesState()
        self._startup_directory = startup_directory
        self._last_directory = last_directory
        self._window = window if window is not None else WindowGeometry()
        self._folder_size_enabled = folder_size_enabled
        self._folder_size_depth = folder_size_depth
        self._language = language
        return True


class JsonViewSettingsStore:
    """Atomic JSON store; read/write failures become issues, never exceptions."""

    def __init__(self, paths: SettingsPaths) -> None:
        self._paths = paths
        self._last_payload: str | None = None
        self._discard_invalid_on_save = False
        self._read_only = False

    def load(self) -> SettingsDocument:
        text, problem = read_small_text(self._paths.file, MAX_DOCUMENT_BYTES)
        if problem == "missing":
            return SettingsDocument()
        if problem == "not_regular":
            _LOG.warning("settings are not a regular file: %s", self._paths.file)
            self._discard_invalid_on_save = True
            return SettingsDocument(issues=(_NOT_A_FILE,))
        if problem == "too_large":
            _LOG.warning(
                "settings exceed %s bytes: %s", MAX_DOCUMENT_BYTES, self._paths.file
            )
            self._discard_invalid_on_save = True
            return SettingsDocument(issues=(_TOO_LARGE,))
        if problem == "not_utf8":
            _LOG.warning("settings are not UTF-8 in %s", self._paths.file)
            self._discard_invalid_on_save = True
            return SettingsDocument(issues=(_CORRUPT,))
        if problem == "unreadable":
            _LOG.warning("cannot read %s", self._paths.file)
            return SettingsDocument(issues=(_READ_FAILED,))
        assert text is not None

        try:
            raw = json.loads(text)
        except (ValueError, UnicodeDecodeError) as exc:
            _LOG.warning("invalid settings JSON in %s: %s", self._paths.file, exc)
            self._discard_invalid_on_save = True
            return SettingsDocument(issues=(_CORRUPT,))

        return self._decode(raw)

    def save(
        self,
        view: ViewSettings,
        columns: ColumnWidths,
        panels: PanelState,
        theme: Theme,
        file_icons: FileIcons = DEFAULT_FILE_ICONS,
        folder_icons: FolderIcons = DEFAULT_FOLDER_ICONS,
        low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
        places: PlacesState | None = None,
        startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY,
        last_directory: str | None = None,
        window: WindowGeometry | None = None,
        folder_size_enabled: bool = False,
        folder_size_depth: FolderSizeDepth = DEFAULT_FOLDER_SIZE_DEPTH,
        language: InterfaceLanguage = DEFAULT_INTERFACE_LANGUAGE,
    ) -> bool:
        if self._read_only:
            _LOG.warning("settings are read-only: %s", self._paths.file)
            return False

        payload = _encode(
            view,
            columns,
            panels,
            theme,
            file_icons,
            folder_icons,
            low_space_gib,
            places if places is not None else PlacesState(),
            startup_directory,
            last_directory,
            window if window is not None else WindowGeometry(),
            folder_size_enabled,
            folder_size_depth,
            language,
        )
        if payload == self._last_payload:
            return True

        try:
            self._paths.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError as exc:
            _LOG.warning("cannot create %s: %s", self._paths.directory, exc)
            return False

        try:
            self._preserve_invalid()
            self._write_atomically(payload)
        except (OSError, UnicodeError) as exc:
            # A lone surrogate in a user string survives json.dumps with
            # ensure_ascii=False and fails on the file write; one bad value
            # must not cost the rest of the document (see _encode).
            _LOG.warning("cannot write %s: %s", self._paths.file, exc)
            return False

        self._last_payload = payload
        self._discard_invalid_on_save = False
        return True

    def _decode(self, raw: object) -> SettingsDocument:
        if not isinstance(raw, Mapping):
            _LOG.warning("settings document is not an object: %s", self._paths.file)
            self._discard_invalid_on_save = True
            return SettingsDocument(issues=(_CORRUPT,))

        version = raw.get("schema_version")
        if not isinstance(version, int) or isinstance(version, bool):
            _LOG.warning("settings without schema_version: %s", self._paths.file)
            self._discard_invalid_on_save = True
            return SettingsDocument(issues=(_CORRUPT,))

        if version > SCHEMA_VERSION:
            # Never overwrite a file written by a newer build.
            _LOG.warning("settings schema %s is newer than %s", version, SCHEMA_VERSION)
            self._read_only = True
            return SettingsDocument(issues=(_NEWER,))

        # Theme and the file-icon switch are independent of the view: a file
        # whose view block is missing or unusable still carries the user's
        # appearance choices.
        theme = theme_from_value(raw.get("theme"))
        language = interface_language_from_value(raw.get("language"))
        file_icons = file_icons_from_value(raw.get("file_icons"))
        folder_icons = folder_icons_from_value(raw.get("folder_icons"))
        low_space_gib = low_space_threshold_from_value(raw.get("low_space_gib")).value
        places = PlacesState.from_mapping(raw.get("places"))
        startup_directory = startup_directory_from_value(raw.get("startup_directory"))
        last_directory = raw.get("last_directory")
        if not isinstance(last_directory, str):
            last_directory = None
        folder_size_enabled = raw.get("folder_size_enabled") is True
        folder_size_depth = folder_size_depth_from_value(raw.get("folder_size_depth"))
        window = WindowGeometry.from_mapping(raw.get("window"))
        view_raw = raw.get("view")
        if not isinstance(view_raw, Mapping):
            return SettingsDocument(
                theme=theme,
                columns=ColumnWidths.from_mapping(raw.get("columns")),
                panels=PanelState.from_mapping(raw.get("panels")),
                places=places,
                file_icons=file_icons,
                folder_icons=folder_icons,
                low_space_gib=low_space_gib,
                startup_directory=startup_directory,
                last_directory=last_directory,
                folder_size_enabled=folder_size_enabled,
                folder_size_depth=folder_size_depth,
                window=window,
                language=language,
            )

        return SettingsDocument(
            view=ViewSettings.from_mapping(view_raw, legacy_zoom=version < 2),
            theme=theme,
            columns=ColumnWidths.from_mapping(raw.get("columns")),
            panels=PanelState.from_mapping(raw.get("panels")),
            places=places,
            file_icons=file_icons,
            folder_icons=folder_icons,
            low_space_gib=low_space_gib,
            startup_directory=startup_directory,
            last_directory=last_directory,
            folder_size_enabled=folder_size_enabled,
            folder_size_depth=folder_size_depth,
            window=window,
            language=language,
        )

    def _write_atomically(self, payload: str) -> None:
        write_atomically(self._paths.directory, self._paths.file, payload)

    def _preserve_invalid(self) -> None:
        """Keep a corrupt file instead of silently overwriting user data."""
        if not self._discard_invalid_on_save:
            return

        backup = preserve_invalid(self._paths.file)
        if backup is not None:
            _LOG.warning("preserved invalid settings as %s", backup)


def create_store(paths: SettingsPaths | None) -> ViewSettingsStore:
    if paths is None:
        return MemoryViewSettingsStore(
            issues=(_("Settings directory is unavailable; changes are not saved"),)
        )

    return JsonViewSettingsStore(paths)


def _encode(
    view: ViewSettings,
    columns: ColumnWidths,
    panels: PanelState,
    theme: Theme,
    file_icons: FileIcons,
    folder_icons: FolderIcons,
    low_space_gib: int,
    places: PlacesState,
    startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY,
    last_directory: str | None = None,
    window: WindowGeometry | None = None,
    folder_size_enabled: bool = False,
    folder_size_depth: FolderSizeDepth = DEFAULT_FOLDER_SIZE_DEPTH,
    language: InterfaceLanguage = DEFAULT_INTERFACE_LANGUAGE,
) -> str:
    if last_directory is not None:
        try:
            last_directory.encode("utf-8")
        except UnicodeEncodeError:
            # The config is UTF-8; a directory name that is not (only possible
            # on a file system that allows raw bytes) must not break the whole
            # write, so the path is dropped and the rest of the document stays.
            _LOG.warning(
                "last directory is not UTF-8; not saving it: %r", last_directory
            )
            last_directory = None

    document = {
        "schema_version": SCHEMA_VERSION,
        "theme": theme.id,
        "language": language.value,
        "file_icons": file_icons.value,
        "folder_icons": folder_icons.value,
        "low_space_gib": low_space_gib,
        "view": view.to_mapping(),
        "columns": columns.to_mapping(),
        "panels": panels.to_mapping(),
        "places": places.to_mapping(),
        "startup_directory": startup_directory.value,
        "last_directory": last_directory,
        "folder_size_enabled": folder_size_enabled,
        "folder_size_depth": int(folder_size_depth),
        "window": (window if window is not None else WindowGeometry()).to_mapping(),
    }

    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"
