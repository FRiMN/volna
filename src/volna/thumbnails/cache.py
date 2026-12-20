"""The freedesktop thumbnail cache: paths, hashes and validity — no GTK.

The cache is shared with the desktop's file managers (Dolphin writes it on the
reference machine, Files does on GNOME), so this module implements only what
the Thumbnail Managing Standard says and nothing that would let a foreign entry
look valid when it is not. A cached image is current when its ``Thumb::URI``
names the file and its ``Thumb::MTime`` is that file's modification time.

Two details come from a real cache rather than the standard's prose:

* the mtime is compared numerically, not as a string: KDE wrote
  ``1764329904.702374`` where the standard says an integer, and a strict
  integer parse rejects a perfectly good thumbnail (checked 2026-12-10);
* the chunk walk is bounded and never trusts lengths: the cache is foreign
  input, and a truncated or hostile PNG there must read as "no thumbnail",
  not raise (R-BOUNDARY).

Writing is deliberately narrow: only a PNG that already carries our own
metadata is accepted, so a bug in the encoder cannot poison the shared cache
with an entry that every reader — including us — would reject on every bind.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import logging
import math
import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO

_LOG = logging.getLogger("volna.thumbnails.cache")

CACHE_DIRECTORY = "thumbnails"

_URI_KEY = "Thumb::URI"
_MTIME_KEY = "Thumb::MTime"

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Chunks are walked from the start; a writer that puts the text chunk after
# the pixel data still fits, and a file that makes us walk further is not a
# thumbnail worth trusting.
_SCAN_LIMIT = 1 << 20
_MAX_TEXT_CHUNK = 8192


class ThumbnailSize(StrEnum):
    """The standard's size classes, in ascending order."""

    NORMAL = "normal"
    LARGE = "large"
    X_LARGE = "x-large"

    @property
    def pixels(self) -> int:
        """The long edge a thumbnail of this class is generated at."""
        return _SIZE_PIXELS[self]


_SIZE_PIXELS: dict[ThumbnailSize, int] = {
    ThumbnailSize.NORMAL: 128,
    ThumbnailSize.LARGE: 256,
    ThumbnailSize.X_LARGE: 512,
}

SIZES: tuple[ThumbnailSize, ...] = (
    ThumbnailSize.NORMAL,
    ThumbnailSize.LARGE,
    ThumbnailSize.X_LARGE,
)


@dataclass(frozen=True, slots=True)
class CachedThumbnail:
    """A thumbnail found on disk, already checked against the file it shows."""

    path: Path
    size: ThumbnailSize
    # The PNG's tEXt chunks. Callers that own a private annotation (folder
    # previews carry a format version) can inspect it; foreign entries simply
    # do not have the key.
    tags: Mapping[str, str] = field(default_factory=dict)


def cache_root(environ: Mapping[str, str] | None = None) -> Path | None:
    """``$XDG_CACHE_HOME/thumbnails``; ``None`` when there is no cache dir."""
    env = os.environ if environ is None else environ
    base = env.get("XDG_CACHE_HOME")
    if base:
        configured = Path(base)
        if configured.is_absolute():
            return configured / CACHE_DIRECTORY

    home = env.get("HOME")
    if not home:
        return None

    return Path(home) / ".cache" / CACHE_DIRECTORY


def thumbnail_uri(path: str) -> str | None:
    """The file's ``file://`` URI, or ``None`` for a path we cannot address."""
    try:
        return Path(path).as_uri()
    except ValueError:
        return None


def thumbnail_hash(uri: str) -> str:
    """The standard's cache file name: MD5 of the URI's UTF-8 bytes."""
    return hashlib.md5(uri.encode("utf-8")).hexdigest()


class ThumbnailCache:
    """Reads and writes the shared cache; every failure is a missing preview."""

    def __init__(self, root: Path | None) -> None:
        self._root = root

    @property
    def root(self) -> Path | None:
        return self._root

    def size_for(self, device_px: int) -> ThumbnailSize:
        """The smallest class that still covers ``device_px`` device pixels."""
        for size in SIZES:
            if size.pixels >= device_px:
                return size

        return SIZES[-1]

    def size_for_crop(self, device_px: int, width: int, height: int) -> ThumbnailSize:
        """The class whose preview still covers a ``device_px`` square after crop.

        Standard thumbnails keep the file's aspect ratio inside the class
        square. Filling the slot by a centre crop uses only the short side of
        that preview, so a 3:2 photo needs a class 1.5 times the slot; at
        200 % a 128 px class would be stretched from 85 to 120 px.
        """
        longer = max(width, height)
        shorter = min(width, height)
        if device_px <= 0 or shorter <= 0:
            return self.size_for(max(1, device_px))

        return self.size_for((device_px * longer + shorter - 1) // shorter)

    def lookup(
        self, path: str, mtime: float, size: ThumbnailSize
    ) -> CachedThumbnail | None:
        """A current thumbnail at ``size`` or a larger class, if one exists.

        A larger class is read instead of the exact one: a downscale of a
        correct 256 px preview is better than regenerating, and the cache is
        shared with applications that ask for other sizes.
        """
        uri = thumbnail_uri(path)
        if self._root is None or uri is None:
            return None

        digest = thumbnail_hash(uri)
        for candidate in SIZES[SIZES.index(size) :]:
            thumbnail = self._root / candidate.value / f"{digest}.png"
            tags = _current_tags(thumbnail, uri, mtime)
            if tags is not None:
                return CachedThumbnail(path=thumbnail, size=candidate, tags=tags)

        return None

    def store(
        self, path: str, mtime: float, size: ThumbnailSize, png: bytes
    ) -> Path | None:
        """Write ``png`` atomically, refusing it unless it names ``path``."""
        uri = thumbnail_uri(path)
        if self._root is None or uri is None:
            return None

        if not _png_is_current(png, uri, mtime):
            _LOG.warning("thumbnail without matching metadata for %s", path)
            return None

        target = self._root / size.value / f"{thumbnail_hash(uri)}.png"
        temporary = target.with_name(f".{target.name}.{os.urandom(4).hex()}.tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(png)
            os.replace(temporary, target)
        except OSError as error:
            _LOG.warning("cannot write thumbnail %s: %s", target, error)
            # The cleanup runs on the same broken filesystem: a read-only
            # mount answers EROFS even here, and that must not escape as an
            # exception (a preview degrades, it does not fail the whole job).
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)
            return None

        return target


def _current_tags(thumbnail: Path, uri: str, mtime: float) -> Mapping[str, str] | None:
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(thumbnail, flags)
    except OSError:
        return None

    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            chunks = _text_chunks(stream)
    except OSError:
        return None
    finally:
        if descriptor >= 0:
            os.close(descriptor)

    if not _chunks_match(chunks, uri, mtime):
        return None

    return chunks


def _png_is_current(png: bytes, uri: str, mtime: float) -> bool:
    chunks = _text_chunks(io.BytesIO(png))
    return _chunks_match(chunks, uri, mtime)


def _chunks_match(chunks: Mapping[str, str] | None, uri: str, mtime: float) -> bool:
    if chunks is None:
        return False

    if chunks.get(_URI_KEY) != uri:
        return False

    return _mtime_matches(chunks.get(_MTIME_KEY), mtime)


def _mtime_matches(raw: str | None, mtime: float) -> bool:
    if raw is None:
        return False

    try:
        written = float(raw)
    except ValueError:
        return False

    if not math.isfinite(written) or not math.isfinite(mtime):
        return False

    # Whole seconds: the standard writes an integer, KDE writes the fractional
    # stat value, and both describe the same file.
    return int(written) == int(mtime)


def _text_chunks(stream: BinaryIO) -> dict[str, str] | None:
    if stream.read(len(_PNG_SIGNATURE)) != _PNG_SIGNATURE:
        return None

    scanned = 0
    chunks: dict[str, str] = {}
    while scanned < _SCAN_LIMIT:
        header = stream.read(8)
        if len(header) < 8:
            return None

        length = int.from_bytes(header[:4], "big")
        kind = header[4:8]
        scanned += 8 + length + 4
        if kind == b"IEND":
            return chunks
        if kind != b"tEXt" or length > _MAX_TEXT_CHUNK:
            stream.seek(length + 4, os.SEEK_CUR)
            continue

        payload = stream.read(length + 4)
        if len(payload) != length + 4:
            return None

        keyword, separator, text = payload[:length].partition(b"\x00")
        if separator:
            chunks[keyword.decode("latin-1")] = text.decode("latin-1")

    return None
