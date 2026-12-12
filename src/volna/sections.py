"""Left panel sections: one object per rail section.

Each section owns its page widget and the policy of filling it: whether it
follows the active tab, what happens when the panel opens, and — for «Сеть» —
the asynchronous discovery and mount lifecycle. :class:`MainWindow` builds the
rail and the stack and calls these methods; it does not switch on section ids.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from .bookmarks import BookmarkBook, BookmarkError  # noqa: E402
from .bookmarks_panel import BookmarksPanel  # noqa: E402
from .bookmarks_store import BookmarkStore  # noqa: E402
from .devices import read_devices  # noqa: E402
from .devices_panel import DevicesPanel  # noqa: E402
from .display import (  # noqa: E402
    DEFAULT_LOW_SPACE_THRESHOLD,
    LEFT_SECTIONS,
    PlacesState,
)
from .files_panel import FilesPanel  # noqa: E402
from .history import recent_visits  # noqa: E402
from .history_panel import HistoryPanel  # noqa: E402
from .network import (  # noqa: E402
    NetworkPlace,
    NetworkView,
    mount_place,
    read_network,
    volume_places,
)
from .network_panel import NetworkPanel  # noqa: E402
from .places import Place, PlaceRow  # noqa: E402
from .places_panel import PlacesPanel  # noqa: E402
from .places_rows import (  # noqa: E402
    bookmark_rows,
    device_rows,
    network_rows,
    unmounted_rows,
)
from .tab import DirectoryTab  # noqa: E402
from .tree import has_hidden_component  # noqa: E402
from .volumes import read_mounted_volumes, read_volumes  # noqa: E402

_LOG = logging.getLogger("volna.sections")


@dataclass(frozen=True)
class LeftAction:
    """A header button a section offers; clicking it calls ``activate``.

    ``state`` is for a toggle: it returns the glyph and tooltip that describe
    the current state, and the window re-applies them after every activation.
    The section owns the state; the window never switches on an action id.
    """

    id: str
    glyph: str
    tooltip: str
    activate: Callable[[], None]
    state: Callable[[], tuple[str, str]] | None = None


class LeftSection:
    """A page of the left panel and the rules for filling it.

    ``follows_tab`` marks a section whose contents depend on the active tab:
    the window refreshes it on every activation and navigation. ``actions``
    lists the extra header buttons the section owns, in order; the window
    builds and shows them, the section decides where they go. Action ids are
    unique across sections. ``shows_locate`` exposes the header's «reveal
    active directory» action.
    """

    id: str
    widget: Gtk.Widget
    follows_tab = False
    shows_locate = False
    actions: tuple[LeftAction, ...] = ()

    def __init__(self, section_id: str, widget: Gtk.Widget) -> None:
        self.id = section_id
        self.widget = widget

    @property
    def title(self) -> str:
        return LEFT_SECTIONS[self.id]

    def refresh(self, tab: DirectoryTab | None) -> None:
        """Fill the page from the current state; empty sections do nothing."""

    def on_open(self, tab: DirectoryTab | None) -> None:
        """The panel or section just became visible; fill it by default."""
        self.refresh(tab)

    def close(self) -> None:
        """Release timers and threads when the window closes."""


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
                "Скрыть скрытые каталоги",
                self.toggle_hidden,
                self.hidden_state,
            ),
            LeftAction(
                "refresh",
                "refresh",
                "Обновить дерево",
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
            return "eye", "Скрыть скрытые каталоги"

        return "eye-off", "Показывать скрытые каталоги"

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
            _LOG.info("файлы: скрытые каталоги показаны, чтобы найти %s", path)

        return self.panel.reveal(path, focus=focus)


class BookmarksSection(LeftSection):
    """Directories the user keeps, shared by every tab.

    The section owns the list and its store: adding, renaming and removing
    save immediately, because a bookmark is user data and losing it on a crash
    would be worse than an extra small write. Clicking a row navigates the
    active tab; ``follows_tab`` only keeps the current-directory mark fresh.
    The window owns the editor star and the context menus; every change calls
    ``on_change`` so those controls show the new state.
    """

    follows_tab = True

    def __init__(
        self,
        book: BookmarkBook,
        store: BookmarkStore,
        current_path: Callable[[], Path | None],
        on_open_path: Callable[[Path], None],
        on_note: Callable[[str], None],
        on_error: Callable[[str], None],
        parent: Gtk.Window,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._book = book
        self._store = store
        self._current_path = current_path
        self._on_note = on_note
        self._on_error = on_error
        self._on_change = on_change or (lambda: None)
        self._current: Path | None = None
        self.panel = BookmarksPanel(parent, on_open_path, self._remove, self._rename)
        super().__init__("bookmarks", self.panel.widget)

    @property
    def book(self) -> BookmarkBook:
        return self._book

    def refresh(self, tab: DirectoryTab | None) -> None:
        self._current = tab.path if tab is not None else None
        self.panel.show(self._book.items, self._current)

    def add(self, path: Path) -> None:
        try:
            bookmark = self._book.add(path)
        except BookmarkError as exc:
            self._on_note(str(exc))
            return

        self._changed(f"Закладка добавлена: {bookmark.label}")

    def toggle(self, path: Path) -> None:
        """Keep ``path`` or drop it when it is already kept."""
        if self._book.find(path) is None:
            self.add(path)
        else:
            self._remove(path)

    def close(self) -> None:
        self.panel.close()

    def _remove(self, path: Path) -> None:
        removed = self._book.remove(path)
        if removed is None:
            return

        self._changed(f"Закладка удалена: {removed.label}")

    def _rename(self, path: Path, label: str) -> str | None:
        try:
            renamed = self._book.rename(path, label)
        except BookmarkError as exc:
            return str(exc)

        self._changed(f"Закладка переименована: {renamed.label}")
        return None

    def _changed(self, note: str) -> None:
        """Show the new list at once; a failed write leaves it in memory."""
        if self._store.save(self._book.items):
            self._on_note(note)
        else:
            self._on_error("Не удалось сохранить закладки")

        self._current = self._current_path()
        self.panel.show(self._book.items, self._current)
        self._on_change()


class HistorySection(LeftSection):
    """Visits of the active tab, newest first."""

    follows_tab = True

    def __init__(self, on_select: Callable[[int], None]) -> None:
        self.panel = HistoryPanel(on_select)
        super().__init__("history", self.panel.widget)

    def refresh(self, tab: DirectoryTab | None) -> None:
        if tab is None:
            self.panel.show((), None)
            return

        self.panel.show(recent_visits(tab.history_entries), tab.path)


class DevicesSection(LeftSection):
    """Mounted volumes and their usage, then attached but unmounted volumes.

    The window rebuilds the page when the mount table or the volume set changes
    (the watcher owns the events, design/decisions/panels/devices-live-update.md
    and design/decisions/panels/devices-unmounted.md), so this section only
    reads both sources. An unreadable table empties the mounted rows and is
    reported once per failure streak, not on every refresh (R-DEGRADE).
    """

    follows_tab = True

    def __init__(
        self,
        on_select: Callable[[Path], None],
        low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
        *,
        on_mount: Callable[[str], None] | None = None,
        on_unmount: Callable[[Path], None] | None = None,
        on_stop: Callable[[Path], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.panel = DevicesPanel(
            on_select,
            on_mount,
            on_unmount,
            on_stop,
            low_space_threshold=low_space_gib,
        )
        self._on_error = on_error
        self._reported_error = ""
        super().__init__("devices", self.panel.widget)

    def close(self) -> None:
        self.panel.close()

    def refresh(self, _tab: DirectoryTab | None) -> None:
        found = read_devices()
        mounted = read_mounted_volumes()
        self.panel.show(
            found.entries,
            read_volumes(),
            unmountable={volume.path for volume in mounted},
            stoppable={volume.path for volume in mounted if volume.can_stop},
        )
        if found.error and found.error != self._reported_error:
            self._reported_error = found.error
            if self._on_error is not None:
                self._on_error(found.error)
        elif not found.error:
            self._reported_error = ""


class NetworkSection(LeftSection):
    """Network mounts and GVfs-discovered servers.

    Discovery blocks on D-Bus and the network, so it runs in a daemon thread.
    The request counter drops answers that arrive after a newer request or
    after :meth:`close`; the 20-second timer stops the endless «Поиск…».
    """

    def __init__(
        self,
        on_open_path: Callable[[Path], None],
        on_note: Callable[[str], None],
        parent: Gtk.Window,
        *,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._on_open_path = on_open_path
        self._on_note = on_note
        self._on_error = on_error or on_note
        self._parent = parent
        self.panel = NetworkPanel(self._on_select)
        super().__init__("network", self.panel.widget)

        self._request = 0
        self._loading = False
        self._timeout: int | None = None
        # The operation owns the credential dialog; keep the Python wrapper
        # alive until the mount callback has run.
        self._operation: Gtk.MountOperation | None = None
        self._closed = False

    def refresh(self, _tab: DirectoryTab | None) -> None:
        """Ask GVfs for network locations without blocking the UI."""
        if self._closed or self._loading:
            return

        self._loading = True
        self._request += 1
        request = self._request
        self.panel.show_loading()
        self._timeout = GLib.timeout_add_seconds(20, self._slow, request)
        # GVolumeMonitor belongs to the main context: read it here, not in the
        # worker. The blocking part is the GVfs ``network:///`` enumeration.
        try:
            volume = volume_places()
        except Exception:  # a broken volume monitor must not break the section
            _LOG.exception("reading GVfs mounts failed")
            volume = []

        worker = threading.Thread(
            target=self._worker,
            args=(request, volume),
            name="volna-network",
            daemon=True,
        )
        worker.start()

    def close(self) -> None:
        self._closed = True
        self._request += 1
        self._operation = None
        self._clear_timeout()

    def _worker(self, request: int, volume: list[NetworkPlace]) -> None:
        """Read GVfs off the UI thread and deliver the answer to the main loop."""
        try:
            view = read_network(volume)
        except Exception:  # the worker must not die with the exception unseen
            _LOG.exception("network discovery failed")
            view = NetworkView(error="Не удалось прочитать список сети")

        GLib.idle_add(self._ready, request, view)

    def _ready(self, request: int, view: NetworkView) -> bool:
        if self._closed or request != self._request:
            return False

        self._loading = False
        self._clear_timeout()
        self.panel.show(view)
        if view.error:
            self._on_error(view.error)
        return False

    def _slow(self, request: int) -> bool:
        """Stop the loading state after 20 s; a late answer still replaces it."""
        self._timeout = None
        if request != self._request or not self._loading:
            return False

        self._loading = False
        self._on_error("Сеть не отвечает")
        self.panel.show_message(
            "Сеть не отвечает",
            "GVfs не ответил за 20 секунд. Откройте раздел ещё раз, чтобы повторить.",
        )
        return False

    def _clear_timeout(self) -> None:
        if self._timeout is not None:
            GLib.source_remove(self._timeout)
            self._timeout = None

    def _on_select(self, place: NetworkPlace) -> None:
        """A row: open a mounted share, or mount it and then open it."""
        if place.path is not None:
            self._on_open_path(place.path)
            return

        self._on_note(f"Подключение: {place.label}")
        self._operation = Gtk.MountOperation(parent=self._parent)
        mount_place(place, self._operation, self._on_mounted)

    def _on_mounted(self, path: Path | None, error: str) -> None:
        self._operation = None
        if self._closed:
            return

        if error:
            self._on_error(error)
            return

        if path is None or not path.is_dir():
            self._on_error("Подключённая папка недоступна")
            return

        self._on_open_path(path)
        self.refresh(None)
