"""One listing item, shared by every view mode.

Pure presentation data derived from ``core.Entry`` by the tab: the views never
import ``core`` (see design/view-modes.md §3). A GObject because the mode
stores are typed ``Gio.ListStore`` instances.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GObject  # noqa: E402

from ..filetypes import description  # noqa: E402
from ..naming import content_icon, content_icon_label  # noqa: E402
from ..thumbnails import MediaKind  # noqa: E402


class ListingItem(GObject.Object):
    """One entry as the views render it: name, path and formatted values."""

    __gtype_name__ = "VolnaListingItem"

    def __init__(
        self,
        name: str,
        path: str,
        size_text: str,
        date_text: str,
        is_dir: bool,
        is_executable: bool = False,
        origin: str | None = None,
        *,
        mtime: float | None = None,
        media: MediaKind | None = None,
        mime: str | None = None,
        generic_icons: bool = False,
        size_tooltip: str | None = None,
    ) -> None:
        super().__init__()
        self.name = name
        self.path = path
        self.size_text = size_text
        self.date_text = date_text
        # Set for an approximate directory size: the tilde in the text says
        # "not exact", and this says why (R-LIMIT-REASON).
        self.size_tooltip = size_tooltip
        self.is_dir = is_dir
        self.is_executable = is_executable
        self.origin = origin
        # The preview needs the modification time the listing already stat'ed:
        # asking the cache to trust a thumbnail without it would show a stale
        # picture after an edit (design/decisions/view/thumbnails.md).
        self.mtime = mtime
        self.media = media
        # Set only while «Иконки типов файлов» is on and the name implies a
        # type: the views then ask the desktop's icon theme, and fall back to
        # ``icon_name`` when the theme has nothing specific
        # (design/decisions/view/file-type-icons.md).
        self.mime = mime
        # «Все иконки из системной темы»: a file without a type asks for the
        # system icon theme's generic icon instead of falling back to ``icon_name``.
        self.generic_icons = generic_icons

    @property
    def icon_name(self) -> str:
        return content_icon(self.is_dir, self.is_executable)

    @property
    def icon_key(self) -> tuple[str | None, bool, str]:
        """What a recycled cell paints: the type icon or the glyph for it."""
        return self.mime, self.generic_icons, self.icon_name

    @property
    def icon_label(self) -> str:
        if self.mime is not None:
            return description(self.mime)

        return content_icon_label(self.is_dir, self.is_executable)
