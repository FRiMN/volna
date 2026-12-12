"""Which files deserve a preview: the extension table and the preview kind.

Data, not code. The desktop's own thumbnail cache is keyed by URI, so it does
not tell us what is media either; a file manager decides that from the name.
Extensions are cheaper and more predictable than asking the shared-mime
database per row (that is a syscall plus a database lookup for every entry),
and the table below is the only place that knows the answer, so the setting,
the cache and the views cannot disagree
(design/decisions/view/thumbnails.md).

The list is deliberately wider than our own decoders: a photo already
thumbnailed by the desktop shows up from the cache even when the build has no
loader for its format (RAW, for instance). A miss on such a file is cheap —
the decoder refuses it before any decoding happens.

A name can also say that the file is still being written: recorders and
converters keep the media extension and add a marker before it
(``stream.temp.mp4``), unlike ``.part``, which would not be media at all. Such
a file is not preview media yet — an unfinished MP4 has no ``moov`` atom, so
the decoder cannot open it — and every write would ask again.
"""

from __future__ import annotations

import os
from enum import StrEnum

IMAGE_EXTENSIONS = frozenset(
    {
        "arw",
        "avif",
        "bmp",
        "cr2",
        "cr3",
        "dng",
        "gif",
        "heic",
        "heif",
        "ico",
        "jpeg",
        "jpg",
        "jxl",
        "nef",
        "orf",
        "pef",
        "png",
        "pnm",
        "raf",
        "rw2",
        "sr2",
        "svg",
        "svgz",
        "tga",
        "tif",
        "tiff",
        "webp",
        "xbm",
        "xpm",
    }
)

# No ``.ts``: it is a video transport stream for ffmpeg and a TypeScript
# source for a developer, and a subprocess per source file is a bad trade.
VIDEO_EXTENSIONS = frozenset(
    {
        "3g2",
        "3gp",
        "asf",
        "avi",
        "divx",
        "flv",
        "m2ts",
        "m4v",
        "mkv",
        "mov",
        "mp4",
        "mpeg",
        "mpg",
        "mts",
        "mxf",
        "ogm",
        "ogv",
        "vob",
        "webm",
        "wmv",
    }
)


# The marker sits immediately before the real extension, which is why the
# extension table alone still sees the file as media.
_TEMPORARY_MARKERS = frozenset({"temp", "tmp"})


class MediaKind(StrEnum):
    """What a preview of the file would show (and which decoder produces it)."""

    IMAGE = "image"
    VIDEO = "video"


def _is_temporary(stem: str) -> bool:
    """Whether ``stem`` ends in a marker of an in-progress copy.

    ``temp.mp4`` is a file called that; ``clip.temp.mp4`` is ``clip.mp4``
    before its writer renamed it, so it is not a preview source.
    """
    _, separator, marker = stem.rpartition(".")

    return bool(separator) and marker.lower() in _TEMPORARY_MARKERS


def media_kind(path: str) -> MediaKind | None:
    """The preview kind for ``path`` by extension, or ``None`` for no preview."""
    stem, extension = os.path.splitext(os.path.basename(path))
    if _is_temporary(stem):
        return None

    extension = extension.lower().lstrip(".")

    if extension in IMAGE_EXTENSIONS:
        return MediaKind.IMAGE

    if extension in VIDEO_EXTENSIONS:
        return MediaKind.VIDEO

    return None
