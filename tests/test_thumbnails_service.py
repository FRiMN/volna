"""Preview generation and the glyph-then-preview contract (Xvfb).

Two layers are covered here without a visible window: the service (cache hit,
generation, dedupe, failure memory, video fallback, folder collages and their
lower-priority queue) and the widget rule the views rely on — the glyph is
painted first, the preview replaces it when it arrives, and an answer for a
recycled tile is ignored (design/decisions/view/thumbnails.md,
design/decisions/view/folder-thumbnails.md).

GTK and ``volna`` are imported inside helpers, after the display fixture exists
(see ``tests/conftest.py``).
"""

from __future__ import annotations

import os
import struct
import threading
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("gi")

from volna.size import px  # noqa: E402


def _glib() -> Any:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    return GLib


def _gtk() -> Any:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    return Gtk


def _gdk() -> Any:
    import gi

    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk

    return Gdk


def _pixbuf() -> Any:
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    return GdkPixbuf


def _pump(seconds: float = 0.2) -> None:
    context = _glib().MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)


def _pump_until(condition: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        _pump(0.02)

    return False


def _pixbuf_image(size: int = 16) -> Any:
    GdkPixbuf = _pixbuf()
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, size, size)
    pixbuf.fill(0xFF3366FF)

    return pixbuf


def _image_file(path: Path) -> Path:
    _pixbuf_image().savev(str(path), "png", [], [])
    return path


def _picture_file(path: Path, width: int, height: int) -> Path:
    GdkPixbuf = _pixbuf()
    picture = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
    picture.fill(0xFF3366FF)
    picture.savev(str(path), "png", [], [])

    return path


def _write_cached_picture(
    root: Path, image: Path, size: str, width: int, height: int
) -> None:
    from volna.thumbnails import thumbnail_hash, thumbnail_uri

    uri = thumbnail_uri(str(image))
    assert uri is not None
    GdkPixbuf = _pixbuf()
    picture = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
    picture.fill(0xFF3366FF)
    written, data = picture.save_to_bufferv(
        "png",
        ["tEXt::Thumb::URI", "tEXt::Thumb::MTime"],
        [uri, str(int(image.stat().st_mtime))],
    )
    assert written
    directory = root / size
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{thumbnail_hash(uri)}.png").write_bytes(data)


def _texture() -> Any:
    return _gdk().Texture.new_for_pixbuf(_pixbuf_image())


def _square_texture(size: int) -> Any:
    return _gdk().Texture.new_for_pixbuf(_square_pixbuf(size))


def _square_pixbuf(size: int) -> Any:
    GdkPixbuf = _pixbuf()
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, size, size)
    pixbuf.fill(0xFF3366FF)

    return pixbuf


def _thumbnail_bytes(
    uri: str,
    mtime: float,
    *,
    pixels: bool = True,
    extra: dict[str, str] | None = None,
) -> bytes:
    """A cache entry as an application would write it, with or without pixels."""
    text = {"Thumb::URI": uri, "Thumb::MTime": str(int(mtime))}
    if extra:
        text.update(extra)

    if pixels:
        keys = [f"tEXt::{key}" for key in text]
        written, data = _pixbuf_image().save_to_bufferv(
            "png", keys, list(text.values())
        )
        assert written

        return data

    return _chunked_png(text)


def _chunk(kind: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def _chunked_png(text: dict[str, str], width: int = 1, height: int = 1) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    body = b"".join(
        _chunk(b"tEXt", key.encode() + b"\x00" + value.encode())
        for key, value in text.items()
    )

    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + body
        + _chunk(b"IDAT", b"")
        + _chunk(b"IEND", b"")
    )


class _Ticket:
    def __init__(self, path: str) -> None:
        self.path = path
        self.cancelled = False


class _FakeThumbnailer:
    """The two calls a view makes, with the answers under the test's control."""

    def __init__(self) -> None:
        self.hit: Any = None
        self.folder_hit: Any = None
        self.lookups: list[tuple[str, float, int]] = []
        self.folder_lookups: list[tuple[str, float, int]] = []
        self.requests: list[tuple[str, int, Callable[[Any], None], _Ticket]] = []
        self.folder_requests: list[tuple[str, int, Callable[[Any], None], _Ticket]] = []
        self.cancelled: list[_Ticket] = []

    def lookup(self, path: str, mtime: float, device_px: int) -> Any:
        self.lookups.append((path, mtime, device_px))

        return self.hit

    def lookup_folder(self, path: str, mtime: float, device_px: int) -> Any:
        self.folder_lookups.append((path, mtime, device_px))

        return self.folder_hit

    def request(
        self,
        path: str,
        mtime: float,
        device_px: int,
        callback: Callable[[Any], None],
    ) -> _Ticket:
        ticket = _Ticket(path)
        self.requests.append((path, device_px, callback, ticket))

        return ticket

    def request_folder(
        self,
        path: str,
        mtime: float,
        device_px: int,
        callback: Callable[[Any], None],
    ) -> _Ticket:
        ticket = _Ticket(path)
        self.folder_requests.append((path, device_px, callback, ticket))

        return ticket

    def cancel(self, ticket: _Ticket) -> None:
        ticket.cancelled = True
        self.cancelled.append(ticket)


# -- the service -------------------------------------------------------------


def _cache(tmp_path: Path) -> Any:
    from volna.thumbnails import ThumbnailCache

    return ThumbnailCache(tmp_path / "cache")


def test_lookup_reads_a_warm_cache(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import Thumbnailer, thumbnail_hash, thumbnail_uri

    image = _image_file(tmp_path / "photo.png")
    mtime = image.stat().st_mtime
    uri = thumbnail_uri(str(image))
    assert uri is not None
    directory = tmp_path / "cache" / "normal"
    directory.mkdir(parents=True)
    (directory / f"{thumbnail_hash(uri)}.png").write_bytes(_thumbnail_bytes(uri, mtime))

    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        texture = thumbnailer.lookup(str(image), mtime, 60)
    finally:
        thumbnailer.close()

    assert texture is not None
    # The service hands over a square of exactly the requested size.
    assert (texture.get_width(), texture.get_height()) == (60, 60)


def test_a_large_cached_thumbnail_is_scaled_to_the_slot(
    gtk_display, tmp_path: Path
) -> None:
    """A canvas thumbnail is 128 px, the tile may ask for 60: the texture must
    still be the slot's size, or the tile grows with the preview."""
    from volna.thumbnails import Thumbnailer, thumbnail_hash, thumbnail_uri

    image = _image_file(tmp_path / "photo.png")
    mtime = image.stat().st_mtime
    uri = thumbnail_uri(str(image))
    assert uri is not None
    written, data = _pixbuf_image(128).save_to_bufferv(
        "png",
        ["tEXt::Thumb::URI", "tEXt::Thumb::MTime"],
        [uri, str(int(mtime))],
    )
    assert written
    directory = tmp_path / "cache" / "normal"
    directory.mkdir(parents=True)
    (directory / f"{thumbnail_hash(uri)}.png").write_bytes(data)

    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        texture = thumbnailer.lookup(str(image), mtime, 60)
    finally:
        thumbnailer.close()

    assert texture is not None
    assert (texture.get_width(), texture.get_height()) == (60, 60)


def test_a_cached_preview_too_small_for_the_crop_is_not_used(
    gtk_display, tmp_path: Path
) -> None:
    """A contain preview of a 3:2 photo at 128 px is only 85 px tall.

    Zoomed to a 120 px tile it would be stretched to fill the square; the next
    class must be used instead when the cache has one.
    """
    from volna.thumbnails import Thumbnailer

    image = _picture_file(tmp_path / "photo.png", 300, 200)
    mtime = image.stat().st_mtime
    root = tmp_path / "cache"
    _write_cached_picture(root, image, "normal", 128, 85)
    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        assert thumbnailer.lookup(str(image), mtime, 120) is None

        _write_cached_picture(root, image, "large", 256, 171)
        assert thumbnailer.lookup(str(image), mtime, 120) is not None
    finally:
        thumbnailer.close()


@pytest.mark.parametrize(("width", "height"), [(300, 200), (200, 300)])
def test_a_cropped_preview_is_generated_large_enough_for_the_slot(
    gtk_display, tmp_path: Path, width: int, height: int
) -> None:
    """At 200 % a tile is 120 px; the generated class must cover its crop."""
    from volna.thumbnails import Thumbnailer, ThumbnailSize

    image = _picture_file(tmp_path / "photo.png", width, height)
    mtime = image.stat().st_mtime
    cache = _cache(tmp_path)
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(cache)
    try:
        thumbnailer.request(str(image), mtime, 120, delivered.append)
        assert _pump_until(lambda: bool(delivered))
    finally:
        thumbnailer.close()

    found = cache.lookup(str(image), mtime, ThumbnailSize.NORMAL)
    assert found is not None
    info = _pixbuf().Pixbuf.get_file_info(str(found.path))
    assert info is not None
    _format, cached_width, cached_height = info
    assert min(cached_width, cached_height) >= 120, (
        f"a {width}x{height} photo produced a {cached_width}x{cached_height} "
        "preview, which is stretched by the 120 px crop"
    )


def test_a_portrait_thumbnail_fills_the_slot(gtk_display) -> None:
    """A 58x128 image at a 48 px column fills the slot by cropping."""
    from volna.thumbnails.service import _square

    GdkPixbuf = _pixbuf()
    portrait = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 58, 128)
    portrait.fill(0xFF0000FF)

    square = _square(portrait, 48)

    assert (square.get_width(), square.get_height()) == (48, 48)
    data = square.get_pixels()
    channels = square.get_n_channels()
    assert tuple(data[:3]) == (255, 0, 0)
    if channels == 4:
        assert data[3] == 255


def test_a_video_thumbnail_keeps_the_full_frame(gtk_display) -> None:
    """Video edge cues must survive inside the fixed square slot."""
    from volna.thumbnails.service import _square

    GdkPixbuf = _pixbuf()
    frame = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 128, 58)
    frame.fill(0x00FF00FF)
    frame.copy_area(0, 0, 8, 58, frame, 0, 0)

    square = _square(frame, 48, crop=False)

    assert (square.get_width(), square.get_height()) == (48, 48)
    rowstride = square.get_rowstride()
    channels = square.get_n_channels()
    pixels = square.get_pixels()
    # The left edge is inside the retained frame, while the square's corner is
    # transparent padding. This distinguishes contain from centre-cropping.
    assert pixels[3] == 0
    assert pixels[(20 * rowstride) + (0 * channels) + 1] == 255


def test_a_huge_cached_thumbnail_is_not_decoded(gtk_display, tmp_path: Path) -> None:
    """The shared cache is foreign input: a bogus IHDR must not allocate."""
    from volna.thumbnails import Thumbnailer, thumbnail_hash, thumbnail_uri

    image = _image_file(tmp_path / "photo.png")
    mtime = image.stat().st_mtime
    uri = thumbnail_uri(str(image))
    assert uri is not None
    directory = tmp_path / "cache" / "normal"
    directory.mkdir(parents=True)
    huge = directory / f"{thumbnail_hash(uri)}.png"
    huge.write_bytes(
        _chunked_png(
            {"Thumb::URI": uri, "Thumb::MTime": str(int(mtime))},
            width=20_000,
            height=20_000,
        )
    )

    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        assert thumbnailer.lookup(str(image), mtime, 60) is None
        assert huge in thumbnailer._corrupt
    finally:
        thumbnailer.close()


def test_a_miss_generates_and_writes_the_cache(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import Thumbnailer, ThumbnailSize

    image = _image_file(tmp_path / "photo.png")
    mtime = image.stat().st_mtime
    delivered: list[Any] = []
    cache = _cache(tmp_path)
    thumbnailer = Thumbnailer(cache)
    try:
        thumbnailer.request(str(image), mtime, 60, delivered.append)
        assert _pump_until(lambda: bool(delivered))
    finally:
        thumbnailer.close()

    assert delivered[0].get_width() == 60
    found = cache.lookup(str(image), mtime, ThumbnailSize.NORMAL)
    assert found is not None, "the generated preview was not written to the cache"


def test_two_viewers_share_one_generation(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    from volna.thumbnails import Thumbnailer
    from volna.thumbnails.service import Thumbnailer as ServiceThumbnailer

    image = _image_file(tmp_path / "photo.png")
    mtime = image.stat().st_mtime
    rendered: list[str] = []
    original = ServiceThumbnailer._render

    def counting(self: Any, job: Any) -> Any:
        rendered.append(job.path)
        time.sleep(0.05)
        return original(self, job)

    monkeypatch.setattr(ServiceThumbnailer, "_render", counting)

    delivered: list[Any] = []
    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        thumbnailer.request(str(image), mtime, 60, delivered.append)
        thumbnailer.request(str(image), mtime, 60, delivered.append)
        assert _pump_until(lambda: len(delivered) == 2)
    finally:
        thumbnailer.close()

    assert rendered == [str(image)]


def test_a_failed_generation_is_not_retried(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import Thumbnailer

    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not an image at all")
    mtime = broken.stat().st_mtime
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        thumbnailer.request(str(broken), mtime, 60, delivered.append)
        assert _pump_until(lambda: bool(thumbnailer._failures))
        retry = thumbnailer.request(str(broken), mtime, 60, delivered.append)
    finally:
        thumbnailer.close()

    assert retry.cancelled
    assert delivered == []


def test_a_cancelled_ticket_gets_no_callback(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import Thumbnailer

    image = _image_file(tmp_path / "photo.png")
    mtime = image.stat().st_mtime
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        ticket = thumbnailer.request(str(image), mtime, 60, delivered.append)
        thumbnailer.cancel(ticket)
        _pump(0.5)
    finally:
        thumbnailer.close()

    assert delivered == []


def test_a_corrupt_cache_entry_is_no_preview(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import Thumbnailer, thumbnail_hash, thumbnail_uri

    image = _image_file(tmp_path / "photo.png")
    mtime = image.stat().st_mtime
    uri = thumbnail_uri(str(image))
    assert uri is not None
    directory = tmp_path / "cache" / "normal"
    directory.mkdir(parents=True)
    corrupt = directory / f"{thumbnail_hash(uri)}.png"
    # Metadata is valid, the pixels are not: a half-written foreign entry.
    corrupt.write_bytes(_thumbnail_bytes(uri, mtime, pixels=False))

    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        assert thumbnailer.lookup(str(image), mtime, 60) is None
        assert corrupt in thumbnailer._corrupt
        assert thumbnailer.lookup(str(image), mtime, 60) is None
    finally:
        thumbnailer.close()


def test_a_video_without_a_generator_keeps_the_glyph(
    gtk_display, tmp_path: Path
) -> None:
    from volna.thumbnails import ThumbnailCache, Thumbnailer

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\x00" * 64)
    mtime = clip.stat().st_mtime
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(ThumbnailCache(tmp_path / "cache"))
    thumbnailer._video_generator = None
    try:
        thumbnailer.request(str(clip), mtime, 60, delivered.append)
        assert _pump_until(lambda: bool(thumbnailer._failures))
    finally:
        thumbnailer.close()

    assert delivered == []


# -- folder previews ---------------------------------------------------------


def _folder_with_images(tmp_path: Path, count: int) -> Path:
    folder = tmp_path / "album"
    folder.mkdir()
    for index in range(count):
        _image_file(folder / f"{index}.png")
        os.utime(folder / f"{index}.png", (1_700_000_000 + index,) * 2)

    return folder


def test_a_folder_job_delivers_cards_and_writes_no_collage(
    gtk_display, tmp_path: Path
) -> None:
    """A folder result is the child textures, not a baked picture.

    Faces are drawn by the view over a background, so there is nothing to
    store: the shared cache must not grow a folder entry
    (design/decisions/view/folder-face.md).
    """
    from volna.thumbnails import FolderPreview, Thumbnailer, ThumbnailSize

    folder = _folder_with_images(tmp_path, 2)
    mtime = folder.stat().st_mtime
    cache = _cache(tmp_path)
    delivered: list[FolderPreview] = []
    thumbnailer = Thumbnailer(cache)
    try:
        thumbnailer.request_folder(str(folder), mtime, 60, delivered.append)
        assert _pump_until(lambda: bool(delivered))

        assert 1 <= len(delivered[0].cards) <= 2
        assert all(card.get_width() > 0 for card in delivered[0].cards)
        assert thumbnailer.lookup_folder(str(folder), mtime, 60) is delivered[0]
        assert cache.lookup(str(folder), mtime, ThumbnailSize.NORMAL) is None
    finally:
        thumbnailer.close()


def test_a_folder_face_is_not_served_after_invalidation(
    gtk_display, tmp_path: Path
) -> None:
    from volna.thumbnails import Thumbnailer

    folder = _folder_with_images(tmp_path, 2)
    mtime = folder.stat().st_mtime
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        thumbnailer.request_folder(str(folder), mtime, 60, delivered.append)
        assert _pump_until(lambda: bool(delivered))
        assert thumbnailer.lookup_folder(str(folder), mtime, 60) is not None

        # A child preview appeared: the cards' folder is stale.
        thumbnailer._invalidate_folder(str(folder))
        assert thumbnailer.lookup_folder(str(folder), mtime, 60) is None
    finally:
        thumbnailer.close()


def test_two_viewers_share_one_folder_scan(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    from volna.thumbnails import Thumbnailer
    from volna.thumbnails.service import Thumbnailer as ServiceThumbnailer

    folder = _folder_with_images(tmp_path, 2)
    mtime = folder.stat().st_mtime
    rendered: list[str] = []
    original = ServiceThumbnailer._render_folder

    def counting(self: Any, job: Any) -> Any:
        rendered.append(job.path)
        return original(self, job)

    monkeypatch.setattr(ServiceThumbnailer, "_render_folder", counting)

    first: list[Any] = []
    second: list[Any] = []
    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        thumbnailer.request_folder(str(folder), mtime, 60, first.append)
        thumbnailer.request_folder(str(folder), mtime, 60, second.append)
        assert _pump_until(lambda: bool(first) and bool(second))
    finally:
        thumbnailer.close()

    assert len(rendered) == 1, "one folder must be scanned once for both viewers"
    assert first[0] is second[0]


def test_a_theme_folder_face_is_drawn_over_the_icon(
    gtk_display, tmp_path: Path
) -> None:
    """The view paints the theme folder plus cards when the face arrives."""
    from volna.filetypes import DIRECTORY_MIME
    from volna.thumbnails import Thumbnailer
    from volna.views.folder_face import FolderFace
    from volna.views.item import ListingItem
    from volna.views.preview import show

    folder = _folder_with_images(tmp_path, 2)
    mtime = folder.stat().st_mtime
    entry = ListingItem(
        "album",
        str(folder),
        "—",
        "01.01.2026 00:00",
        True,
        mtime=mtime,
        mime=DIRECTORY_MIME,
    )
    image = _image()
    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        show(image, entry, thumbnailer, size=px(60))
        assert _pump_until(lambda: isinstance(image.get_paintable(), FolderFace))

        face = image.get_paintable()
        assert isinstance(face, FolderFace)
        assert len(face.cards) >= 1
        assert not image.has_css_class("volna-icon-on-light")
    finally:
        thumbnailer.close()


def test_an_own_folder_face_is_drawn_over_our_backplate(
    gtk_display, tmp_path: Path
) -> None:
    """«Свои иконки» uses the same face, only the background differs."""
    from volna.thumbnails import Thumbnailer
    from volna.views.folder_face import FolderFace
    from volna.views.item import ListingItem
    from volna.views.preview import show

    folder = _folder_with_images(tmp_path, 2)
    mtime = folder.stat().st_mtime
    entry = ListingItem(
        "album", str(folder), "—", "01.01.2026 00:00", True, mtime=mtime
    )
    image = _image()
    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        show(image, entry, thumbnailer, size=px(60))
        assert _pump_until(lambda: isinstance(image.get_paintable(), FolderFace))

        face = image.get_paintable()
        assert isinstance(face, FolderFace)
        assert len(face.cards) >= 1
    finally:
        thumbnailer.close()


def test_an_empty_folder_is_not_a_journal_error(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import Thumbnailer

    folder = tmp_path / "empty"
    folder.mkdir()
    journal = _FakeJournal()
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(_cache(tmp_path), journal=journal)  # type: ignore[arg-type]
    try:
        thumbnailer.request_folder(
            str(folder), folder.stat().st_mtime, 60, delivered.append
        )
        assert _pump_until(lambda: bool(thumbnailer._failures))
        _pump(0.2)
    finally:
        thumbnailer.close()

    assert delivered == []
    assert journal.events == []


def test_lost_and_found_is_not_a_preview_source(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    """The filesystem's ``lost+found`` is root-only housekeeping, not content.

    Its face can only fail with directory_unreadable, so asking for it must not
    queue a scan or reach the journal.
    """
    from volna.thumbnails import Thumbnailer

    folder = tmp_path / "lost+found"
    folder.mkdir()
    scanned: list[str] = []

    def refuse(path: str, **_kwargs: Any) -> Any:
        scanned.append(path)
        raise PermissionError("denied")

    monkeypatch.setattr("volna.thumbnails.service.scan_folder", refuse)
    journal = _FakeJournal()
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(_cache(tmp_path), journal=journal)  # type: ignore[arg-type]
    try:
        ticket = thumbnailer.request_folder(
            str(folder), folder.stat().st_mtime, 60, delivered.append
        )
        _pump(0.2)
    finally:
        thumbnailer.close()

    assert ticket.cancelled is True
    assert scanned == []
    assert delivered == []
    assert journal.events == []


def test_an_unreadable_folder_lands_in_the_journal(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    from volna.thumbnails import Thumbnailer

    folder = tmp_path / "locked"
    folder.mkdir()
    journal = _FakeJournal()

    def refuse(*_args: Any, **_kwargs: Any) -> Any:
        raise PermissionError("denied")

    monkeypatch.setattr("volna.thumbnails.service.scan_folder", refuse)
    thumbnailer = Thumbnailer(_cache(tmp_path), journal=journal)  # type: ignore[arg-type]
    try:
        thumbnailer.request_folder(
            str(folder), folder.stat().st_mtime, 60, lambda _t: None
        )
        assert _pump_until(lambda: bool(journal.events))
    finally:
        thumbnailer.close()

    _level, source, message, detail = journal.events[0]
    assert source == "preview"
    assert folder.name in message
    assert "не читается" in detail
    assert str(folder) in detail


def test_folder_jobs_wait_for_file_jobs(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    from volna.thumbnails import Thumbnailer
    from volna.thumbnails.service import Thumbnailer as ServiceThumbnailer

    media = _image_file(tmp_path / "photo.png")
    folder = _folder_with_images(tmp_path, 1)
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []
    original = ServiceThumbnailer._render_job

    def spy(self: Any, job: Any) -> Any:
        calls.append(job.path)
        if job.path == str(media) and not job.folder:
            started.set()
            assert release.wait(5.0)
        return original(self, job)

    monkeypatch.setattr(ServiceThumbnailer, "_render_job", spy)

    media_delivered: list[Any] = []
    folder_delivered: list[Any] = []
    thumbnailer = Thumbnailer(_cache(tmp_path))
    try:
        thumbnailer.request(
            str(media), media.stat().st_mtime, 60, media_delivered.append
        )
        assert started.wait(5.0)
        thumbnailer.request_folder(
            str(folder), folder.stat().st_mtime, 60, folder_delivered.append
        )
        _pump(0.25)
        assert str(folder) not in calls, "a folder must not start while a file runs"

        release.set()
        assert _pump_until(lambda: bool(media_delivered) and bool(folder_delivered))
    finally:
        release.set()
        thumbnailer.close()

    assert calls.index(str(media)) < calls.index(str(folder))


def test_folder_generation_is_capped_at_two(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import Thumbnailer, ThumbnailSize

    folder = _folder_with_images(tmp_path, 6)
    mtime = folder.stat().st_mtime
    cache = _cache(tmp_path)
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(cache)
    try:
        thumbnailer.request_folder(str(folder), mtime, 60, delivered.append)
        assert _pump_until(lambda: bool(delivered))
    finally:
        thumbnailer.close()

    cached = [
        cache.lookup(
            str(folder / f"{index}.png"), 1_700_000_000 + index, ThumbnailSize.NORMAL
        )
        for index in range(6)
    ]
    assert sum(found is not None for found in cached) == 2
    # The face is drawn from the cards: no folder entry of our own.
    assert cache.lookup(str(folder), mtime, ThumbnailSize.NORMAL) is None


def test_folder_cards_keep_the_slot_class(gtk_display, tmp_path: Path) -> None:
    """A folder card is contained in its cell, so the crop rule does not apply.

    Promoting it to a larger class would decode and store more pixels than the
    face can show; the outer slot's class is already enough.
    """
    from volna.thumbnails import Thumbnailer, ThumbnailSize

    folder = tmp_path / "album"
    folder.mkdir()
    child = _picture_file(folder / "wide.png", 300, 200)
    child_mtime = child.stat().st_mtime
    cache = _cache(tmp_path)
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(cache)
    try:
        thumbnailer.request_folder(
            str(folder), folder.stat().st_mtime, 120, delivered.append
        )
        assert _pump_until(lambda: bool(delivered))
    finally:
        thumbnailer.close()

    assert cache.lookup(str(child), child_mtime, ThumbnailSize.NORMAL) is not None
    assert cache.lookup(str(child), child_mtime, ThumbnailSize.LARGE) is None


def test_a_child_preview_invalidates_the_parent_collage(
    gtk_display, tmp_path: Path
) -> None:
    from volna.thumbnails import Thumbnailer

    folder = _folder_with_images(tmp_path, 2)
    child = folder / "1.png"
    mtime = folder.stat().st_mtime
    thumbnailer = Thumbnailer(_cache(tmp_path))
    first: list[Any] = []
    second: list[Any] = []
    child_result: list[Any] = []
    try:
        thumbnailer.request_folder(str(folder), mtime, 60, first.append)
        assert _pump_until(lambda: bool(first))
        assert thumbnailer.lookup_folder(str(folder), mtime, 60) is not None

        thumbnailer.request(str(child), child.stat().st_mtime, 60, child_result.append)
        assert _pump_until(lambda: bool(child_result))
        assert thumbnailer.lookup_folder(str(folder), mtime, 60) is None

        thumbnailer.request_folder(str(folder), mtime, 60, second.append)
        assert _pump_until(lambda: bool(second))
        assert thumbnailer.lookup_folder(str(folder), mtime, 60) is not None
    finally:
        thumbnailer.close()


def test_a_symlink_into_the_cache_is_never_previewed(
    gtk_display, tmp_path: Path
) -> None:
    from volna.thumbnails import ThumbnailCache, Thumbnailer

    root = tmp_path / "thumbnails"
    inside = root / "normal" / "some-folder"
    inside.mkdir(parents=True)
    _image_file(inside / "photo.png")
    link = tmp_path / "cache-link"
    try:
        link.symlink_to(inside, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks are not supported here")

    delivered: list[Any] = []
    thumbnailer = Thumbnailer(ThumbnailCache(root))
    try:
        thumbnailer.request_folder(
            str(link), link.stat().st_mtime, 60, delivered.append
        )
        _pump(0.3)
    finally:
        thumbnailer.close()

    assert delivered == []
    assert [path.name for path in (root / "normal").iterdir()] == ["some-folder"]


def test_a_folder_inside_the_cache_is_never_previewed(
    gtk_display, tmp_path: Path
) -> None:
    from volna.thumbnails import ThumbnailCache, Thumbnailer

    root = tmp_path / "thumbnails"
    inside = root / "normal" / "some-folder"
    inside.mkdir(parents=True)
    _image_file(inside / "photo.png")
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(ThumbnailCache(root))
    try:
        ticket = thumbnailer.request_folder(
            str(inside), inside.stat().st_mtime, 60, delivered.append
        )
        _pump(0.3)
    finally:
        thumbnailer.close()

    assert ticket.cancelled
    assert delivered == []


# -- the widget rule ---------------------------------------------------------


def _image() -> Any:
    Gtk = _gtk()
    image = Gtk.Image()
    image.set_pixel_size(px(60))

    return image


def _media_item(path: str) -> Any:
    from volna.thumbnails import MediaKind
    from volna.views.item import ListingItem

    return ListingItem(
        Path(path).name,
        path,
        "1 КиБ",
        "01.01.2026 00:00",
        False,
        mtime=1_700_000_000.0,
        media=MediaKind.IMAGE,
    )


def _folder_item(path: str) -> Any:
    from volna.views.item import ListingItem

    return ListingItem(
        Path(path).name,
        path,
        "—",
        "01.01.2026 00:00",
        True,
        mtime=1_700_000_000.0,
    )


def test_the_glyph_is_shown_before_the_preview(gtk_display) -> None:
    from volna.views import preview

    fake = _FakeThumbnailer()
    image = _image()

    preview.show(image, _media_item("/tmp/photo.png"), fake, size=px(60))

    assert image.get_paintable() is not None
    assert fake.requests, "a miss must ask the generator"
    assert fake.requests[0][1] == px(60)

    preview_texture = _texture()
    fake.requests[0][2](preview_texture)

    assert image.get_paintable() is preview_texture


def test_a_warm_cache_replaces_the_glyph_without_a_request(gtk_display) -> None:
    from volna.views import preview

    fake = _FakeThumbnailer()
    fake.hit = _texture()
    image = _image()

    preview.show(image, _media_item("/tmp/photo.png"), fake, size=px(60))

    assert image.get_paintable() is fake.hit
    assert fake.requests == []


def test_the_glyph_is_shown_before_the_folder_preview(gtk_display) -> None:
    from volna.views import preview

    fake = _FakeThumbnailer()
    image = _image()

    preview.show(image, _folder_item("/tmp/album"), fake, size=px(60))

    assert image.get_paintable() is not None
    assert fake.folder_requests, "a miss must ask the folder generator"
    assert fake.requests == []
    assert fake.folder_requests[0][1] == px(60)

    from volna.thumbnails import FolderPreview
    from volna.views.folder_face import FolderFace

    preview_texture = _texture()
    fake.folder_requests[0][2](FolderPreview((preview_texture,)))

    face = image.get_paintable()
    assert isinstance(face, FolderFace)
    assert face.cards == (preview_texture,)


def test_a_warm_folder_cache_replaces_the_glyph_without_a_request(
    gtk_display,
) -> None:
    from volna.thumbnails import FolderPreview
    from volna.views import preview
    from volna.views.folder_face import FolderFace

    fake = _FakeThumbnailer()
    card = _texture()
    fake.folder_hit = FolderPreview((card,))
    image = _image()

    preview.show(image, _folder_item("/tmp/album"), fake, size=px(60))

    face = image.get_paintable()
    assert isinstance(face, FolderFace)
    assert face.cards == (card,)
    assert fake.folder_requests == []


def test_a_recycled_row_cancels_the_folder_ticket(gtk_display) -> None:
    from volna.views import preview

    fake = _FakeThumbnailer()
    image = _image()
    preview.show(image, _folder_item("/tmp/first"), fake, size=px(60))
    first = fake.folder_requests[0]
    late = _texture()

    preview.show(image, _folder_item("/tmp/second"), fake, size=px(60))

    assert first[3].cancelled
    from volna.thumbnails import FolderPreview
    from volna.views.folder_face import FolderFace

    first[2](FolderPreview((late,)))
    face = image.get_paintable()
    assert not isinstance(face, FolderFace) or face.cards != (late,)
    assert image.get_paintable() is not late


def test_a_folder_preview_keeps_the_tile_size(gtk_display) -> None:
    from volna.views import icons
    from volna.views.item import ListingItem

    Gtk = _gtk()
    plain = icons._make_tile(px(60))
    icons._fill_tile(
        plain,
        ListingItem("notes.txt", "/tmp/notes.txt", "1 КиБ", "01.01.2026", False),
        icon_size=px(60),
        full_names=False,
        thumbnails=None,
    )

    from volna.thumbnails import FolderPreview

    fake = _FakeThumbnailer()
    fake.folder_hit = FolderPreview((_square_texture(px(60)),))
    with_preview = icons._make_tile(px(60))
    icons._fill_tile(
        with_preview,
        _folder_item("/tmp/album"),
        icon_size=px(60),
        full_names=False,
        thumbnails=fake,
    )

    assert with_preview.measure(Gtk.Orientation.VERTICAL, -1) == (
        plain.measure(Gtk.Orientation.VERTICAL, -1)
    )


def test_no_folder_preview_without_the_setting_or_an_mtime(gtk_display) -> None:
    from volna.views import preview
    from volna.views.item import ListingItem

    fake = _FakeThumbnailer()
    image = _image()

    preview.show(image, _folder_item("/tmp/album"), None, size=px(60))
    assert fake.folder_lookups == []

    without_mtime = ListingItem("album", "/tmp/album", "—", "01.01.2026 00:00", True)
    preview.show(image, without_mtime, fake, size=px(60))
    assert fake.folder_lookups == []


def test_the_columns_view_asks_for_a_folder_preview(gtk_display) -> None:
    from volna.display import ViewMode, ViewSettings
    from volna.views.column_row import ColumnRow
    from volna.views.columns import ColumnsView

    fake = _FakeThumbnailer()
    view = ColumnsView(on_activate=lambda _item: None, thumbnails=fake)
    view.apply(ViewSettings(view_mode=ViewMode.COLUMNS, show_thumbnails=True))
    row = ColumnRow(lambda _item: None)

    view._columns.fill_row(row, _folder_item("/tmp/album"))

    assert fake.folder_requests
    assert fake.folder_requests[0][1] == 48


def test_a_recycled_row_ignores_the_late_answer(gtk_display) -> None:
    from volna.views import preview

    fake = _FakeThumbnailer()
    image = _image()
    preview.show(image, _media_item("/tmp/first.png"), fake, size=px(60))
    first = fake.requests[0]
    late = _texture()

    preview.show(image, _media_item("/tmp/second.png"), fake, size=px(60))

    assert first[3].cancelled
    first[2](late)  # the worker finished after the row moved on

    assert image.get_paintable() is not late


def test_no_preview_without_the_setting_a_kind_or_an_mtime(gtk_display) -> None:
    from volna.thumbnails import MediaKind
    from volna.views import preview
    from volna.views.item import ListingItem

    fake = _FakeThumbnailer()
    image = _image()

    preview.show(image, _media_item("/tmp/photo.png"), None, size=px(60))
    assert fake.lookups == []
    glyph = image.get_paintable()

    without_mtime = ListingItem(
        "photo.png",
        "/tmp/photo.png",
        "1 КиБ",
        "01.01.2026 00:00",
        False,
        media=MediaKind.IMAGE,
    )
    preview.show(image, without_mtime, fake, size=px(60))
    assert fake.lookups == []
    assert image.get_paintable() is glyph

    without_media = ListingItem(
        "notes.txt", "/tmp/notes.txt", "1 КиБ", "01.01.2026 00:00", False, mtime=1.0
    )
    preview.show(image, without_media, fake, size=px(60))
    assert fake.lookups == []


def test_the_icon_view_paints_the_preview_into_its_picture(gtk_display) -> None:
    from volna.views import icons

    fake = _FakeThumbnailer()
    tile = icons._make_tile(px(60))

    icons._fill_tile(
        tile,
        _media_item("/tmp/photo.png"),
        icon_size=px(60),
        full_names=False,
        thumbnails=fake,
    )

    picture, _name, _size, _date = icons._children(tile)
    assert fake.requests
    glyph = picture.get_paintable()

    preview_texture = _texture()
    fake.requests[0][2](preview_texture)

    assert picture.get_paintable() is preview_texture
    assert picture.get_paintable() is not glyph


def test_a_preview_keeps_the_tile_size(gtk_display) -> None:
    """The preview arrives as a square texture of the slot's size, so the tile
    keeps the height its glyph gave it (R-PREDICT)."""
    from volna.views import icons
    from volna.views.item import ListingItem

    Gtk = _gtk()
    plain = icons._make_tile(px(60))
    icons._fill_tile(
        plain,
        ListingItem("notes.txt", "/tmp/notes.txt", "1 КиБ", "01.01.2026", False),
        icon_size=px(60),
        full_names=False,
        thumbnails=None,
    )

    fake = _FakeThumbnailer()
    fake.hit = _square_texture(px(60))
    with_preview = icons._make_tile(px(60))
    icons._fill_tile(
        with_preview,
        _media_item("/tmp/photo.png"),
        icon_size=px(60),
        full_names=False,
        thumbnails=fake,
    )

    assert with_preview.measure(Gtk.Orientation.VERTICAL, -1) == (
        plain.measure(Gtk.Orientation.VERTICAL, -1)
    )


# -- the journal -------------------------------------------------------------


class _FakeJournal:
    """Records what the thumbnailer writes, without a store or a clock."""

    def __init__(self) -> None:
        self.events: list[tuple[object, str, str, str]] = []

    def record(
        self, level: object, source: str, message: str, detail: str = ""
    ) -> None:
        self.events.append((level, source, message, detail))


def test_a_broken_file_lands_in_the_journal(gtk_display, tmp_path: Path) -> None:
    from volna.journal import Level
    from volna.thumbnails import Thumbnailer

    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not an image at all")
    journal = _FakeJournal()
    thumbnailer = Thumbnailer(_cache(tmp_path), journal=journal)  # type: ignore[arg-type]
    try:
        thumbnailer.request(str(broken), broken.stat().st_mtime, 60, lambda _t: None)
        assert _pump_until(lambda: bool(journal.events))
    finally:
        thumbnailer.close()

    level, source, message, detail = journal.events[0]
    assert level is Level.WARNING
    assert source == "preview"
    assert "broken.jpg" in message
    assert str(broken) in detail
    assert "распознан" in detail


def test_a_missing_video_generator_is_explained(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import ThumbnailCache, Thumbnailer

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"\x00" * 64)
    journal = _FakeJournal()
    thumbnailer = Thumbnailer(
        ThumbnailCache(tmp_path / "cache"),
        journal=journal,  # type: ignore[arg-type]
    )
    thumbnailer._video_generator = None
    try:
        thumbnailer.request(str(clip), clip.stat().st_mtime, 60, lambda _t: None)
        assert _pump_until(lambda: bool(journal.events))
    finally:
        thumbnailer.close()

    assert "ffmpegthumbnailer" in journal.events[0][3]


def test_an_in_progress_video_is_not_requested(gtk_display, tmp_path: Path) -> None:
    """A recorder's ``.temp.mp4`` is not media until it is renamed.

    Asking would start a decoder that cannot open the unfinished file, then
    write a journal record on every write event.
    """
    from volna.thumbnails import Thumbnailer

    clip = tmp_path / "stream.temp.mp4"
    clip.write_bytes(b"\x00" * 64)
    journal = _FakeJournal()
    thumbnailer = Thumbnailer(_cache(tmp_path), journal=journal)  # type: ignore[arg-type]
    delivered: list[object] = []
    try:
        ticket = thumbnailer.request(
            str(clip), clip.stat().st_mtime, 60, delivered.append
        )
        _pump(0.3)
    finally:
        thumbnailer.close()

    assert ticket.cancelled
    assert delivered == []
    assert journal.events == []


def test_each_file_is_reported_once(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import Thumbnailer

    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not an image at all")
    journal = _FakeJournal()
    thumbnailer = Thumbnailer(_cache(tmp_path), journal=journal)  # type: ignore[arg-type]
    mtime = broken.stat().st_mtime
    try:
        thumbnailer.request(str(broken), mtime, 60, lambda _t: None)
        assert _pump_until(lambda: len(journal.events) == 1)
        # Another slot size is another cache entry, but not another record.
        thumbnailer.request(str(broken), mtime, 300, lambda _t: None)
        _pump(0.5)
    finally:
        thumbnailer.close()

    assert len(journal.events) == 1


def test_the_journal_stops_after_the_session_cap(gtk_display, tmp_path: Path) -> None:
    from volna.thumbnails import Thumbnailer

    journal = _FakeJournal()
    thumbnailer = Thumbnailer(_cache(tmp_path), journal=journal, workers=4)  # type: ignore[arg-type]
    broken = []
    for index in range(55):
        path = tmp_path / f"broken-{index:02d}.jpg"
        path.write_bytes(b"not an image at all")
        broken.append(path)

    try:
        for path in broken:
            thumbnailer.request(str(path), path.stat().st_mtime, 60, lambda _t: None)
        assert _pump_until(lambda: len(journal.events) >= 51, timeout=20)
        _pump(0.5)
    finally:
        thumbnailer.close()

    assert len(journal.events) == 51
    assert (
        "предел" in journal.events[-1][2].lower() or "больше" in journal.events[-1][3]
    )


def test_an_unwritable_cache_is_reported_once(gtk_display, tmp_path: Path) -> None:
    import os

    from volna.thumbnails import ThumbnailCache, Thumbnailer

    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")

    root = tmp_path / "cache"
    (root / "normal").mkdir(parents=True)
    (root / "normal").chmod(0o500)
    journal = _FakeJournal()
    thumbnailer = Thumbnailer(ThumbnailCache(root), journal=journal)  # type: ignore[arg-type]
    delivered: list[Any] = []
    images = [_image_file(tmp_path / "one.png"), _image_file(tmp_path / "two.png")]
    try:
        for image in images:
            thumbnailer.request(str(image), image.stat().st_mtime, 60, delivered.append)
        assert _pump_until(lambda: len(delivered) == 2)
        _pump(0.3)
    finally:
        thumbnailer.close()
        (root / "normal").chmod(0o700)

    assert [event[2] for event in journal.events] == ["Превью не сохраняются в кэш"]
    assert delivered, "the preview must still be shown for this session"


def test_a_successful_generation_stays_out_of_the_journal(
    gtk_display, tmp_path: Path
) -> None:
    from volna.thumbnails import Thumbnailer

    image = _image_file(tmp_path / "photo.png")
    journal = _FakeJournal()
    thumbnailer = Thumbnailer(_cache(tmp_path), journal=journal)  # type: ignore[arg-type]
    delivered: list[Any] = []
    try:
        thumbnailer.request(str(image), image.stat().st_mtime, 60, delivered.append)
        assert _pump_until(lambda: bool(delivered))
    finally:
        thumbnailer.close()

    assert journal.events == []


def _slow_thumbnailer(
    tmp_path: Path, monkeypatch: Any, journal: Any, **kwargs: Any
) -> Any:
    """A thumbnailer whose generation takes long enough to fill the queue."""
    from volna.thumbnails import Thumbnailer
    from volna.thumbnails.service import Thumbnailer as ServiceThumbnailer

    original = ServiceThumbnailer._render

    def slow(self: Any, job: Any) -> Any:
        time.sleep(0.2)
        return original(self, job)

    monkeypatch.setattr(ServiceThumbnailer, "_render", slow)

    return Thumbnailer(_cache(tmp_path), journal=journal, **kwargs)


def test_a_deferred_request_is_served_without_another_bind(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    """A full queue must delay a preview, not lose it.

    A tile that already shows its glyph has no reason to ask again, so a
    dropped request would stay a glyph for the rest of the session — the tile
    does not rebind while it stays on screen.
    """
    images = [_image_file(tmp_path / f"photo-{index}.png") for index in range(4)]
    journal = _FakeJournal()
    thumbnailer = _slow_thumbnailer(
        tmp_path, monkeypatch, journal, workers=1, queue_limit=1
    )
    delivered: list[Any] = []
    try:
        for image in images:
            thumbnailer.request(str(image), image.stat().st_mtime, 60, delivered.append)
        assert _pump_until(lambda: len(delivered) == len(images), timeout=15)
    finally:
        thumbnailer.close()

    assert journal.events == [], "deferring is not an error worth a record"


def test_the_backlog_is_finite_and_reports_its_own_overflow(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    images = [_image_file(tmp_path / f"photo-{index}.png") for index in range(6)]
    journal = _FakeJournal()
    thumbnailer = _slow_thumbnailer(
        tmp_path, monkeypatch, journal, workers=1, queue_limit=1, backlog_limit=1
    )
    tickets = []
    try:
        for image in images:
            tickets.append(
                thumbnailer.request(
                    str(image), image.stat().st_mtime, 60, lambda _t: None
                )
            )
        assert _pump_until(lambda: bool(journal.events))
    finally:
        thumbnailer.close()

    assert [event[2] for event in journal.events] == ["Слишком много запросов превью"]
    assert any(ticket.cancelled for ticket in tickets)


def test_a_cancelled_deferred_request_gets_no_callback(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    images = [_image_file(tmp_path / f"photo-{index}.png") for index in range(3)]
    thumbnailer = _slow_thumbnailer(
        tmp_path, monkeypatch, _FakeJournal(), workers=1, queue_limit=1
    )
    delivered: list[Any] = []
    try:
        for index, image in enumerate(images):
            ticket = thumbnailer.request(
                str(image), image.stat().st_mtime, 60, delivered.append
            )
            if index == 2:
                thumbnailer.cancel(ticket)
        _pump(1.5)
    finally:
        thumbnailer.close()

    assert len(delivered) <= 2


# -- the cache's own files ---------------------------------------------------


def test_a_cache_file_is_its_own_preview(gtk_display, tmp_path: Path) -> None:
    """Browsing the cache shows its files as they are and writes nothing.

    A thumbnail of a thumbnail would land in the same directory, so every later
    scan of that directory would find one more file to thumbnail.
    """
    from volna.thumbnails import ThumbnailCache, Thumbnailer

    root = tmp_path / "thumbnails"
    (root / "normal").mkdir(parents=True)
    stored = _image_file(root / "normal" / "cached.png")
    mtime = stored.stat().st_mtime
    cache = ThumbnailCache(root)
    journal = _FakeJournal()
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(cache, journal=journal)  # type: ignore[arg-type]
    try:
        own = thumbnailer.lookup(str(stored), mtime, 60)
        ticket = thumbnailer.request(str(stored), mtime, 60, delivered.append)
        _pump(0.4)
    finally:
        thumbnailer.close()

    assert own is not None
    assert (own.get_width(), own.get_height()) == (60, 60)
    assert ticket.cancelled, "the cache is never generated into"
    assert delivered == []
    assert [path.name for path in (root / "normal").iterdir()] == ["cached.png"]
    assert journal.events == []


def test_a_broken_cache_file_falls_back_to_the_glyph(
    gtk_display, tmp_path: Path
) -> None:
    from volna.thumbnails import ThumbnailCache, Thumbnailer

    root = tmp_path / "thumbnails"
    (root / "normal").mkdir(parents=True)
    broken = root / "normal" / "half-written.png"
    broken.write_bytes(b"\x89PNG\r\n\x1a\n half")
    mtime = broken.stat().st_mtime
    thumbnailer = Thumbnailer(ThumbnailCache(root))
    journal = _FakeJournal()
    thumbnailer._journal = journal
    delivered: list[Any] = []
    try:
        assert thumbnailer.lookup(str(broken), mtime, 60) is None
        ticket = thumbnailer.request(str(broken), mtime, 60, delivered.append)
        _pump(0.4)
    finally:
        thumbnailer.close()

    assert ticket.cancelled
    assert delivered == []
    assert journal.events == [], "a foreign half-written entry is not our error"
    assert [path.name for path in (root / "normal").iterdir()] == ["half-written.png"]


def test_a_huge_cache_file_is_not_decoded(gtk_display, tmp_path: Path) -> None:
    """The cache is written by other applications: a bogus header must not
    become a multi-gigabyte allocation on a bind."""
    from volna.thumbnails import ThumbnailCache, Thumbnailer

    root = tmp_path / "thumbnails"
    (root / "normal").mkdir(parents=True)
    huge = root / "normal" / "huge.png"
    huge.write_bytes(_chunked_png({}, width=20_000, height=20_000))

    thumbnailer = Thumbnailer(ThumbnailCache(root))
    try:
        assert thumbnailer.lookup(str(huge), huge.stat().st_mtime, 60) is None
    finally:
        thumbnailer.close()


def test_a_directory_next_to_the_cache_is_still_previewed(
    gtk_display, tmp_path: Path
) -> None:
    from volna.thumbnails import ThumbnailCache, Thumbnailer, ThumbnailSize

    root = tmp_path / "thumbnails"
    neighbour = tmp_path / "thumbnails-copy"
    neighbour.mkdir()
    image = _image_file(neighbour / "photo.png")
    cache = ThumbnailCache(root)
    delivered: list[Any] = []
    thumbnailer = Thumbnailer(cache)
    try:
        assert thumbnailer.lookup(str(image), image.stat().st_mtime, 60) is None
        thumbnailer.request(str(image), image.stat().st_mtime, 60, delivered.append)
        assert _pump_until(lambda: bool(delivered))
    finally:
        thumbnailer.close()

    assert cache.lookup(str(image), image.stat().st_mtime, ThumbnailSize.NORMAL)


def test_a_fifo_named_like_an_image_does_not_block_a_worker(
    gtk_display, tmp_path: Path
) -> None:
    """A pipe with a `.png` name would block an open() forever; the generator
    must refuse it instead of losing a worker thread."""
    from volna.thumbnails import (
        FailureReason,
        ThumbnailCache,
        Thumbnailer,
        ThumbnailSize,
    )
    from volna.thumbnails.service import _Job

    fifo = tmp_path / "pipe.png"
    os.mkfifo(fifo)
    thumbnailer = Thumbnailer(ThumbnailCache(tmp_path / "cache"))
    job = _Job(path=str(fifo), mtime=0.0, size=ThumbnailSize.NORMAL, device_px=60)
    result: list[Any] = []
    thread = threading.Thread(target=lambda: result.append(thumbnailer._render(job)))
    thread.start()
    thread.join(2.0)
    try:
        assert not thread.is_alive(), "a FIFO must not block the generator"
        assert result == [(None, FailureReason.UNREADABLE)]
    finally:
        thumbnailer.close()
