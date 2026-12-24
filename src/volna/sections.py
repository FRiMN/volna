"""Left panel sections that stay with the window.

The shared contract lives in :mod:`volna.sections_base`. Here are the fixed
«Места» registry and «Файлы»; the other sections live with their area:
:mod:`volna.bookmarks`, :mod:`volna.devices`, :mod:`volna.history` and
:mod:`volna.network`. :class:`MainWindow` builds the rail and the stack and
calls these methods; it does not switch on section ids.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from pathlib import Path

from .bookmarks import BookmarkBook  # noqa: E402
from .display import PlacesState  # noqa: E402
from .files_panel import FilesPanel  # noqa: E402
from .i18n import _
from .places import Place, PlaceRow  # noqa: E402
from .places_panel import PlacesPanel  # noqa: E402
from .places_rows import (  # noqa: E402
    bookmark_rows,
    device_rows,
    network_rows,
    unmounted_rows,
)
from .sections_base import LeftAction, LeftSection  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .tree import has_hidden_component  # noqa: E402
from .volumes import read_volumes  # noqa: E402

_LOG = logging.getLogger("volna.sections")


class PlacesSection(LeftSection):
    """The fixed «Места» registry and its optional data groups.

    The registry and its order come from :mod:`volna.places`; this section
    renders the rows the user did not hide, then the enabled groups built from
    bookmarks, volumes and mounted network locations. The window resolves the
    fixed places once, so they stay put for the session; the settings window
    changes visibility and groups through :meth:`set_state`, and a bookmark
    edit refreshes only the bookmark rows.
    """

    def __init__(
        self,
        places: Sequence[Place],
        state: PlacesState,
        on_select: Callable[[Path], None],
        bookmarks: BookmarkBook,
        *,
        on_mount: Callable[[str], None] | None = None,
    ) -> None:
        self.panel = PlacesPanel(places, on_select, on_mount=on_mount)
        self._state = state
        self._bookmarks = bookmarks
        self._groups: dict[str, tuple[PlaceRow, ...]] = {}
        super().__init__("places", self.panel.widget)
        self.refresh(None)

    def refresh(self, _tab: DirectoryTab | None) -> None:
        """Rebuild every enabled group; disabled groups are not read at all."""
        self._groups["bookmarks"] = bookmark_rows(self._bookmarks.items)
        if self._state.is_group_enabled("devices"):
            self._groups["devices"] = (*device_rows(), *unmounted_rows(read_volumes()))
        if self._state.is_group_enabled("network"):
            self._groups["network"] = network_rows()

        self.panel.show(self._state, self._groups)

    def refresh_bookmarks(self) -> None:
        """A bookmark was added, renamed or removed: only its rows changed."""
        self._groups["bookmarks"] = bookmark_rows(self._bookmarks.items)
        self.panel.show(self._state, self._groups)

    def refresh_devices(self) -> None:
        """A volume appeared or went away: only the «Устройства» group changed."""
        if not self._state.is_group_enabled("devices"):
            return

        self._groups["devices"] = (*device_rows(), *unmounted_rows(read_volumes()))
        self.panel.show(self._state, self._groups)

    def set_state(self, state: PlacesState) -> None:
        self._state = state
        self.refresh(None)


class FilesSection(LeftSection):
    """The directory tree: reveals the active directory on request."""

    shows_locate = True

    def __init__(self, on_select: Callable[[Path], None]) -> None:
        self.panel = FilesPanel(on_select)
        super().__init__("files", self.panel.widget)
        # Levels are cached for the session and a reveal re-reads only the
        # levels on its way, so a row filled after the tree read it keeps a
        # stale twisty until the user forces a re-read; that is what this
        # action is for. It only touches the tree, never the tab listing.
        self.actions = (
            LeftAction(
                "toggle-hidden",
                "eye",
                _("Скрыть скрытые каталоги"),
                self.toggle_hidden,
                self.hidden_state,
            ),
            LeftAction(
                "refresh",
                "refresh",
                _("Обновить дерево"),
                self.panel.reload_loaded,
            ),
        )

    def toggle_hidden(self) -> None:
        """Toggle dot-directories in the tree and refresh the loaded tree."""
        self.panel.set_show_hidden(not self.panel.show_hidden())

    def hidden_state(self) -> tuple[str, str]:
        """Glyph and tooltip for the current dot-directory filter.

        The glyph names the state, the tooltip names the click: an open eye
        means the dot-directories are on screen, a crossed eye means they are
        filtered out (R-STATE-CONTRAST: the state reads without colour).
        """
        if self.panel.show_hidden():
            return "eye", _("Скрыть скрытые каталоги")

        return "eye-off", _("Показывать скрытые каталоги")

    def set_active(self, tab: DirectoryTab | None) -> None:
        """Mark the active tab's directory without moving the tree."""
        self.panel.set_active_path(tab.path if tab is not None else None)

    def refresh(self, tab: DirectoryTab | None) -> None:
        self.set_active(tab)
        if tab is not None:
            self.reveal(tab.path, focus=False)

    def reveal(self, path: Path, *, focus: bool = True) -> bool:
        """Reveal ``path``, lifting the dot-directory filter when it hides it.

        While the filter is on, a hidden ancestor has no row, so the reveal
        would stop before the target and look like a no-op. The explicit
        request wins: the filter is turned off first, and the header toggle
        shows the new state. The tab listing is not touched.
        """
        if not self.panel.show_hidden() and has_hidden_component(path):
            self.panel.set_show_hidden(True)
            _LOG.info(_("файлы: скрытые каталоги показаны, чтобы найти %s"), path)

        return self.panel.reveal(path, focus=focus)
