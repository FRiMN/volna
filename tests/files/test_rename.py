"""Rename one listing entry in place, without ever replacing another object.

The engine is tested against a temporary directory, except the platform seam:
the no-replace call is faked to prove the engine takes the refusal from the
kernel instead of a ``Path.exists()`` check in front of ``os.rename``. That
seam is the data-loss boundary of this feature (issue #80): a rename that
overwrites destroys an object the user did not name.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

import pytest

from volna.files import rename as rename_module
from volna.files.rename import (
    RenameKind,
    RenameTarget,
    base_name_length,
    rename_target,
    validate_name,
)


def _target(path: Path) -> RenameTarget:
    return RenameTarget(path, path.name, path.is_dir())


def _content(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class _FakeLibc:
    """The one libc entry point the engine calls, with a scripted answer."""

    def __init__(self, error: int | None = None) -> None:
        self.calls: list[tuple[bytes, bytes, int]] = []
        self._error = error
        self.renameat2 = self._renameat2

    def _renameat2(self, olddirfd, oldpath, newdirfd, newpath, flags):
        self.calls.append((oldpath, newpath, flags))
        if self._error is None:
            os.rename(os.fsdecode(oldpath), os.fsdecode(newpath))
            return 0

        # The caller reads ``errno``; set it the way the real call does.
        import ctypes

        ctypes.set_errno(self._error)
        return -1


def test_renaming_a_file_keeps_its_content_and_metadata(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_text("payload", encoding="utf-8")
    before = file.stat()

    result = rename_target(_target(file), tmp_path, "b.txt")

    assert result.kind is RenameKind.RENAMED
    assert result.done
    renamed = tmp_path / "b.txt"
    assert result.new_path == renamed
    assert _content(renamed) == "payload"
    assert not file.exists()
    after = renamed.stat()
    assert after.st_size == before.st_size
    assert after.st_mtime_ns == before.st_mtime_ns
    assert stat.S_IMODE(after.st_mode) == stat.S_IMODE(before.st_mode)


def test_renaming_a_directory_keeps_its_children(tmp_path: Path) -> None:
    folder = tmp_path / "photos.2026"
    folder.mkdir()
    (folder / "inside.txt").write_text("x", encoding="utf-8")

    result = rename_target(_target(folder), tmp_path, "photos")

    assert result.done
    assert (tmp_path / "photos" / "inside.txt").exists()
    assert not folder.exists()


def test_only_the_last_component_changes(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")

    result = rename_target(_target(file), tmp_path, "b.txt")

    assert result.new_path == tmp_path / "b.txt"
    assert result.new_path is not None
    assert result.new_path.parent == file.parent


def test_an_occupied_name_is_refused_and_the_target_stays(tmp_path: Path) -> None:
    source = tmp_path / "a.txt"
    source.write_text("source", encoding="utf-8")
    occupied = tmp_path / "b.txt"
    occupied.write_text("target", encoding="utf-8")

    result = rename_target(_target(source), tmp_path, "b.txt")

    assert result.kind is RenameKind.FAILED
    assert not result.done
    assert result.error == "Имя уже занято"
    assert _content(source) == "source"
    assert _content(occupied) == "target"


def test_an_occupied_directory_name_is_refused(tmp_path: Path) -> None:
    source = tmp_path / "a"
    source.mkdir()
    (tmp_path / "b").mkdir()

    result = rename_target(_target(source), tmp_path, "b")

    assert result.kind is RenameKind.FAILED
    assert source.is_dir()


def test_a_broken_symlink_still_occupies_its_name(tmp_path: Path) -> None:
    """``Path.exists()`` is false for a broken link; the kernel still sees it."""
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    broken = tmp_path / "b.txt"
    broken.symlink_to(tmp_path / "gone")

    result = rename_target(_target(source), tmp_path, "b.txt")

    assert result.kind is RenameKind.FAILED
    assert result.error == "Имя уже занято"
    assert source.exists()
    assert broken.is_symlink()


def test_a_rename_never_overwrites_a_name_the_kernel_reports_taken(
    tmp_path: Path, monkeypatch
) -> None:
    """The refusal comes from the atomic call, not a check in front of rename.

    The fake libc reports ``EEXIST`` for a name that looks free: exactly the
    race with an external writer between a check and a rename. Nothing may be
    written in that case — the destination belongs to whoever won the race.
    """
    source = tmp_path / "a.txt"
    source.write_text("source", encoding="utf-8")
    fake = _FakeLibc(error=errno.EEXIST)
    monkeypatch.setattr(rename_module, "_libc", lambda: fake)

    result = rename_target(_target(source), tmp_path, "b.txt")

    assert result.kind is RenameKind.FAILED
    assert result.error == "Имя уже занято"
    assert _content(source) == "source"
    assert not (tmp_path / "b.txt").exists()
    [(oldpath, newpath, flags)] = fake.calls
    assert oldpath == os.fsencode(source)
    assert newpath == os.fsencode(tmp_path / "b.txt")
    assert flags == rename_module.RENAME_NOREPLACE


def test_the_engine_passes_the_no_replace_flag(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    fake = _FakeLibc()
    monkeypatch.setattr(rename_module, "_libc", lambda: fake)

    result = rename_target(_target(source), tmp_path, "b.txt")

    assert result.done
    assert [flags for *_paths, flags in fake.calls] == [1]


def test_a_filesystem_without_no_replace_is_refused_not_emulated(
    tmp_path: Path, monkeypatch
) -> None:
    """A racy fallback would overwrite; the engine says it cannot do it safely."""
    source = tmp_path / "a.txt"
    source.write_text("a", encoding="utf-8")
    monkeypatch.setattr(rename_module, "_libc", lambda: _FakeLibc(error=errno.EINVAL))

    result = rename_target(_target(source), tmp_path, "b.txt")

    assert result.kind is RenameKind.FAILED
    assert result.error == "Файловая система не поддерживает переименование без замены"
    assert source.exists()
    assert not (tmp_path / "b.txt").exists()


def test_a_symlink_is_renamed_as_a_link(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "keep.txt"
    target.write_text("keep", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(target)

    result = rename_target(_target(link), tmp_path, "renamed")

    assert result.done
    renamed = tmp_path / "renamed"
    assert renamed.is_symlink()
    assert os.readlink(renamed) == os.fspath(target)
    assert _content(target) == "keep"


def test_a_fifo_is_renamed_without_being_opened(tmp_path: Path) -> None:
    """Opening a FIFO blocks until a writer appears; a rename must not."""
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)

    result = rename_target(_target(fifo), tmp_path, "renamed")

    assert result.done
    assert stat.S_ISFIFO((tmp_path / "renamed").lstat().st_mode)


def test_the_source_directory_is_checked(tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    file = elsewhere / "a.txt"
    file.write_text("a", encoding="utf-8")

    result = rename_target(_target(file), tmp_path, "b.txt")

    assert result.kind is RenameKind.FAILED
    assert result.error == "Объект не из этого каталога"
    assert file.exists()


def test_a_path_with_a_parent_component_is_refused(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")

    result = rename_target(
        RenameTarget(tmp_path / ".." / "a.txt", "a.txt"), tmp_path, "b"
    )

    assert result.kind is RenameKind.FAILED
    assert file.exists()


def test_a_missing_object_is_a_failure(tmp_path: Path) -> None:
    gone = tmp_path / "gone.txt"

    result = rename_target(_target(gone), tmp_path, "b.txt")

    assert result.kind is RenameKind.FAILED
    assert result.error == "Объект исчез"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_a_read_only_directory_refuses_with_a_reason(tmp_path: Path) -> None:
    folder = tmp_path / "locked"
    folder.mkdir()
    file = folder / "a.txt"
    file.write_text("a", encoding="utf-8")
    folder.chmod(0o500)

    try:
        result = rename_target(_target(file), folder, "b.txt")
    finally:
        folder.chmod(0o700)

    assert result.kind is RenameKind.FAILED
    assert result.error == "Каталог доступен только для чтения"
    assert file.exists()


def test_an_unchanged_name_writes_nothing(tmp_path: Path, monkeypatch) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")
    fake = _FakeLibc()
    monkeypatch.setattr(rename_module, "_libc", lambda: fake)

    result = rename_target(_target(file), tmp_path, "a.txt")

    assert result.done
    assert result.new_path == file
    assert fake.calls == []


def test_a_case_change_is_not_a_conflict_with_the_object_itself(
    tmp_path: Path,
) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")

    result = rename_target(_target(file), tmp_path, "A.txt")

    assert result.done
    assert (tmp_path / "A.txt").exists()


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("", "Имя не может быть пустым"),
        (".", "Служебное имя «.» или «..» не подходит"),
        ("..", "Служебное имя «.» или «..» не подходит"),
        ("a/b", "Имя не может содержать «/»"),
        ("/", "Имя не может содержать «/»"),
        ("bad\x00name", "В имени есть недопустимый символ"),
    ],
)
def test_a_name_that_is_not_one_component_is_refused(
    tmp_path: Path, name: str, reason: str
) -> None:
    assert validate_name(name, tmp_path) == reason

    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")
    result = rename_target(_target(file), tmp_path, name)

    assert result.kind is RenameKind.FAILED
    assert result.error == reason
    assert file.exists()


def test_a_name_longer_than_the_filesystem_allows_is_refused(
    tmp_path: Path,
) -> None:
    limit = os.pathconf(tmp_path, "PC_NAME_MAX")
    too_long = "x" * (limit + 1)

    assert validate_name(too_long, tmp_path) == f"Имя длиннее {limit} байт"
    assert validate_name("x" * limit, tmp_path) is None


def test_the_length_limit_counts_bytes_not_characters(tmp_path: Path) -> None:
    limit = os.pathconf(tmp_path, "PC_NAME_MAX")
    name = "я" * (limit // 2 + 1)
    assert len(name) <= limit
    assert len(os.fsencode(name)) > limit

    assert validate_name(name, tmp_path) == f"Имя длиннее {limit} байт"


def test_a_name_is_taken_as_typed(tmp_path: Path) -> None:
    """Spaces, case and edge dots are the user's choice, not ours to trim."""
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")
    typed = "  My.File. "

    result = rename_target(_target(file), tmp_path, typed)

    assert result.done
    assert (tmp_path / typed).exists()
    assert validate_name(typed, tmp_path) is None


@pytest.mark.parametrize(
    ("name", "is_dir", "length"),
    [
        ("archive.tar.gz", False, len("archive.tar")),
        (".bashrc", False, len(".bashrc")),
        ("README", False, len("README")),
        ("photos.2026", True, len("photos.2026")),
        (".profile.bak", False, len(".profile.bak")),
        ("notes.", False, len("notes")),
        ("", False, 0),
    ],
)
def test_the_initial_selection_covers_the_name_without_its_extension(
    name: str, is_dir: bool, length: int
) -> None:
    assert base_name_length(name, is_dir) == length


def test_a_case_change_on_a_case_insensitive_filesystem_is_not_a_conflict(
    tmp_path: Path, monkeypatch
) -> None:
    """The kernel reports EEXIST there, but the two names are one object."""
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")
    plain: list[tuple[Path, Path]] = []

    def no_replace(source: Path, destination: Path) -> None:
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST))

    def same(_left: Path, _right: Path) -> bool:
        return True

    real_rename = os.rename

    def rename(source: Path, destination: Path) -> None:
        plain.append((source, destination))
        real_rename(source, destination)

    monkeypatch.setattr(rename_module, "_rename_noreplace", no_replace)
    monkeypatch.setattr(rename_module, "_is_same_object", same)
    monkeypatch.setattr(rename_module.os, "rename", rename)

    result = rename_target(_target(file), tmp_path, "A.txt")

    assert result.done
    assert plain == [(file, tmp_path / "A.txt")]


def test_a_target_path_with_a_nul_is_refused(tmp_path: Path) -> None:
    """A NUL would be cut off by the syscall; such a path is not a listing row."""
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")

    result = rename_target(
        RenameTarget(Path(f"{file}\x00.png"), "a.txt"), tmp_path, "b.txt"
    )

    assert result.kind is RenameKind.FAILED
    assert result.error == "Объект не из этого каталога"
    assert file.exists()
