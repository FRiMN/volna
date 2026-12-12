"""Live mount-table changes: the event behind a refreshed «Устройства».

The list of volumes changes while the window is open: a stick is plugged in and
mounted, a volume is unmounted, a container mounts a tmpfs. ``/proc/mounts`` is
generated on read and inotify sees no change on it, so the event source is
GLib's :class:`Gio.UnixMountMonitor`: it watches the mount table with whatever
the platform offers and is the same source for every mount, not only for the
udisks-managed ones (design/decisions/panels/devices-live-update.md).

One mount produces a burst of table updates, so the watcher coalesces them in a
short window and calls back once. The first event starts the timer and later
ones do not postpone it, so a steady stream still produces one refresh per
window. There is no polling here: between events the monitor does nothing, and
closing the window disconnects the handler and drops a pending refresh
(R-REBIND).

No Gtk import: Gio needs no display, so the watcher is testable headless.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Protocol, cast

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

_LOG = logging.getLogger("volna.devices_watch")

# One quiet window before the refresh: a mount writes several table lines and
# the section reads the whole table, so a short pause collapses them into one.
DEBOUNCE_MS = 200


class MountTableMonitor(Protocol):
    """What the watcher needs from ``Gio.UnixMountMonitor``; tests fake it."""

    def connect(self, signal: str, handler: Callable[..., None]) -> int: ...

    def disconnect(self, handler_id: int) -> None: ...


class DeviceWatcher:
    """Call ``on_change`` once after the mount table changes.

    ``monitor`` is injectable so a test can drive the event without touching
    this machine's mounts. ``available`` is false when the platform has no
    mount-table monitor; ``problem`` then carries the technical reason and the
    window journals the degraded feature once (R-DEGRADE).
    """

    def __init__(
        self,
        on_change: Callable[[], None],
        *,
        monitor: MountTableMonitor | None = None,
        debounce_ms: int = DEBOUNCE_MS,
    ) -> None:
        self._on_change = on_change
        self._debounce_ms = debounce_ms
        self._timer: int | None = None
        self._handler = 0
        self._closed = False
        self.problem = ""

        self._monitor: MountTableMonitor | None = monitor
        if self._monitor is None:
            try:
                self._monitor = _platform_monitor()
            except (AttributeError, GLib.Error) as exc:
                _LOG.warning("cannot create the mount-table monitor: %s", exc)
                self._monitor = None
                self.problem = str(exc)

        if self._monitor is None:
            _LOG.warning("the mount table will not be watched; the list stays as is")
            self.problem = self.problem or "Gio.UnixMountMonitor недоступен"
        else:
            self._handler = self._monitor.connect(
                "mounts-changed", self._on_mounts_changed
            )

    @property
    def available(self) -> bool:
        """Whether live updates work; :attr:`problem` says why when they do not."""
        return self._monitor is not None

    def close(self) -> None:
        """Disconnect and drop a pending refresh; safe to call twice."""
        if self._closed:
            return

        self._closed = True
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        if self._monitor is not None and self._handler:
            self._monitor.disconnect(self._handler)
            self._handler = 0

    def _on_mounts_changed(self, _monitor: Gio.UnixMountMonitor) -> None:
        if self._closed or self._timer is not None:
            return

        self._timer = GLib.timeout_add(self._debounce_ms, self._flush)

    def _flush(self) -> bool:
        self._timer = None
        if self._closed:
            return False

        self._on_change()
        return False


def _platform_monitor() -> MountTableMonitor:
    """GLib's mount-table monitor; raises when this platform has none."""
    return cast(MountTableMonitor, Gio.UnixMountMonitor.get())
