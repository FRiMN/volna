"""Left panel section «Сеть»: mounted shares and GVfs-discovered servers."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from ..sections_base import LeftSection  # noqa: E402
from ..tab import DirectoryTab  # noqa: E402
from .model import (  # noqa: E402
    NetworkPlace,
    NetworkView,
    mount_place,
    read_network,
    volume_places,
)
from .panel import NetworkPanel  # noqa: E402

_LOG = logging.getLogger("volna.network")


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
            view = NetworkView(error=_("Failed to read the network list"))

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
        self._on_error(_("The network is not responding"))
        self.panel.show_message(
            _("The network is not responding"),
            _(
                "GVfs did not respond within 20 seconds. Open the section again to retry."
            ),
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

        self._on_note(_("Connecting: %(label)s") % {"label": place.label})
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
            self._on_error(_("The connected folder is unavailable"))
            return

        self._on_open_path(path)
        self.refresh(None)
