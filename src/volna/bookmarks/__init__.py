"""User bookmarks: the named shortcuts and their storage.

Widgets and the section live in :mod:`volna.bookmarks.panel` and
:mod:`volna.bookmarks.section`; they are not imported here, so the domain and
its file format stay usable without GTK.
"""

from .model import (
    MAX_LABEL_LENGTH,
    Bookmark,
    BookmarkBook,
    BookmarkError,
    clean_label,
    default_label,
    local_directory,
)
from .store import (
    BookmarkDocument,
    BookmarkStore,
    MemoryBookmarkStore,
    create_bookmark_store,
)

__all__ = [
    "MAX_LABEL_LENGTH",
    "Bookmark",
    "BookmarkBook",
    "BookmarkDocument",
    "BookmarkError",
    "clean_label",
    "default_label",
    "local_directory",
    "BookmarkStore",
    "MemoryBookmarkStore",
    "create_bookmark_store",
]
