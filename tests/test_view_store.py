"""Pure tests for the last-view store; see design/view-panel.md §4.2, §5."""

import json
import os
import tempfile
import time
from pathlib import Path

import pytest

from volna.core import SortKey
from volna.display import (
    DATE_MIN_WIDTH,
    DEFAULT_FILE_ICONS,
    DEFAULT_FOLDER_ICONS,
    DEFAULT_INTERFACE_LANGUAGE,
    DEFAULT_LOW_SPACE_THRESHOLD,
    LOW_SPACE_THRESHOLDS,
    SCHEMA_VERSION,
    THEMES,
    THEMES_BY_ID,
    ColumnWidths,
    FileIcons,
    FolderIcons,
    Grouping,
    InterfaceLanguage,
    JsonViewSettingsStore,
    MemoryViewSettingsStore,
    PanelState,
    PlacesState,
    SettingsPaths,
    Theme,
    ViewMode,
    ViewSettings,
    create_store,
)

DARK = THEMES_BY_ID["dark"]
LIGHT = THEMES_BY_ID["light"]

RUNNING_AS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


def _paths(tmp_path: Path) -> SettingsPaths:
    directory = tmp_path / "volna"
    return SettingsPaths(directory=directory, file=directory / "settings.json")


def _write_document(paths: SettingsPaths, document: object) -> None:
    paths.directory.mkdir(parents=True, exist_ok=True)
    paths.file.write_text(json.dumps(document), encoding="utf-8")


def test_default_paths_prefer_xdg_config_home() -> None:
    paths = SettingsPaths.default({"XDG_CONFIG_HOME": "/xdg", "HOME": "/home/frimm"})

    assert paths == SettingsPaths(
        directory=Path("/xdg/volna"), file=Path("/xdg/volna/settings.json")
    )


def test_default_paths_fall_back_to_home() -> None:
    paths = SettingsPaths.default({"HOME": "/home/frimm"})

    assert paths == SettingsPaths(
        directory=Path("/home/frimm/.config/volna"),
        file=Path("/home/frimm/.config/volna/settings.json"),
    )


def test_default_paths_are_none_without_xdg_or_home() -> None:
    assert SettingsPaths.default({}) is None


def test_default_paths_read_the_process_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    paths = SettingsPaths.default()

    assert paths == SettingsPaths(
        directory=tmp_path / "xdg" / "volna",
        file=tmp_path / "xdg" / "volna" / "settings.json",
    )

    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.delenv("HOME")

    assert SettingsPaths.default() is None


def test_missing_file_returns_defaults_without_creating_it(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    document = JsonViewSettingsStore(paths).load()

    assert document.view is None
    assert document.issues == ()
    assert not paths.directory.exists()


def test_round_trip_keeps_the_full_snapshot(tmp_path: Path) -> None:
    # Unsupported-by-V1 values must survive storage: presets and the file are
    # forward-compatible, normalization belongs to the tab layer.
    settings = ViewSettings(
        view_mode=ViewMode.COLUMNS,
        grouping=Grouping.NONE,
        sort_key=SortKey.NAME,
        reverse=False,
        folders_first=False,
        show_hidden=True,
        show_full_names=True,
        zoom=140,
    )
    columns = ColumnWidths(size=120, date=200)
    panels = PanelState(
        left_open=False,
        left_section="devices",
        bottom_open=True,
        left_width=320,
        bottom_height=200,
    )
    paths = _paths(tmp_path)

    assert JsonViewSettingsStore(paths).save(settings, columns, panels, DARK) is True

    document = JsonViewSettingsStore(paths).load()
    assert document.view == settings
    assert document.columns == columns
    assert document.panels == panels
    assert document.issues == ()

    text = paths.file.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert json.loads(text) == {
        "schema_version": SCHEMA_VERSION,
        "theme": "dark",
        "language": "system",
        "file_icons": "types",
        "folder_icons": "own",
        "low_space_gib": DEFAULT_LOW_SPACE_THRESHOLD.value,
        "view": settings.to_mapping(),
        "columns": {"size": 120, "date": 200},
        "panels": {
            "left_open": False,
            "left_section": "devices",
            "bottom_open": True,
            "left_width": 320,
            "bottom_height": 200,
        },
        "places": {
            "hidden": [],
            "groups": {"bookmarks": True, "devices": True, "network": True},
        },
        "startup_directory": "home",
        "last_directory": None,
        "folder_size_enabled": False,
        "folder_size_depth": 3,
        "window": {"width": 1440, "height": 900, "x": None, "y": None},
    }


def test_theme_round_trips_as_an_application_setting(tmp_path: Path) -> None:
    """The theme is app-wide: it lives next to the view, not inside it."""
    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(), ColumnWidths(), PanelState(), LIGHT
        )
        is True
    )

    assert JsonViewSettingsStore(paths).load().theme is LIGHT
    assert json.loads(paths.file.read_text(encoding="utf-8"))["theme"] == "light"


@pytest.mark.parametrize(
    "language", list(InterfaceLanguage), ids=[lang.value for lang in InterfaceLanguage]
)
def test_language_round_trips_as_an_application_setting(
    tmp_path: Path, language: InterfaceLanguage
) -> None:
    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(),
            ColumnWidths(),
            PanelState(),
            DARK,
            language=language,
        )
        is True
    )

    assert JsonViewSettingsStore(paths).load().language is language
    assert json.loads(paths.file.read_text(encoding="utf-8"))["language"] == (
        language.value
    )


@pytest.mark.parametrize("raw", ["fr", "", 1, None, [], {}])
def test_unusable_language_degrades_to_system(tmp_path: Path, raw: object) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {"schema_version": SCHEMA_VERSION, "view": {}, "language": raw},
    )

    assert JsonViewSettingsStore(paths).load().language is DEFAULT_INTERFACE_LANGUAGE


def test_a_file_without_language_follows_the_system(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(paths, {"schema_version": SCHEMA_VERSION, "view": {}})

    assert JsonViewSettingsStore(paths).load().language is DEFAULT_INTERFACE_LANGUAGE


def test_the_memory_store_carries_the_language() -> None:
    store = MemoryViewSettingsStore(language=InterfaceLanguage.RU)

    assert store.load().language is InterfaceLanguage.RU

    assert (
        store.save(
            ViewSettings(),
            ColumnWidths(),
            PanelState(),
            DARK,
            language=InterfaceLanguage.EN,
        )
        is True
    )
    assert store.load().language is InterfaceLanguage.EN


@pytest.mark.parametrize("theme", THEMES, ids=[theme.id for theme in THEMES])
def test_every_theme_round_trips_as_an_application_setting(
    tmp_path: Path, theme: Theme
) -> None:
    """The settings file carries the palette as a plain value, whatever it is."""
    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(), ColumnWidths(), PanelState(), theme
        )
        is True
    )

    assert JsonViewSettingsStore(paths).load().theme is theme
    assert json.loads(paths.file.read_text(encoding="utf-8"))["theme"] == theme.id


def test_file_icons_round_trip_as_an_application_setting(tmp_path: Path) -> None:
    """The mode is app-wide: it lives next to the view, not inside it."""
    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(),
            ColumnWidths(),
            PanelState(),
            LIGHT,
            file_icons=FileIcons.ALL,
        )
        is True
    )

    document = JsonViewSettingsStore(paths).load()

    assert document.file_icons is FileIcons.ALL
    assert json.loads(paths.file.read_text(encoding="utf-8"))["file_icons"] == "all"


@pytest.mark.parametrize(
    "mode", list(FileIcons), ids=[mode.value for mode in FileIcons]
)
def test_every_file_icon_mode_round_trips(tmp_path: Path, mode: FileIcons) -> None:
    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(), ColumnWidths(), PanelState(), DARK, file_icons=mode
        )
        is True
    )

    assert JsonViewSettingsStore(paths).load().file_icons is mode


@pytest.mark.parametrize(
    "threshold", LOW_SPACE_THRESHOLDS, ids=[str(t.value) for t in LOW_SPACE_THRESHOLDS]
)
def test_low_space_threshold_round_trips_as_an_application_setting(
    tmp_path: Path, threshold
) -> None:
    """The chosen threshold is app-wide and survives a store round trip."""
    from volna.display import LowSpaceThreshold

    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(),
            ColumnWidths(),
            PanelState(),
            DARK,
            low_space_gib=threshold.value,
        )
        is True
    )

    document = JsonViewSettingsStore(paths).load()
    assert LowSpaceThreshold(document.low_space_gib) is threshold
    assert json.loads(paths.file.read_text(encoding="utf-8"))["low_space_gib"] == (
        threshold.value
    )


def test_missing_or_invalid_low_space_threshold_reads_as_default(
    tmp_path: Path,
) -> None:
    """An additive key needs no migration; junk falls back to 10 GiB."""
    paths = _paths(tmp_path)
    for raw in ({}, {"low_space_gib": "20"}, {"low_space_gib": True}):
        _write_document(paths, {"schema_version": SCHEMA_VERSION, **raw})
        assert (
            JsonViewSettingsStore(paths).load().low_space_gib
            == DEFAULT_LOW_SPACE_THRESHOLD.value
        )


def test_folder_icons_round_trip_as_an_application_setting(tmp_path: Path) -> None:
    """Folders are a second, independent switch: own or the desktop's icon."""
    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(),
            ColumnWidths(),
            PanelState(),
            DARK,
            FileIcons.TYPES,
            FolderIcons.THEME,
        )
        is True
    )

    document = JsonViewSettingsStore(paths).load()

    assert document.folder_icons is FolderIcons.THEME
    assert json.loads(paths.file.read_text(encoding="utf-8"))["folder_icons"] == "theme"


@pytest.mark.parametrize(
    "mode", list(FolderIcons), ids=[mode.value for mode in FolderIcons]
)
def test_every_folder_icon_mode_round_trips(tmp_path: Path, mode: FolderIcons) -> None:
    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(),
            ColumnWidths(),
            PanelState(),
            DARK,
            FileIcons.TYPES,
            mode,
        )
        is True
    )

    assert JsonViewSettingsStore(paths).load().folder_icons is mode


def test_a_file_without_folder_icons_reads_as_the_default(tmp_path: Path) -> None:
    """The key is newer than the settings file: no migration."""
    paths = _paths(tmp_path)
    _write_document(paths, {"schema_version": SCHEMA_VERSION, "view": {}})

    assert JsonViewSettingsStore(paths).load().folder_icons is DEFAULT_FOLDER_ICONS


@pytest.mark.parametrize("raw", ["theme!", "files", 0, 1, None, [], {}])
def test_unusable_folder_icons_degrade_to_the_default(
    tmp_path: Path, raw: object
) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths, {"schema_version": SCHEMA_VERSION, "view": {}, "folder_icons": raw}
    )

    assert JsonViewSettingsStore(paths).load().folder_icons is DEFAULT_FOLDER_ICONS


def test_the_memory_store_carries_the_folder_icon_mode() -> None:
    store = MemoryViewSettingsStore()

    assert store.load().folder_icons is DEFAULT_FOLDER_ICONS

    assert (
        store.save(
            ViewSettings(),
            ColumnWidths(),
            PanelState(),
            DARK,
            FileIcons.TYPES,
            FolderIcons.THEME,
        )
        is True
    )
    assert store.load().folder_icons is FolderIcons.THEME


def test_a_file_without_file_icons_reads_as_the_default(tmp_path: Path) -> None:
    """The key is newer than the first settings file: no migration."""
    paths = _paths(tmp_path)
    _write_document(paths, {"schema_version": SCHEMA_VERSION, "view": {}})

    assert JsonViewSettingsStore(paths).load().file_icons is DEFAULT_FILE_ICONS


@pytest.mark.parametrize("raw", ["off", "themes", 0, 1, None, [], {}])
def test_unusable_file_icons_degrade_to_the_default(
    tmp_path: Path, raw: object
) -> None:
    """A file is user data: an unknown value is the default, never a crash."""
    paths = _paths(tmp_path)
    _write_document(
        paths, {"schema_version": SCHEMA_VERSION, "view": {}, "file_icons": raw}
    )

    assert JsonViewSettingsStore(paths).load().file_icons is DEFAULT_FILE_ICONS


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(True, FileIcons.TYPES), (False, FileIcons.OWN)],
    ids=["true", "false"],
)
def test_the_early_boolean_switch_still_reads(
    tmp_path: Path, raw: bool, expected: FileIcons
) -> None:
    """The first build stored a boolean; its choice survives the enum."""
    paths = _paths(tmp_path)
    _write_document(
        paths, {"schema_version": SCHEMA_VERSION, "view": {}, "file_icons": raw}
    )

    assert JsonViewSettingsStore(paths).load().file_icons is expected


def test_the_memory_store_carries_the_file_icon_mode() -> None:
    store = MemoryViewSettingsStore()

    assert store.load().file_icons is DEFAULT_FILE_ICONS

    assert (
        store.save(ViewSettings(), ColumnWidths(), PanelState(), DARK, FileIcons.OWN)
        is True
    )
    assert store.load().file_icons is FileIcons.OWN


def test_a_file_without_theme_opens_in_the_dark_theme(tmp_path: Path) -> None:
    """The theme key is newer than the first settings file: no migration."""
    paths = _paths(tmp_path)
    _write_document(paths, {"schema_version": SCHEMA_VERSION, "view": {}})

    assert JsonViewSettingsStore(paths).load().theme is DARK


def test_unknown_theme_degrades_to_dark(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths, {"schema_version": SCHEMA_VERSION, "theme": "sepia", "view": {}}
    )

    assert JsonViewSettingsStore(paths).load().theme is DARK


def test_a_file_without_show_full_names_reads_as_cut(tmp_path: Path) -> None:
    """An old settings file is not a migration: the missing field is «резать»."""
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": SCHEMA_VERSION,
            "view": {"view_mode": "columns", "sort_key": "name"},
        },
    )

    view = JsonViewSettingsStore(paths).load().view

    assert view is not None
    assert view.show_full_names is False
    assert view.view_mode is ViewMode.COLUMNS
    assert view.sort_key is SortKey.NAME


def test_a_file_without_group_folders_reads_as_mixed(tmp_path: Path) -> None:
    """The flag is additive; an old file keeps grouping folders with files."""
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": 2,
            "view": {"grouping": "size", "folders_first": False},
        },
    )

    view = JsonViewSettingsStore(paths).load().view

    assert view is not None
    assert view.grouping is Grouping.SIZE
    assert view.folders_first is False
    assert view.group_folders is False


def test_a_file_without_columns_reads_the_design_defaults(tmp_path: Path) -> None:
    """The column widths are newer than the first settings file: no migration."""
    paths = _paths(tmp_path)
    _write_document(
        paths, {"schema_version": SCHEMA_VERSION, "view": {"sort_key": "name"}}
    )

    document = JsonViewSettingsStore(paths).load()

    assert document.columns == ColumnWidths()
    assert (document.columns.size, document.columns.date) == (96, 168)


def test_a_file_without_panels_opens_both_panels(tmp_path: Path) -> None:
    """Panel visibility is newer than the first settings file: no migration."""
    paths = _paths(tmp_path)
    _write_document(
        paths, {"schema_version": SCHEMA_VERSION, "view": {"sort_key": "name"}}
    )

    document = JsonViewSettingsStore(paths).load()

    assert document.panels == PanelState()


def test_unusable_panels_degrade_to_the_defaults(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": SCHEMA_VERSION,
            "view": {},
            "panels": {
                "left_open": "yes",
                "left_section": "recent",
                "bottom_open": False,
            },
        },
    )

    panels = JsonViewSettingsStore(paths).load().panels

    assert panels.left_open is True  # unusable type: the design default
    assert panels.left_section == "places"  # unknown section: the default
    assert panels.bottom_open is False


def test_non_finite_numbers_never_crash_the_load(tmp_path: Path) -> None:
    """JSON allows NaN and Infinity literals: rounding them would raise."""
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": SCHEMA_VERSION,
            "view": {"zoom": float("nan"), "sort_key": "name"},
            "columns": {"size": float("inf"), "date": float("-inf")},
        },
    )

    document = JsonViewSettingsStore(paths).load()

    assert document.view is not None
    assert document.view.zoom == 100
    assert document.view.sort_key is SortKey.NAME
    assert document.columns == ColumnWidths()


def test_unusable_columns_degrade_and_clamp(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": SCHEMA_VERSION,
            "view": {},
            "columns": {"size": "wide", "date": -5},
        },
    )

    columns = JsonViewSettingsStore(paths).load().columns

    assert columns.size == 96  # unusable type: the design default
    assert columns.date == DATE_MIN_WIDTH  # out of range: clamped


def test_save_creates_the_settings_directory(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert not paths.directory.exists()

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(), ColumnWidths(), PanelState(), DARK
        )
        is True
    )

    assert paths.directory.is_dir()


def test_corrupt_json_degrades_and_is_preserved_on_next_save(tmp_path: Path) -> None:
    corrupt = b'{"schema_version": 1, "view": '
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    paths.file.write_bytes(corrupt)

    store = JsonViewSettingsStore(paths)
    document = store.load()

    assert document.view is None
    assert document.issues
    assert paths.file.read_bytes() == corrupt

    replacement = ViewSettings(sort_key=SortKey.NAME, zoom=80)
    assert store.save(replacement, ColumnWidths(), PanelState(), DARK) is True

    backups = list(paths.directory.glob("settings.json.invalid-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == corrupt
    assert JsonViewSettingsStore(paths).load().view == replacement


@pytest.mark.parametrize("raw", ["null", "[]", '"text"', "42", "{oops"])
def test_non_object_document_is_an_issue(tmp_path: Path, raw: str) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    paths.file.write_text(raw, encoding="utf-8")

    document = JsonViewSettingsStore(paths).load()

    assert document.view is None
    assert document.issues
    assert paths.file.read_text(encoding="utf-8") == raw


@pytest.mark.parametrize(
    "document",
    [
        {"view": {}},
        {"schema_version": None, "view": {}},
        {"schema_version": True, "view": {}},
        {"schema_version": "1", "view": {}},
    ],
)
def test_missing_or_non_int_schema_version_is_an_issue(
    tmp_path: Path, document: object
) -> None:
    paths = _paths(tmp_path)
    _write_document(paths, document)

    result = JsonViewSettingsStore(paths).load()

    assert result.view is None
    assert result.issues


def test_newer_schema_degrades_to_defaults(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths, {"schema_version": SCHEMA_VERSION + 1, "view": {"sort_key": "name"}}
    )
    before = paths.file.read_bytes()

    document = JsonViewSettingsStore(paths).load()

    assert document.view is None
    assert document.issues
    assert paths.file.read_bytes() == before


def test_broken_field_falls_back_while_others_survive(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": SCHEMA_VERSION,
            "view": {
                "view_mode": "gallery",
                "grouping": "date",
                "sort_key": "name",
                "reverse": False,
                "show_hidden": "yes",
                "zoom": 999,
            },
        },
    )

    view = JsonViewSettingsStore(paths).load().view

    assert view == ViewSettings(
        view_mode=ViewMode.DETAILS,
        grouping=Grouping.DATE,
        sort_key=SortKey.NAME,
        reverse=False,
        show_hidden=False,
        zoom=200,
    )


def test_a_schema_one_view_migrates_to_percent_zoom(tmp_path: Path) -> None:
    """The old 0..100 ladder becomes 80..120 %; ``compact`` has no effect."""
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": 1,
            "view": {"view_mode": "columns", "compact": True, "zoom": 50},
        },
    )

    view = JsonViewSettingsStore(paths).load().view

    assert view is not None
    assert view.zoom == 100


def test_a_schema_one_zoom_without_density_keeps_its_percent(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": 1,
            "view": {"view_mode": "icons", "zoom": 75},
        },
    )

    view = JsonViewSettingsStore(paths).load().view

    assert view is not None
    assert view.zoom == 110


def test_the_store_writes_the_percent_schema(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(), ColumnWidths(), PanelState(), DARK
        )
        is True
    )

    document = json.loads(paths.file.read_text(encoding="utf-8"))
    assert document["schema_version"] == 2
    assert document["view"]["zoom"] == 100


def test_save_is_atomic_and_leaves_no_temporary_files(tmp_path: Path) -> None:
    paths = _paths(tmp_path)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(), ColumnWidths(), PanelState(), DARK
        )
        is True
    )

    assert sorted(entry.name for entry in paths.directory.iterdir()) == [
        "settings.json"
    ]


def test_save_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _paths(tmp_path)
    store = JsonViewSettingsStore(paths)
    settings = ViewSettings(sort_key=SortKey.NAME)
    writes: list[str] = []
    real_mkstemp = tempfile.mkstemp

    def counting_mkstemp(*args: object, **kwargs: object) -> tuple[int, str]:
        writes.append("write")
        return real_mkstemp(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(tempfile, "mkstemp", counting_mkstemp)

    assert store.save(settings, ColumnWidths(), PanelState(), DARK) is True
    payload = paths.file.read_bytes()
    modified = paths.file.stat().st_mtime_ns
    time.sleep(0.02)

    assert store.save(settings, ColumnWidths(), PanelState(), DARK) is True

    assert paths.file.read_bytes() == payload
    assert paths.file.stat().st_mtime_ns == modified
    assert writes == ["write"]


@pytest.mark.skipif(RUNNING_AS_ROOT, reason="root ignores directory permissions")
def test_read_only_directory_saves_nothing_but_still_loads(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    settings = ViewSettings(sort_key=SortKey.SIZE, zoom=130)
    assert (
        JsonViewSettingsStore(paths).save(settings, ColumnWidths(), PanelState(), DARK)
        is True
    )
    before = paths.file.read_bytes()
    os.chmod(paths.directory, 0o500)

    try:
        assert JsonViewSettingsStore(paths).load().view == settings
        assert (
            JsonViewSettingsStore(paths).save(
                ViewSettings(), ColumnWidths(), PanelState(), DARK
            )
            is False
        )
        assert paths.file.read_bytes() == before
    finally:
        os.chmod(paths.directory, 0o700)


def test_unreadable_file_reports_an_issue(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.file.mkdir(parents=True)

    document = JsonViewSettingsStore(paths).load()

    assert document.view is None
    assert document.issues


def test_non_regular_settings_file_is_not_read(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    os.mkfifo(paths.file)

    document = JsonViewSettingsStore(paths).load()

    assert document.view is None
    assert "не обычный файл" in document.issues[0]


def test_huge_settings_file_is_not_parsed(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    paths.file.write_text("{" + " " * ((1 << 20) + 1) + "}", encoding="utf-8")

    document = JsonViewSettingsStore(paths).load()

    assert document.view is None
    assert "слишком большой" in document.issues[0]


def test_memory_store_round_trip() -> None:
    initial = ViewSettings(sort_key=SortKey.NAME, show_hidden=True)
    store = MemoryViewSettingsStore(initial, issues=("note",))

    assert store.load().view == initial
    assert store.load().panels == PanelState()
    assert store.load().issues == ("note",)

    replacement = ViewSettings(zoom=120)
    panels = PanelState(left_open=False, left_section="history", bottom_open=True)
    assert store.save(replacement, ColumnWidths(), panels, LIGHT) is True
    assert store.load().view == replacement
    assert store.load().panels == panels
    assert store.load().theme is LIGHT
    assert store.load().issues == ("note",)


def test_create_store_without_paths_returns_memory_store() -> None:
    store = create_store(None)

    assert isinstance(store, MemoryViewSettingsStore)
    assert store.load().issues
    assert (
        store.save(
            ViewSettings(sort_key=SortKey.SIZE),
            ColumnWidths(),
            PanelState(),
            DARK,
        )
        is True
    )
    assert store.load().view == ViewSettings(sort_key=SortKey.SIZE)


def test_create_store_with_paths_returns_json_store(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    settings = ViewSettings(view_mode=ViewMode.ICONS, zoom=140)
    store = create_store(paths)

    assert isinstance(store, JsonViewSettingsStore)
    assert store.save(settings, ColumnWidths(), PanelState(), DARK) is True
    assert JsonViewSettingsStore(paths).load().view == settings


# --- Known implementation bugs, kept as failing reproductions -----------------
# These tests state the contract from design/view-panel.md §5.1/§5.4;
# they fail until src/volna/display/store.py is fixed. Do not "fix" the tests.


def test_newer_schema_file_is_not_overwritten(tmp_path: Path) -> None:
    """§5.1: a newer-schema file is read-only; save() must not replace it."""
    paths = _paths(tmp_path)
    _write_document(
        paths, {"schema_version": SCHEMA_VERSION + 1, "view": {"sort_key": "name"}}
    )
    before = paths.file.read_bytes()
    store = JsonViewSettingsStore(paths)

    assert store.load().issues
    assert store.save(ViewSettings(), ColumnWidths(), PanelState(), DARK) is False
    assert paths.file.read_bytes() == before


def test_invalid_utf8_degrades_to_defaults(tmp_path: Path) -> None:
    """§5.4: broken JSON / non-UTF-8 degrades to defaults, never raises."""
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    paths.file.write_bytes(b'{"schema_version": 1, "view": {"sort_key": "\xff"}}')

    document = JsonViewSettingsStore(paths).load()

    assert document.view is None
    assert document.issues


def test_places_visibility_round_trips(tmp_path: Path) -> None:
    """Hidden «Места» rows are window-level data next to the panel layout."""
    paths = _paths(tmp_path)
    hidden = PlacesState(hidden=frozenset({"desktop", "music"}))

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(), ColumnWidths(), PanelState(), DARK, places=hidden
        )
        is True
    )

    assert JsonViewSettingsStore(paths).load().places == hidden
    assert json.loads(paths.file.read_text(encoding="utf-8"))["places"] == {
        "hidden": ["desktop", "music"],
        "groups": {"bookmarks": True, "devices": True, "network": True},
    }


def test_a_file_without_places_shows_every_place_and_group(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(paths, {"schema_version": SCHEMA_VERSION, "view": {}})

    assert JsonViewSettingsStore(paths).load().places == PlacesState()


def test_places_groups_round_trip(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    state = PlacesState(disabled_groups=frozenset({"network"}))

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(), ColumnWidths(), PanelState(), DARK, places=state
        )
        is True
    )

    assert JsonViewSettingsStore(paths).load().places == state
    assert json.loads(paths.file.read_text(encoding="utf-8"))["places"]["groups"] == {
        "bookmarks": True,
        "devices": True,
        "network": False,
    }


@pytest.mark.parametrize("raw", ["home", ["home"], {"desktop": True}, 3])
def test_an_unusable_places_value_reads_as_nothing_hidden(
    tmp_path: Path, raw: object
) -> None:
    paths = _paths(tmp_path)
    _write_document(paths, {"schema_version": SCHEMA_VERSION, "places": raw})

    assert JsonViewSettingsStore(paths).load().places == PlacesState()


def test_the_memory_store_keeps_hidden_places() -> None:
    hidden = PlacesState(hidden=frozenset({"trash"}))
    store = MemoryViewSettingsStore(places=hidden)

    assert store.load().places == hidden

    replacement = PlacesState()
    assert store.save(
        ViewSettings(), ColumnWidths(), PanelState(), DARK, places=replacement
    )
    assert store.load().places == replacement
