"""Media and folder previews: the shared cache and the background generator.

One :class:`Thumbnailer` per application (``main.py``) is injected down to the
views; the views paint the glyph first and replace it when a preview is ready
(design/decisions/view/thumbnails.md, design/decisions/view/folder-thumbnails.md).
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
from .folders import (
    FOLDER_TILES,
    SCAN_BUDGET,
    SCAN_LIMIT,
    FolderChild,
    FolderScan,
    scan_folder,
)
from .media import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS, MediaKind, media_kind
from .service import (
    MAX_IMAGE_PIXELS,
    FailureReason,
    FolderPreview,
    Thumbnailer,
    Ticket,
)

__all__ = [
    "FOLDER_TILES",
    "IMAGE_EXTENSIONS",
    "MAX_IMAGE_PIXELS",
    "SCAN_BUDGET",
    "SCAN_LIMIT",
    "VIDEO_EXTENSIONS",
    "CachedThumbnail",
    "FailureReason",
    "FolderChild",
    "FolderPreview",
    "FolderScan",
    "MediaKind",
    "ThumbnailCache",
    "ThumbnailSize",
    "Thumbnailer",
    "Ticket",
    "cache_root",
    "media_kind",
    "scan_folder",
    "thumbnail_hash",
    "thumbnail_uri",
]
