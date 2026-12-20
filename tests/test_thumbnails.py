"""The shared thumbnail cache and the media table — no display required.

These are the rules that decide whether a picture on disk may be shown for a
file, so they are tested against files this module writes itself: nothing here
depends on the desktop having thumbnailed anything, and nothing depends on GTK
except the service layer (``tests/test_thumbnails_service.py``).
"""

from __future__ import annotations

import os
import struct
import zlib
from collections.abc import Mapping
from pathlib import Path

import pytest

from volna.thumbnails import (
    MediaKind,
    ThumbnailCache,
    ThumbnailSize,
    cache_root,
    media_kind,
    thumbnail_hash,
    thumbnail_uri,
)

_MTIME = 1_700_000_000.0


def _chunk(kind: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def _png(text: Mapping[str, str]) -> bytes:
    """A structurally valid PNG carrying ``text`` chunks and no pixels."""
    header = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    body = b"".join(
        _chunk(b"tEXt", key.encode("latin-1") + b"\x00" + value.encode("latin-1"))
        for key, value in text.items()
    )

    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + body
        + _chunk(b"IDAT", b"")
        + _chunk(b"IEND", b"")
    )


def _thumbnail(uri: str, mtime: str = str(int(_MTIME))) -> bytes:
    return _png({"Thumb::URI": uri, "Thumb::MTime": mtime})


def _cache_with(tmp_path: Path, size: ThumbnailSize, png: bytes) -> ThumbnailCache:
    cache = ThumbnailCache(tmp_path / "thumbnails")
    directory = tmp_path / "thumbnails" / size.value
    directory.mkdir(parents=True)
    (directory / f"{thumbnail_hash(_uri())}.png").write_bytes(png)

    return cache


# -- the media table ---------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("photo.jpg", MediaKind.IMAGE),
        ("Photo.JPEG", MediaKind.IMAGE),
        ("scan.png", MediaKind.IMAGE),
        ("clip.mp4", MediaKind.VIDEO),
        ("CLIP.MKV", MediaKind.VIDEO),
        ("photo.jxl", MediaKind.IMAGE),
        ("notes.txt", None),
        ("main.cpp", None),
        ("scanner.ts", None),  # a transport stream for ffmpeg is source here
        ("README", None),
        ("archive.tar.gz", None),
    ],
)
def test_media_kind_follows_the_extension(
    name: str, expected: MediaKind | None
) -> None:
    assert media_kind(f"/tmp/{name}") is expected


def test_media_kind_ignores_the_directory_extension() -> None:
    assert media_kind("/tmp/photos.jpg/main.c") is None


@pytest.mark.parametrize(
    "name",
    [
        "stream.temp.mp4",
        "stream.TEMP.MKV",
        "scan.tmp.jpg",
    ],
)
def test_media_kind_skips_an_in_progress_name(name: str) -> None:
    """A recorder writes under a temporary name and renames it when done.

    A decoder cannot open such a file yet, and every write would ask again
    (design/decisions/view/thumbnails.md).
    """
    assert media_kind(f"/tmp/{name}") is None


def test_media_kind_previews_a_file_whose_name_is_only_temp() -> None:
    assert media_kind("/tmp/temp.mp4") is MediaKind.VIDEO


def test_media_kind_does_not_mistake_a_title_word_for_a_marker() -> None:
    assert media_kind("/tmp/concert.part.mp4") is MediaKind.VIDEO


# -- cache location ----------------------------------------------------------


def test_cache_root_follows_xdg_cache_home(tmp_path: Path) -> None:
    assert cache_root({"XDG_CACHE_HOME": str(tmp_path)}) == (tmp_path / "thumbnails")


def test_cache_root_falls_back_to_home(tmp_path: Path) -> None:
    assert cache_root({"HOME": str(tmp_path)}) == tmp_path / ".cache" / "thumbnails"


def test_cache_root_ignores_a_relative_xdg_directory(tmp_path: Path) -> None:
    root = cache_root({"XDG_CACHE_HOME": "cache", "HOME": str(tmp_path)})

    assert root == tmp_path / ".cache" / "thumbnails"


def test_cache_root_without_home_is_no_cache() -> None:
    assert cache_root({}) is None


# -- size classes ------------------------------------------------------------


@pytest.mark.parametrize(
    ("device_px", "expected"),
    [
        (16, ThumbnailSize.NORMAL),
        (128, ThumbnailSize.NORMAL),
        (129, ThumbnailSize.LARGE),
        (256, ThumbnailSize.LARGE),
        (300, ThumbnailSize.X_LARGE),
        (4096, ThumbnailSize.X_LARGE),
    ],
)
def test_size_for_takes_the_smallest_covering_class(
    device_px: int, expected: ThumbnailSize, tmp_path: Path
) -> None:
    assert ThumbnailCache(tmp_path).size_for(device_px) is expected


@pytest.mark.parametrize(
    ("device_px", "width", "height", "expected"),
    [
        (120, 400, 400, ThumbnailSize.NORMAL),
        (120, 300, 200, ThumbnailSize.LARGE),
        (120, 200, 300, ThumbnailSize.LARGE),
        (96, 300, 200, ThumbnailSize.LARGE),
        (240, 300, 200, ThumbnailSize.X_LARGE),
        (120, 3000, 1000, ThumbnailSize.X_LARGE),
        (120, 0, 200, ThumbnailSize.NORMAL),
        (0, 300, 200, ThumbnailSize.NORMAL),
    ],
)
def test_size_for_crop_covers_the_short_side(
    device_px: int,
    width: int,
    height: int,
    expected: ThumbnailSize,
    tmp_path: Path,
) -> None:
    """A contain preview fills the slot by its short side, not its long one."""
    assert ThumbnailCache(tmp_path).size_for_crop(device_px, width, height) is expected


# -- validity ----------------------------------------------------------------


def test_lookup_accepts_a_current_thumbnail(tmp_path: Path) -> None:
    cache = _cache_with(tmp_path, ThumbnailSize.NORMAL, _thumbnail(_uri()))

    found = cache.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL)

    assert found is not None
    assert found.size is ThumbnailSize.NORMAL


def test_lookup_accepts_the_fractional_mtime_kde_writes(tmp_path: Path) -> None:
    # A real KDE entry read "1764329904.702374"; a strict int parse would throw
    # the preview away and regenerate it on every bind.
    uri = _uri()
    cache = _cache_with(
        tmp_path, ThumbnailSize.NORMAL, _thumbnail(uri, "1700000000.702374")
    )

    assert cache.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL) is not None


def test_lookup_rejects_a_stale_thumbnail(tmp_path: Path) -> None:
    cache = _cache_with(tmp_path, ThumbnailSize.NORMAL, _thumbnail(_uri(), "1"))

    assert cache.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL) is None


def test_lookup_rejects_a_thumbnail_of_another_file(tmp_path: Path) -> None:
    cache = _cache_with(
        tmp_path, ThumbnailSize.NORMAL, _thumbnail("file:///tmp/other.png")
    )

    assert cache.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL) is None


def test_lookup_rejects_a_png_without_metadata(tmp_path: Path) -> None:
    cache = _cache_with(tmp_path, ThumbnailSize.NORMAL, _png({}))

    assert cache.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL) is None


def test_lookup_rejects_a_truncated_png(tmp_path: Path) -> None:
    cache = _cache_with(tmp_path, ThumbnailSize.NORMAL, _thumbnail(_uri())[:40])

    assert cache.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL) is None


def test_a_fifo_cache_entry_does_not_block_lookup(tmp_path: Path) -> None:
    cache = ThumbnailCache(tmp_path / "thumbnails")
    directory = tmp_path / "thumbnails" / ThumbnailSize.NORMAL.value
    directory.mkdir(parents=True)
    os.mkfifo(directory / f"{thumbnail_hash(_uri())}.png")

    assert cache.lookup(_uri(), _MTIME, ThumbnailSize.NORMAL) is None


def test_lookup_prefers_a_larger_class_but_never_a_smaller_one(tmp_path: Path) -> None:
    cache = _cache_with(tmp_path, ThumbnailSize.X_LARGE, _thumbnail(_uri()))

    assert cache.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL) is not None

    small = ThumbnailCache(tmp_path / "other")
    directory = tmp_path / "other" / ThumbnailSize.NORMAL.value
    directory.mkdir(parents=True)
    (directory / f"{thumbnail_hash(_uri())}.png").write_bytes(_thumbnail(_uri()))

    assert small.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.X_LARGE) is None


# -- writing -----------------------------------------------------------------


def test_store_round_trips_through_the_lookup(tmp_path: Path) -> None:
    cache = ThumbnailCache(tmp_path / "thumbnails")

    stored = cache.store(
        "/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL, _thumbnail(_uri())
    )

    assert stored is not None
    assert stored.read_bytes() == _thumbnail(_uri())
    assert os.stat(stored).st_mode & 0o777 == 0o600
    found = cache.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL)
    assert found is not None
    assert found.path == stored
    # No stray temporary file: the swap is a rename, not a write in place.
    assert [path.name for path in stored.parent.iterdir()] == [stored.name]


def test_store_creates_the_size_directory_private(tmp_path: Path) -> None:
    cache = ThumbnailCache(tmp_path / "thumbnails")

    stored = cache.store(
        "/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL, _thumbnail(_uri())
    )

    assert stored is not None
    assert os.stat(stored.parent).st_mode & 0o077 == 0


def test_store_refuses_bytes_that_do_not_name_the_file(tmp_path: Path) -> None:
    cache = ThumbnailCache(tmp_path / "thumbnails")

    stored = cache.store(
        "/tmp/photo.png",
        _MTIME,
        ThumbnailSize.NORMAL,
        _thumbnail("file:///tmp/other.png"),
    )

    assert stored is None
    assert not (tmp_path / "thumbnails").exists()


def test_store_reports_failure_without_raising(tmp_path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")

    root = tmp_path / "thumbnails"
    (root / ThumbnailSize.NORMAL.value).mkdir(parents=True)
    (root / ThumbnailSize.NORMAL.value).chmod(0o500)
    try:
        stored = ThumbnailCache(root).store(
            "/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL, _thumbnail(_uri())
        )
    finally:
        (root / ThumbnailSize.NORMAL.value).chmod(0o700)

    assert stored is None


def test_a_cache_without_a_root_never_touches_the_disk(tmp_path: Path) -> None:
    cache = ThumbnailCache(None)

    assert cache.lookup("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL) is None
    assert (
        cache.store("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL, _thumbnail(_uri()))
        is None
    )


def _uri() -> str:
    return thumbnail_uri("/tmp/photo.png") or ""


def test_a_failed_cache_write_never_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unwritable cache degrades the preview; it does not raise.

    The cleanup of the temporary file runs inside the same ``except OSError``
    and can fail too: a read-only mount answers EROFS even for ``unlink``,
    which used to escape and turn the job into a failed preview.
    """
    cache = ThumbnailCache(tmp_path / "thumbnails")
    png = _thumbnail(_uri())

    def denied(*_args: object, **_kwargs: object) -> None:
        raise OSError("read-only file system")

    monkeypatch.setattr(os, "open", denied)
    monkeypatch.setattr(Path, "unlink", denied)

    assert cache.store("/tmp/photo.png", _MTIME, ThumbnailSize.NORMAL, png) is None
