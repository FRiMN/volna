"""Preview generation and the glyph-then-preview contract (Xvfb).

Two layers are covered here without a visible window: the service (cache hit,
generation, dedupe, failure memory, video fallback) and the widget rule the
views rely on — the glyph is painted first, the preview replaces it when it
arrives, and an answer for a recycled tile is ignored
(design/decisions/view/thumbnails.md).

GTK and ``volna`` are imported inside helpers, after the display fixture exists
(see ``tests/conftest.py``).
"""

from __future__ import annotations

import struct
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


def _texture() -> Any:
    return _gdk().Texture.new_for_pixbuf(_pixbuf_image())


def _square_texture(size: int) -> Any:
    return _gdk().Texture.new_for_pixbuf(_square_pixbuf(size))


def _square_pixbuf(size: int) -> Any:
    GdkPixbuf = _pixbuf()
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, size, size)
    pixbuf.fill(0xFF3366FF)

    return pixbuf


def _thumbnail_bytes(uri: str, mtime: float, *, pixels: bool = True) -> bytes:
    """A cache entry as an application would write it, with or without pixels."""
    if pixels:
        written, data = _pixbuf_image().save_to_bufferv(
            "png",
            ["tEXt::Thumb::URI", "tEXt::Thumb::MTime"],
            [uri, str(int(mtime))],
        )
        assert written

        return data

    return _chunked_png({"Thumb::URI": uri, "Thumb::MTime": str(int(mtime))})


def _chunk(kind: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def _chunked_png(text: dict[str, str]) -> bytes:
    header = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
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
        self.lookups: list[tuple[str, float, int]] = []
        self.requests: list[tuple[str, int, Callable[[Any], None], _Ticket]] = []
        self.cancelled: list[_Ticket] = []

    def lookup(self, path: str, mtime: float, device_px: int) -> Any:
        self.lookups.append((path, mtime, device_px))

        return self.hit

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
    original = ServiceThumbnailer._render_file

    def counting(self: Any, path: str, kind: Any, target: int) -> Any:
        rendered.append(path)
        time.sleep(0.05)
        return original(self, path, kind, target)

    monkeypatch.setattr(ServiceThumbnailer, "_render_file", counting)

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
    tile = icons._make_tile()

    icons._fill_tile(
        tile, _media_item("/tmp/photo.png"), full_names=False, thumbnails=fake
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
    plain = icons._make_tile()
    icons._fill_tile(
        plain,
        ListingItem("notes.txt", "/tmp/notes.txt", "1 КиБ", "01.01.2026", False),
        full_names=False,
        thumbnails=None,
    )

    fake = _FakeThumbnailer()
    fake.hit = _square_texture(px(60))
    with_preview = icons._make_tile()
    icons._fill_tile(
        with_preview, _media_item("/tmp/photo.png"), full_names=False, thumbnails=fake
    )

    assert with_preview.measure(Gtk.Orientation.VERTICAL, -1) == (
        plain.measure(Gtk.Orientation.VERTICAL, -1)
    )
