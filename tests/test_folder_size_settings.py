"""Application settings for directory-size calculation: off by default."""

from __future__ import annotations

from pathlib import Path

import pytest

from volna.display import (
    DEFAULT_FOLDER_SIZE_DEPTH,
    DEFAULT_THEME,
    FOLDER_SIZE_DEPTHS,
    ColumnWidths,
    FolderSizeDepth,
    JsonViewSettingsStore,
    MemoryViewSettingsStore,
    PanelState,
    SettingsPaths,
    ViewSettings,
    folder_size_depth_from_value,
)


def _paths(tmp_path: Path) -> SettingsPaths:
    directory = tmp_path / "config"
    return SettingsPaths(directory=directory, file=directory / "settings.json")


def test_the_default_is_off_with_depth_three(tmp_path: Path) -> None:
    document = JsonViewSettingsStore(_paths(tmp_path)).load()

    assert document.folder_size_enabled is False
    assert document.folder_size_depth is DEFAULT_FOLDER_SIZE_DEPTH


def test_the_depth_choices_are_one_to_five() -> None:
    assert FOLDER_SIZE_DEPTHS == (
        FolderSizeDepth.ONE,
        FolderSizeDepth.TWO,
        FolderSizeDepth.THREE,
        FolderSizeDepth.FOUR,
        FolderSizeDepth.FIVE,
    )
    assert DEFAULT_FOLDER_SIZE_DEPTH is FolderSizeDepth.THREE


@pytest.mark.parametrize(
    "raw",
    [None, "3", True, 0, 6, 3.5, {}, []],
)
def test_missing_or_invalid_depth_reads_as_the_default(raw: object) -> None:
    assert folder_size_depth_from_value(raw) is DEFAULT_FOLDER_SIZE_DEPTH


@pytest.mark.parametrize("depth", FOLDER_SIZE_DEPTHS)
def test_store_round_trips_enabled_and_depth(
    tmp_path: Path, depth: FolderSizeDepth
) -> None:
    paths = _paths(tmp_path)
    store = JsonViewSettingsStore(paths)

    assert store.save(
        ViewSettings(),
        ColumnWidths(),
        PanelState(),
        DEFAULT_THEME,
        folder_size_enabled=True,
        folder_size_depth=depth,
    )

    document = JsonViewSettingsStore(paths).load()
    assert document.folder_size_enabled is True
    assert document.folder_size_depth is depth


def test_old_documents_read_as_off(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    paths.file.write_text('{"schema_version": 2, "view": {}}', encoding="utf-8")

    document = JsonViewSettingsStore(paths).load()

    assert document.folder_size_enabled is False
    assert document.folder_size_depth is DEFAULT_FOLDER_SIZE_DEPTH


def test_memory_store_carries_the_folder_size_choice() -> None:
    store = MemoryViewSettingsStore()

    assert store.save(
        ViewSettings(),
        ColumnWidths(),
        PanelState(),
        DEFAULT_THEME,
        folder_size_enabled=True,
        folder_size_depth=FolderSizeDepth.ONE,
    )

    document = store.load()
    assert document.folder_size_enabled is True
    assert document.folder_size_depth is FolderSizeDepth.ONE
