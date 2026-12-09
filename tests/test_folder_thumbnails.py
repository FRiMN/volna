"""Folder scanning and collage composition — no window required.

The scanner is pure filesystem policy; the composer is GdkPixbuf only. Both are
tested away from the views so the rules that decide what a folder preview shows
can be read and changed on their own.
"""

from __future__ import annotations

import contextlib
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("gi")

from volna.thumbnails.folders import scan_folder  # noqa: E402


class _Entry:
    """A ``DirEntry`` stand-in for the bounded-scan tests."""

    def __init__(
        self,
        name: str,
        path: str,
        *,
        mtime: float | None = 1.0,
        regular: bool = True,
    ) -> None:
        self.name = name
        self.path = path
        self._mtime = mtime
        self._regular = regular

    def is_file(self, *, follow_symlinks: bool = True) -> bool:
        del follow_symlinks
        return self._regular

    def stat(self, *, follow_symlinks: bool = True) -> SimpleNamespace:
        del follow_symlinks
        if self._mtime is None:
            raise OSError("gone")
        return SimpleNamespace(st_mtime=self._mtime, st_mode=stat.S_IFREG | 0o644)


class _Scandir:
    def __init__(self, entries: list[_Entry]) -> None:
        self._entries = entries

    def __enter__(self) -> list[_Entry]:
        return self._entries

    def __exit__(self, *_args: object) -> bool:
        return False


def _fake_scandir(monkeypatch: pytest.MonkeyPatch, entries: list[_Entry]) -> None:
    monkeypatch.setattr(
        "volna.thumbnails.folders.os.scandir",
        lambda _path: _Scandir(entries),
    )


# -- the scanner -------------------------------------------------------------


def test_the_newest_media_children_win(tmp_path: Path) -> None:
    names = ["old.png", "newest.png", "middle.jpg", "newer.mp4", "notes.txt"]
    for index, name in enumerate(names):
        path = tmp_path / name
        path.write_bytes(b"")
        os.utime(path, (1_700_000_000 + index, 1_700_000_000 + index))

    scan = scan_folder(str(tmp_path), max_tiles=3)

    assert [Path(child.path).name for child in scan.children] == [
        "newer.mp4",
        "middle.jpg",
        "newest.png",
    ]
    assert scan.total_media == 4
    assert scan.complete is True


def test_equal_mtimes_tie_break_by_name(tmp_path: Path) -> None:
    for name in ("b.png", "a.png", "c.png"):
        path = tmp_path / name
        path.write_bytes(b"")
        os.utime(path, (1_700_000_000, 1_700_000_000))

    scan = scan_folder(str(tmp_path), max_tiles=2)

    assert [Path(child.path).name for child in scan.children] == ["a.png", "b.png"]


def test_the_scan_stops_at_the_dirent_limit(monkeypatch) -> None:
    entries = [_Entry(f"{index}.png", f"/tmp/{index}.png") for index in range(10)]
    _fake_scandir(monkeypatch, entries)

    scan = scan_folder("/tmp", limit=3, max_tiles=4)

    assert len(scan.children) == 3
    assert scan.total_media == 3
    assert scan.complete is False


def test_a_directory_of_exactly_the_limit_is_complete(monkeypatch) -> None:
    entries = [_Entry(f"{index}.png", f"/tmp/{index}.png") for index in range(3)]
    _fake_scandir(monkeypatch, entries)

    scan = scan_folder("/tmp", limit=3)

    assert scan.complete is True
    assert scan.total_media == 3


def test_the_scan_respects_its_time_budget(monkeypatch) -> None:
    _fake_scandir(monkeypatch, [_Entry("a.png", "/tmp/a.png")])

    scan = scan_folder("/tmp", budget=0.0)

    assert scan.children == ()
    assert scan.complete is False


def test_hidden_directories_symlinks_and_devices_are_not_children(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real.png"
    real.write_bytes(b"")
    (tmp_path / ".hidden.png").write_bytes(b"")
    (tmp_path / "subdir").mkdir()
    (tmp_path / "subdir" / "inside.png").write_bytes(b"")
    (tmp_path / "subdir" / "inside.jpg").write_bytes(b"")
    with contextlib.suppress(OSError):
        (tmp_path / "link.png").symlink_to(real)
    with contextlib.suppress(OSError):
        os.mkfifo(tmp_path / "pipe.png")

    scan = scan_folder(str(tmp_path))

    assert [Path(child.path).name for child in scan.children] == ["real.png"]
    assert scan.total_media == 1


def test_a_child_whose_stat_fails_is_skipped(monkeypatch) -> None:
    entries = [
        _Entry("gone.png", "/tmp/gone.png", mtime=None),
        _Entry("here.png", "/tmp/here.png", mtime=5.0),
    ]
    _fake_scandir(monkeypatch, entries)

    scan = scan_folder("/tmp")

    assert [Path(child.path).name for child in scan.children] == ["here.png"]
    assert scan.total_media == 1
    assert scan.complete is False


def test_an_unreadable_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        scan_folder(str(tmp_path / "missing"))


# -- the composer ------------------------------------------------------------


def _gdkpixbuf():
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    return GdkPixbuf


def _solid(size: int, rgba: int):
    return _solid_rect(size, size, rgba)


def _solid_rect(width: int, height: int, rgba: int):
    GdkPixbuf = _gdkpixbuf()
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
    pixbuf.fill(rgba)
    return pixbuf


def _pixel(pixbuf, x: int, y: int) -> tuple[int, ...]:
    data = pixbuf.get_pixels()
    channels = pixbuf.get_n_channels()
    offset = y * pixbuf.get_rowstride() + x * channels
    return tuple(data[offset : offset + channels])


def test_the_collage_is_a_square_on_a_folder_backplate() -> None:
    from volna.thumbnails.compose import BACKPLATE_PATH, compose_folder

    assert BACKPLATE_PATH.is_file()
    canvas = compose_folder([_solid(64, 0xFF0000FF)], 128)

    assert canvas is not None
    assert (canvas.get_width(), canvas.get_height()) == (128, 128)
    # The front panel keeps the image, the tab above it is the folder's own
    # light blue; the folder is the backplate, not a badge over the photo.
    center = _pixel(canvas, 64, 64)
    tab = _pixel(canvas, 24, 16)
    assert center[:3] == (255, 0, 0)
    assert tab[:3] == (0x7F, 0xB2, 0xEC)


@pytest.mark.parametrize("count", [1, 2])
def test_every_count_keeps_the_square_and_the_backplate(count: int) -> None:
    from volna.thumbnails.compose import compose_folder

    colors = [0xFF0000FF, 0x00FF00FF, 0x0000FFFF]
    images = [_solid(16, color) for color in colors[:count]]
    canvas = compose_folder(images, 96)

    assert canvas is not None
    assert (canvas.get_width(), canvas.get_height()) == (96, 96)
    assert _pixel(canvas, 16, 12)[:3] == (0x7F, 0xB2, 0xEC)


def test_two_cards_show_two_whole_images() -> None:
    from volna.thumbnails.compose import compose_folder

    canvas = compose_folder(
        [_solid(32, 0xFF0000FF), _solid(32, 0x00FF00FF)],
        128,
    )

    assert canvas is not None
    # Two tall cards, both filled; the folder's own blue remains around them.
    assert _pixel(canvas, 40, 70)[:3] == (255, 0, 0)
    assert _pixel(canvas, 88, 70)[:3] == (0, 255, 0)
    assert _pixel(canvas, 20, 32)[:3] == (0x4A, 0x88, 0xD8)


def test_a_portrait_card_is_not_cropped_to_a_strip() -> None:
    from volna.thumbnails.compose import compose_folder

    portrait = _solid_rect(20, 200, 0xFF0000FF)
    GdkPixbuf = _gdkpixbuf()
    blue = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 20, 100)
    blue.fill(0x0000FFFF)
    blue.copy_area(0, 0, 20, 100, portrait, 0, 100)

    canvas = compose_folder([portrait], 128)

    assert canvas is not None
    # Both ends of the portrait survive the fit; a cover crop would lose one.
    assert _pixel(canvas, 64, 35)[:3] == (255, 0, 0)
    assert _pixel(canvas, 64, 107)[:3] == (0, 0, 255)


def test_no_images_or_no_size_is_no_collage() -> None:
    from volna.thumbnails.compose import compose_folder

    assert compose_folder([], 128) is None
    assert compose_folder([_solid(16, 0xFF0000FF)], 0) is None
