"""Media previews: the shared thumbnail cache and the background generator.

One :class:`Thumbnailer` per application (``main.py``) is injected down to the
views; the views paint the glyph first and replace it when a preview is ready
(design/decisions/view/thumbnails.md).
"""

from __future__ import annotations

from .cache import (
    CachedThumbnail,
    ThumbnailCache,
    ThumbnailSize,
    cache_root,
    thumbnail_hash,
    thumbnail_uri,
)
from .media import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, MediaKind, media_kind
from .service import MAX_IMAGE_PIXELS, FailureReason, Thumbnailer, Ticket

__all__ = [
    "IMAGE_EXTENSIONS",
    "MAX_IMAGE_PIXELS",
    "VIDEO_EXTENSIONS",
    "CachedThumbnail",
    "FailureReason",
    "MediaKind",
    "ThumbnailCache",
    "ThumbnailSize",
    "Thumbnailer",
    "Ticket",
    "cache_root",
    "media_kind",
    "thumbnail_hash",
    "thumbnail_uri",
]
