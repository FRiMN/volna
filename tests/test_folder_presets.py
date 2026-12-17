"""Folder-to-preset rules and their JSON store (pure, no GTK)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from volna.display import (
    BUILTIN_PRESETS,
    FolderBinding,
    FolderBindingError,
    FolderPresetBook,
    Preset,
    PresetBook,
    ViewSettings,
    create_folder_presets_store,
    is_under,
    normalize_path,
)
from volna.display.folder_presets_store import (
    JsonFolderPresetsStore,
    MemoryFolderPresetsStore,
)
from volna.display.store import SettingsPaths
from volna.trash import TRASH_LOCATION


def _paths(tmp_path: Path) -> SettingsPaths:
    directory = tmp_path / "volna"
    return SettingsPaths(directory=directory, file=directory / "settings.json")


# -- model ------------------------------------------------------------------


def test_normalize_path_is_lexical_and_absolute() -> None:
    assert normalize_path("/a/b/../c/") == "/a/c"
    assert normalize_path("/a//b") == "/a/b"
    assert normalize_path(Path("/a/./b/")) == "/a/b"
    assert normalize_path("/") == "/"


@pytest.mark.parametrize(
    "raw",
    ["", "relative/path", ".", "..", "/a\x00b", "bad\ud800path"],
)
def test_normalize_path_rejects_unusable_paths(raw: str) -> None:
    with pytest.raises(FolderBindingError):
        normalize_path(raw)


def test_normalize_path_rejects_the_trash() -> None:
    with pytest.raises(FolderBindingError):
        normalize_path(TRASH_LOCATION)


def test_is_under_is_segment_based() -> None:
    assert is_under("/a/b", "/a")
    assert is_under("/a", "/a")
    assert is_under("/a/b", "/")
    assert not is_under("/a/bc", "/a/b")
    assert not is_under("/a", "/a/b")


def test_deepest_rule_wins_and_segments_do_not_bleed() -> None:
    book = FolderPresetBook()
    book.bind("/a", "p1")
    book.bind("/a/b", "p2")

    assert book.binding_for("/a").preset_id == "p1"
    assert book.binding_for("/a/x").preset_id == "p1"
    assert book.binding_for("/a/b").preset_id == "p2"
    assert book.binding_for("/a/b/c").preset_id == "p2"
    assert book.binding_for("/a/bc").preset_id == "p1"
    assert book.binding_for("/x") is None


def test_own_binding_requires_the_exact_normalized_path() -> None:
    book = FolderPresetBook()
    book.bind("/a/b", "p1")

    assert book.own_binding("/a/b/") == FolderBinding("/a/b", "p1")
    assert book.own_binding("/a/b/c") is None
    assert book.own_binding("/a") is None


def test_bind_replaces_a_duplicate_path() -> None:
    book = FolderPresetBook()
    book.bind("/a", "p1")
    book.bind("/a/", "p2")

    assert book.bindings == (FolderBinding("/a", "p2"),)
    assert book.count_preset("p1") == 0
    assert book.count_preset("p2") == 1


def test_unbind_removes_only_its_rule() -> None:
    book = FolderPresetBook()
    book.bind("/a", "p1")
    book.bind("/a/b", "p2")

    assert book.unbind("/a/b/") is True
    assert book.unbind("/a/b") is False
    assert book.binding_for("/a/b") == FolderBinding("/a", "p1")


def test_forget_preset_removes_all_its_rules_and_returns_count() -> None:
    book = FolderPresetBook()
    book.bind("/a", "p1")
    book.bind("/a/b", "p1")
    book.bind("/c", "p2")

    assert book.forget_preset("p1") == 2
    assert book.bindings == (FolderBinding("/c", "p2"),)


def test_rebase_moves_only_the_renamed_subtree() -> None:
    book = FolderPresetBook()
    book.bind("/a/b", "p1")
    book.bind("/a/b/c", "p2")
    book.bind("/a/bc", "p3")
    book.bind("/x", "p4")

    assert book.rebase("/a/b/", "/a/c") == 2
    assert set(book.bindings) == {
        FolderBinding("/a/c", "p1"),
        FolderBinding("/a/c/c", "p2"),
        FolderBinding("/a/bc", "p3"),
        FolderBinding("/x", "p4"),
    }


def test_rebase_ignores_unrelated_or_invalid_paths() -> None:
    book = FolderPresetBook()
    book.bind("/z", "p1")

    assert book.rebase("/a", "/b") == 0
    assert book.rebase("relative", "/b") == 0
    assert book.rebase("/z", "/z") == 0
    assert book.bindings == (FolderBinding("/z", "p1"),)


def test_broken_rule_stops_resolution_and_does_not_fall_back() -> None:
    book = FolderPresetBook()
    book.bind("/a", "p1")
    book.bind("/a/b", "missing")

    assert book.binding_for("/a/b/c", lambda _id: True).preset_id == "missing"
    assert book.binding_for("/a/b/c", lambda preset_id: preset_id == "p1") is None
    resolution = book.resolve("/a/b/c", lambda preset_id: preset_id == "p1")
    assert resolution is not None
    assert resolution.binding.preset_id == "missing"
    assert resolution.live is False
    assert resolution.own is False


def test_resolve_marks_own_and_inherited_live_rules() -> None:
    book = FolderPresetBook()
    book.bind("/a", "p1")

    child = book.resolve("/a/b", lambda _id: True)
    own = book.resolve("/a", lambda _id: True)
    assert child is not None and child.live and not child.own
    assert own is not None and own.live and own.own
    assert book.resolve("/x", lambda _id: True) is None


def test_book_constructor_normalizes_and_skips_invalid_bindings() -> None:
    book = FolderPresetBook(
        (
            FolderBinding("/a/b/../c/", "p1"),
            FolderBinding("relative", "p2"),
            FolderBinding("/a", ""),
        )
    )

    assert book.bindings == (FolderBinding("/a/c", "p1"),)


def test_bind_rejects_invalid_path_and_preset_id() -> None:
    book = FolderPresetBook()
    with pytest.raises(FolderBindingError):
        book.bind("relative", "p1")
    with pytest.raises(FolderBindingError):
        book.bind("/a", "")


def test_preset_book_resolves_a_builtin_id_through_its_visible_override() -> None:
    override = Preset("custom-a", "Крупные значки", ViewSettings(zoom=80))
    book = PresetBook((override,))

    assert book.find("large-icons") is None
    assert book.resolve("large-icons") == override
    assert book.resolve("missing") is None

    book.delete("custom-a")
    assert book.resolve("large-icons") == BUILTIN_PRESETS[1]


# -- store ------------------------------------------------------------------


def test_store_round_trips_bindings(tmp_path: Path) -> None:
    store = JsonFolderPresetsStore(_paths(tmp_path))
    bindings = (
        FolderBinding("/home/nik/Photos", "large-icons"),
        FolderBinding("/home/nik/Photos/2026", "custom-a1b2c3"),
    )

    assert store.save(bindings) is True

    document = JsonFolderPresetsStore(_paths(tmp_path)).load()
    assert document.bindings == bindings
    assert document.issues == ()
    raw = json.loads((tmp_path / "volna" / "folder_presets.json").read_text("utf-8"))
    assert raw == {
        "schema_version": 1,
        "bindings": [
            {"path": "/home/nik/Photos", "preset_id": "large-icons"},
            {"path": "/home/nik/Photos/2026", "preset_id": "custom-a1b2c3"},
        ],
    }


def test_duplicate_path_keeps_the_last_rule(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    (paths.directory / "folder_presets.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "bindings": [
                    {"path": "/a/", "preset_id": "p1"},
                    {"path": "/a/../a", "preset_id": "p2"},
                ],
            }
        ),
        encoding="utf-8",
    )

    document = JsonFolderPresetsStore(paths).load()

    assert document.bindings == (FolderBinding("/a", "p2"),)
    assert document.issues == ()


def test_invalid_entries_are_skipped_and_kept_as_invalid_on_save(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    file = paths.directory / "folder_presets.json"
    original = json.dumps(
        {
            "schema_version": 1,
            "bindings": [
                {"path": "/ok/../good/", "preset_id": "p1"},
                {"path": "relative", "preset_id": "p2"},
                {"path": "/trash", "preset_id": ""},
                {"path": "/a\x00b", "preset_id": "p3"},
                {"path": "/bad\ud800", "preset_id": "p4"},
                {"path": "/x", "preset_id": 5},
                "junk",
            ],
        },
        ensure_ascii=True,
    )
    file.write_text(original, encoding="utf-8")
    store = JsonFolderPresetsStore(paths)

    document = store.load()

    assert document.bindings == (FolderBinding("/good", "p1"),)
    assert document.issues
    store.save(document.bindings)
    backups = list(paths.directory.glob("folder_presets.json.invalid-*"))
    assert len(backups) == 1
    assert backups[0].read_text("utf-8") == original


def test_broken_json_and_non_utf8_do_not_raise(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    file = paths.directory / "folder_presets.json"

    file.write_text("{oops", encoding="utf-8")
    assert JsonFolderPresetsStore(paths).load().issues

    file.write_bytes(b"\xff\xfe")
    assert JsonFolderPresetsStore(paths).load().issues


def test_non_regular_and_too_large_files_are_rejected(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    directory = paths.directory / "folder_presets.json"
    directory.mkdir(parents=True)
    assert JsonFolderPresetsStore(paths).load().issues

    directory.rmdir()
    big = paths.directory / "folder_presets.json"
    big.write_bytes(b" " * ((1 << 20) + 1))
    document = JsonFolderPresetsStore(paths).load()
    assert document.bindings == ()
    assert document.issues


def test_future_schema_is_read_only(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    file = paths.directory / "folder_presets.json"
    original = '{"schema_version": 9, "bindings": []}'
    file.write_text(original, encoding="utf-8")
    store = JsonFolderPresetsStore(paths)

    assert store.load().issues
    assert store.save((FolderBinding("/a", "p1"),)) is False
    assert file.read_text("utf-8") == original


def test_load_never_touches_binding_paths_on_the_filesystem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = _paths(tmp_path)
    paths.directory.mkdir(parents=True)
    (paths.directory / "folder_presets.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "bindings": [{"path": "/mnt/dead network/Photos", "preset_id": "p1"}],
            }
        ),
        encoding="utf-8",
    )

    def forbidden(*_args: object, **_kwargs: object) -> bool:
        raise AssertionError("loading a binding must not stat its directory")

    monkeypatch.setattr(Path, "is_dir", forbidden)
    monkeypatch.setattr(Path, "resolve", forbidden)

    document = JsonFolderPresetsStore(paths).load()
    assert document.bindings == (FolderBinding("/mnt/dead network/Photos", "p1"),)


def test_missing_file_and_unwritable_directory_degrade(tmp_path: Path) -> None:
    assert JsonFolderPresetsStore(_paths(tmp_path)).load().bindings == ()

    blocker = tmp_path / "blocker"
    blocker.write_text("file", encoding="utf-8")
    store = JsonFolderPresetsStore(SettingsPaths(blocker / "volna", blocker / "x"))
    assert store.save((FolderBinding("/a", "p1"),)) is False
    assert store.load().bindings == ()


def test_memory_store_and_none_paths() -> None:
    store = MemoryFolderPresetsStore()
    bindings = (FolderBinding("/a", "p1"),)
    assert store.save(bindings) is True
    assert store.load().bindings == bindings

    fallback = create_folder_presets_store(None)
    assert isinstance(fallback, MemoryFolderPresetsStore)
    assert fallback.load().issues
