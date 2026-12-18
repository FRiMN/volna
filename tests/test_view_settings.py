"""Pure tests for display settings; see design/view-panel.md §4.1, §7.1."""

import json
import subprocess
import sys
from dataclasses import FrozenInstanceError

import pytest

from volna.core import SortKey
from volna.display import (
    DEFAULT_CAPABILITIES,
    DEFAULT_VIEW_SETTINGS,
    Grouping,
    ViewCapabilities,
    ViewMode,
    ViewSettings,
)

ALL_MODES = frozenset({ViewMode.DETAILS, ViewMode.COLUMNS, ViewMode.ICONS})
ALL_CAPABILITIES = ViewCapabilities(
    modes=ALL_MODES, grouping=True, zoom_modes=ALL_MODES
)
UNGROUPED_CAPABILITIES = ViewCapabilities(
    modes=ALL_MODES, grouping=False, zoom_modes=ALL_MODES
)
ONLY_ICONS = ViewCapabilities(
    modes=frozenset({ViewMode.ICONS}),
    grouping=False,
    zoom_modes=frozenset({ViewMode.ICONS}),
)
DETAILS_ONLY = ViewCapabilities(
    modes=frozenset({ViewMode.DETAILS}),
    grouping=False,
    zoom_modes=frozenset(),
)


def test_defaults() -> None:
    settings = ViewSettings()

    assert settings == DEFAULT_VIEW_SETTINGS
    assert settings.view_mode is ViewMode.DETAILS
    assert settings.grouping is Grouping.DATE
    assert settings.group_folders is False
    assert settings.sort_key is SortKey.MTIME
    assert settings.reverse is True
    assert settings.folders_first is True
    assert settings.show_hidden is False
    assert settings.show_full_names is False
    assert settings.show_thumbnails is True
    assert settings.zoom == 100


def test_enum_values_match_stored_json() -> None:
    assert ViewMode.DETAILS == "details"
    assert ViewMode.COLUMNS == "columns"
    assert ViewMode.ICONS == "icons"
    assert Grouping.DATE == "date"
    assert Grouping.NONE == "none"
    assert SortKey.MTIME.value == "mtime"


def test_to_mapping_has_the_documented_keys() -> None:
    mapping = ViewSettings().to_mapping()

    assert set(mapping) == {
        "view_mode",
        "grouping",
        "group_folders",
        "sort_key",
        "reverse",
        "folders_first",
        "show_hidden",
        "show_full_names",
        "show_thumbnails",
        "zoom",
    }
    # The mapping is the on-disk view object, so it must be JSON-serializable.
    assert json.loads(json.dumps(mapping)) == mapping


@pytest.mark.parametrize(
    "settings",
    [
        ViewSettings(),
        ViewSettings(
            view_mode=ViewMode.ICONS,
            grouping=Grouping.NONE,
            group_folders=True,
            sort_key=SortKey.NAME,
            reverse=False,
            folders_first=False,
            show_hidden=True,
            show_full_names=True,
            show_thumbnails=False,
            zoom=120,
        ),
        ViewSettings(sort_key=SortKey.SIZE, zoom=80),
        ViewSettings(sort_key=SortKey.NAME, zoom=200),
    ],
)
def test_mapping_round_trip(settings: ViewSettings) -> None:
    assert ViewSettings.from_mapping(settings.to_mapping()) == settings


def test_from_mapping_with_no_keys_returns_defaults() -> None:
    assert ViewSettings.from_mapping({}) == DEFAULT_VIEW_SETTINGS


def test_from_mapping_ignores_unknown_keys_and_junk() -> None:
    raw = {
        "view_mode": "icons",
        "presets": [{"name": "По умолчанию"}],
        "schema_version": 99,
        "nonsense": {"deep": [1, 2, 3]},
        "zoom": 140,
    }

    assert ViewSettings.from_mapping(raw) == ViewSettings(
        view_mode=ViewMode.ICONS, zoom=140
    )


@pytest.mark.parametrize("raw", [None, [], "details", 42, ("view_mode", "details")])
def test_from_mapping_accepts_non_mapping_input(raw: object) -> None:
    assert ViewSettings.from_mapping(raw) == DEFAULT_VIEW_SETTINGS


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (200, 200),
        (150, 150),
        (100, 100),
        (80, 80),
        (50, 50),
        (0, 50),
        (-10, 50),
        (79.6, 80),
        (1000, 200),
    ],
)
def test_from_mapping_clamps_and_rounds_zoom(raw: object, expected: int) -> None:
    assert ViewSettings.from_mapping({"zoom": raw}).zoom == expected


@pytest.mark.parametrize("raw", [True, False])
def test_from_mapping_rejects_bool_zoom(raw: bool) -> None:
    # JSON booleans are ints in Python; they must not become 1/0 here.
    assert ViewSettings.from_mapping({"zoom": raw}).zoom == 100


@pytest.mark.parametrize("raw", ["80", None, [], {}, "big"])
def test_from_mapping_rejects_non_numeric_zoom(raw: object) -> None:
    assert ViewSettings.from_mapping({"zoom": raw}).zoom == 100


def test_a_schema_one_zoom_migrates_to_the_percent_ladder() -> None:
    """The old 0..100 ladder maps exactly onto 80/90/100/110/120 %."""
    assert ViewSettings.from_mapping({"zoom": 0}, legacy_zoom=True).zoom == 80
    assert ViewSettings.from_mapping({"zoom": 25}, legacy_zoom=True).zoom == 90
    assert ViewSettings.from_mapping({"zoom": 50}, legacy_zoom=True).zoom == 100
    assert ViewSettings.from_mapping({"zoom": 75}, legacy_zoom=True).zoom == 110
    assert ViewSettings.from_mapping({"zoom": 100}, legacy_zoom=True).zoom == 120


def test_compact_is_ignored_in_a_schema_one_document() -> None:
    """The density flag is removed; no compatibility mapping is kept."""
    assert ViewSettings.from_mapping({"compact": True}, legacy_zoom=True).zoom == 100
    assert ViewSettings.from_mapping({"compact": 1}, legacy_zoom=True).zoom == 100
    assert (
        ViewSettings.from_mapping({"compact": True, "zoom": 85}, legacy_zoom=True).zoom
        == 110
    )


def test_a_legacy_zoom_between_the_old_steps_snaps_to_the_new_ladder() -> None:
    # Old 85 was 114 %; the nearest percent step is 110.
    assert ViewSettings.from_mapping({"zoom": 85}, legacy_zoom=True).zoom == 110


def test_compact_is_not_written_back() -> None:
    assert "compact" not in ViewSettings().to_mapping()
    assert (
        "compact"
        not in ViewSettings.from_mapping(
            {"compact": True}, legacy_zoom=True
        ).to_mapping()
    )


@pytest.mark.parametrize(
    ("key", "raw", "expected"),
    [
        ("view_mode", "gallery", ViewMode.DETAILS),
        ("view_mode", 7, ViewMode.DETAILS),
        ("grouping", "month", Grouping.DATE),
        ("grouping", None, Grouping.DATE),
        ("sort_key", "owner", SortKey.MTIME),
        ("sort_key", [], SortKey.MTIME),
    ],
)
def test_unknown_enum_falls_back_to_default(
    key: str, raw: object, expected: object
) -> None:
    assert getattr(ViewSettings.from_mapping({key: raw}), key) is expected


def test_enum_instances_are_accepted() -> None:
    settings = ViewSettings.from_mapping(
        {
            "view_mode": ViewMode.ICONS,
            "grouping": Grouping.NONE,
            "sort_key": SortKey.SIZE,
        }
    )

    assert settings.view_mode is ViewMode.ICONS
    assert settings.grouping is Grouping.NONE
    assert settings.sort_key is SortKey.SIZE


def test_bool_fields_accept_json_booleans_and_int_flags() -> None:
    settings = ViewSettings.from_mapping(
        {
            "reverse": False,
            "folders_first": 0,
            "group_folders": 1,
            "show_hidden": True,
            "show_full_names": 1,
            "show_thumbnails": 0,
        }
    )

    assert settings.reverse is False
    assert settings.folders_first is False
    assert settings.group_folders is True
    assert settings.show_hidden is True
    assert settings.show_full_names is True
    assert settings.show_thumbnails is False


def test_old_configuration_without_show_thumbnails_reads_as_on() -> None:
    # Stored before the field existed: the missing key shows previews, because
    # the glyph is painted first and a preview is an addition, not a wait
    # (design/decisions/view/thumbnails.md).
    old = ViewSettings().to_mapping()
    del old["show_thumbnails"]

    assert ViewSettings.from_mapping(old).show_thumbnails is True


def test_old_configuration_without_show_full_names_reads_as_cut() -> None:
    # Stored before the field existed: the missing key is the «резать» default,
    # not a corrupt document (design/decisions/view/name-ellipsis.md).
    old = ViewSettings().to_mapping()
    del old["show_full_names"]

    assert ViewSettings.from_mapping(old).show_full_names is False


def test_old_configuration_without_group_folders_reads_as_mixed() -> None:
    # Stored before the field existed: folders follow the grouping criterion,
    # which is the owner's default for the new setting (issue #93).
    old = ViewSettings().to_mapping()
    del old["group_folders"]

    assert ViewSettings.from_mapping(old).group_folders is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("yes", False),
        (2, False),
        (-1, False),
        (None, False),
        ({}, False),
    ],
)
def test_bool_fields_fall_back_on_junk(raw: object, expected: bool) -> None:
    assert ViewSettings.from_mapping({"show_hidden": raw}).show_hidden is expected
    assert ViewSettings.from_mapping({"group_folders": raw}).group_folders is expected
    assert (
        ViewSettings.from_mapping({"show_full_names": raw}).show_full_names is expected
    )
    # Junk falls back to the field's own default, which is «on» here.
    assert ViewSettings.from_mapping({"show_thumbnails": raw}).show_thumbnails is True


@pytest.mark.parametrize(
    ("capabilities", "stored", "expected"),
    [
        # The default build renders all three modes, so a stored mode survives.
        (DEFAULT_CAPABILITIES, ViewMode.DETAILS, ViewMode.DETAILS),
        (DEFAULT_CAPABILITIES, ViewMode.ICONS, ViewMode.ICONS),
        (DEFAULT_CAPABILITIES, ViewMode.COLUMNS, ViewMode.COLUMNS),
        # A build with fewer modes falls back to its preferred mode.
        (DETAILS_ONLY, ViewMode.ICONS, ViewMode.DETAILS),
        (DETAILS_ONLY, ViewMode.COLUMNS, ViewMode.DETAILS),
        (ONLY_ICONS, ViewMode.DETAILS, ViewMode.ICONS),
        (
            ViewCapabilities(
                modes=frozenset({ViewMode.COLUMNS, ViewMode.ICONS}),
                grouping=True,
                zoom_modes=frozenset(),
            ),
            ViewMode.DETAILS,
            ViewMode.COLUMNS,
        ),
        (ALL_CAPABILITIES, ViewMode.ICONS, ViewMode.ICONS),
    ],
)
def test_normalized_maps_mode_to_what_the_build_can_render(
    capabilities: ViewCapabilities,
    stored: ViewMode,
    expected: ViewMode,
) -> None:
    settings = ViewSettings(view_mode=stored)

    assert settings.normalized(capabilities).view_mode is expected


def test_default_capabilities_enable_grouping() -> None:
    assert DEFAULT_CAPABILITIES.grouping is True


def test_from_mapping_reads_the_size_grouping() -> None:
    assert ViewSettings.from_mapping({"grouping": "size"}).grouping is Grouping.SIZE


@pytest.mark.parametrize("grouping", [Grouping.DATE, Grouping.SIZE])
def test_normalized_forces_ungrouped_when_grouping_is_unavailable(
    grouping: Grouping,
) -> None:
    assert ViewSettings(grouping=grouping).normalized(
        UNGROUPED_CAPABILITIES
    ).grouping is (Grouping.NONE)


def test_normalized_keeps_grouping_when_available() -> None:
    settings = ViewSettings(grouping=Grouping.DATE)

    assert settings.normalized(ALL_CAPABILITIES).grouping is Grouping.DATE


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(250, 200), (137, 140), (-5, 50), (0, 50), (100, 100), (200, 200)],
)
def test_normalized_clamps_zoom(raw: int, expected: int) -> None:
    settings = ViewSettings(zoom=raw)

    assert settings.normalized(DEFAULT_CAPABILITIES).zoom == expected


def test_normalized_preserves_fields_it_does_not_own() -> None:
    settings = ViewSettings(
        view_mode=ViewMode.COLUMNS,
        grouping=Grouping.DATE,
        group_folders=True,
        sort_key=SortKey.NAME,
        reverse=False,
        folders_first=False,
        show_hidden=True,
        show_full_names=True,
        zoom=130,
    )

    normalized = settings.normalized(UNGROUPED_CAPABILITIES)

    assert normalized.sort_key is SortKey.NAME
    assert normalized.reverse is False
    assert normalized.folders_first is False
    assert normalized.show_hidden is True
    assert normalized.show_full_names is True
    assert normalized.view_mode is ViewMode.COLUMNS
    assert normalized.grouping is Grouping.NONE
    assert normalized.group_folders is True
    assert normalized.zoom == 130


def test_merged_applies_changes_and_normalizes() -> None:
    base = ViewSettings()

    merged = base.merged(
        DEFAULT_CAPABILITIES,
        view_mode=ViewMode.ICONS,
        grouping=Grouping.DATE,
        sort_key=SortKey.NAME,
        reverse=False,
        show_hidden=True,
        zoom=140,
    )

    assert merged == ViewSettings(
        view_mode=ViewMode.ICONS,
        grouping=Grouping.DATE,
        sort_key=SortKey.NAME,
        reverse=False,
        show_hidden=True,
        zoom=140,
    )
    assert base == ViewSettings()


def test_merged_without_changes_is_normalized() -> None:
    base = ViewSettings(view_mode=ViewMode.ICONS, grouping=Grouping.DATE)

    assert base.merged(DEFAULT_CAPABILITIES) == base.normalized(DEFAULT_CAPABILITIES)


def test_settings_are_frozen() -> None:
    settings = ViewSettings()

    with pytest.raises(FrozenInstanceError):
        settings.zoom = 60  # type: ignore[misc]


def test_settings_have_value_equality() -> None:
    first = ViewSettings(sort_key=SortKey.SIZE)
    second = ViewSettings(sort_key=SortKey.SIZE)

    assert first == second
    assert hash(first) == hash(second)
    assert first != ViewSettings(sort_key=SortKey.NAME)


def test_display_import_does_not_pull_gtk_or_ui_modules() -> None:
    # design/view-panel.md §7.1: the domain stays importable without a
    # display, so a subprocess keeps the check independent of other test imports.
    script = (
        "import sys\n"
        "import volna.display\n"
        "banned = [\n"
        "    name\n"
        "    for name in ('gi', 'volna.views', 'volna.view_panel', 'volna.tab', 'volna.window')\n"
        "    if name in sys.modules\n"
        "]\n"
        "assert not banned, banned\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=60
    )

    assert result.returncode == 0, result.stderr
