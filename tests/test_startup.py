"""Tests for the startup-directory choice: which folder a new window opens."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from volna.display import (
    DEFAULT_FILE_ICONS,
    DEFAULT_FOLDER_ICONS,
    DEFAULT_STARTUP_DIRECTORY,
    DEFAULT_THEME,
    DEFAULT_VIEW_SETTINGS,
    JsonViewSettingsStore,
    MemoryViewSettingsStore,
    SettingsPaths,
    StartupDirectory,
    startup_directory_from_value,
)
from volna.startup import startup_path


def test_missing_and_unknown_values_read_as_home() -> None:
    assert startup_directory_from_value(None) is DEFAULT_STARTUP_DIRECTORY
    assert startup_directory_from_value("last") is StartupDirectory.LAST
    assert startup_directory_from_value("home") is StartupDirectory.HOME
    assert startup_directory_from_value("bogus") is DEFAULT_STARTUP_DIRECTORY
    assert startup_directory_from_value(7) is DEFAULT_STARTUP_DIRECTORY


def test_startup_path_prefers_home_unless_last_is_chosen(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    last = tmp_path / "work"
    last.mkdir()
    home.mkdir()

    assert startup_path(StartupDirectory.HOME, str(last), home=home) == home, (
        "the home choice must ignore a remembered directory"
    )
    assert startup_path(StartupDirectory.LAST, str(last), home=home) == last


def test_startup_path_falls_back_when_the_remembered_dir_is_gone(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    missing = tmp_path / "deleted"
    a_file = tmp_path / "plain.txt"
    a_file.write_text("data", encoding="utf-8")

    for stored in (str(missing), str(a_file), "relative/path"):
        assert startup_path(StartupDirectory.LAST, stored, home=home) == home

    assert startup_path(StartupDirectory.LAST, None, home=home) == home


def test_a_filesystem_error_on_the_remembered_path_falls_back_to_home(
    tmp_path: Path,
) -> None:
    """``is_dir()`` swallows ENOENT but raises the rest; startup must survive."""
    home = tmp_path / "home"
    home.mkdir()
    # ENAMETOOLONG on every Linux file system: the check itself raises.
    too_long = "/" + "a" * 5000

    assert startup_path(StartupDirectory.LAST, too_long, home=home) == home


def test_store_round_trips_startup_choice_and_path(tmp_path: Path) -> None:
    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )
    store = JsonViewSettingsStore(paths)
    assert store.save(
        DEFAULT_VIEW_SETTINGS,
        store.load().columns,
        store.load().panels,
        DEFAULT_THEME,
        DEFAULT_FILE_ICONS,
        DEFAULT_FOLDER_ICONS,
        startup_directory=StartupDirectory.LAST,
        last_directory="/home/nik/project",
    )

    document = JsonViewSettingsStore(paths).load()
    assert document.startup_directory is StartupDirectory.LAST
    assert document.last_directory == "/home/nik/project"


def test_an_old_document_without_the_keys_reads_as_home(tmp_path: Path) -> None:
    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )
    paths.directory.mkdir(parents=True)
    paths.file.write_text('{"schema_version": 2, "theme": "dark"}', encoding="utf-8")

    document = JsonViewSettingsStore(paths).load()
    assert document.startup_directory is DEFAULT_STARTUP_DIRECTORY
    assert document.last_directory is None
    assert document.issues == ()


def test_memory_store_keeps_startup_choice() -> None:
    store = MemoryViewSettingsStore()
    store.save(
        DEFAULT_VIEW_SETTINGS,
        store.load().columns,
        store.load().panels,
        DEFAULT_THEME,
        DEFAULT_FILE_ICONS,
        DEFAULT_FOLDER_ICONS,
        startup_directory=StartupDirectory.LAST,
        last_directory="/tmp/keep",
    )
    assert store.load().startup_directory is StartupDirectory.LAST
    assert store.load().last_directory == "/tmp/keep"


def test_last_directory_must_be_a_string(tmp_path: Path) -> None:
    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )
    paths.directory.mkdir(parents=True)
    paths.file.write_text(
        '{"schema_version": 2, "startup_directory": "last", "last_directory": 42}',
        encoding="utf-8",
    )

    document = JsonViewSettingsStore(paths).load()
    assert document.startup_directory is StartupDirectory.LAST
    assert document.last_directory is None


def test_a_directory_name_that_is_not_utf8_does_not_break_saving(
    tmp_path: Path,
) -> None:
    """A raw byte name survives as a lone surrogate; it must not cost the file."""
    raw = os.fsencode(tmp_path) + b"/bad\xff"
    try:
        os.mkdir(raw)
    except OSError:  # pragma: no cover - a file system without raw names
        pytest.skip("this file system cannot hold a non-UTF-8 name")

    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )
    store = JsonViewSettingsStore(paths)
    assert store.save(
        DEFAULT_VIEW_SETTINGS,
        store.load().columns,
        store.load().panels,
        DEFAULT_THEME,
        DEFAULT_FILE_ICONS,
        DEFAULT_FOLDER_ICONS,
        startup_directory=StartupDirectory.LAST,
        last_directory=os.fsdecode(raw),
    )

    # The rest of the document is written; only the unencodable path is dropped.
    document = JsonViewSettingsStore(paths).load()
    assert document.startup_directory is StartupDirectory.LAST
    assert document.last_directory is None
    assert document.issues == ()
