"""Live volume changes: the event behind a refreshed «Устройства».

Two things change while the window is open: the mount table (a stick is
mounted, a volume is unmounted, a container mounts a tmpfs) and the set of
attached volumes (a stick is plugged in or pulled out before it is mounted).
``/proc/mounts`` is generated on read and inotify sees no change on it, so the
sources are GLib's monitors: :class:`Gio.UnixMountMonitor` for the table and
:class:`Gio.VolumeMonitor` for volumes and drives
(design/decisions/panels/devices-live-update.md,
design/decisions/panels/devices-unmounted.md).

One event produces a burst of table updates, so the watcher coalesces them in a
short window and calls back once. The first event starts the timer and later
ones do not postpone it, so a steady stream still produces one refresh per
window. There is no polling here: between events the monitors do nothing, and
closing the window disconnects every handler and drops a pending refresh
(R-REBIND).

No Gtk import: Gio needs no display, so the watcher is testable headless.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Protocol, cast

import gi

from ..i18n import _

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from ..volumes import VOLUME_SIGNALS  # noqa: E402

_LOG = logging.getLogger("volna.devices.watch")

# One quiet window before the refresh: a mount writes several table lines and
# the section reads the whole table, so a short pause collapses them into one.
DEBOUNCE_MS = 200


class EventMonitor(Protocol):
    """What the watcher needs from a GLib monitor; tests fake it."""

    def connect(self, signal: str, handler: Callable[..., None]) -> int: ...

    def disconnect(self, handler_id: int) -> None: ...


class DeviceWatcher:
    """Call ``on_change`` once after the mount table or the volumes change.

    ``monitor`` and ``volume_monitor`` are injectable so a test can drive the
    events without touching this machine's mounts. ``available`` and
    ``volumes_available`` say whether each source works; ``problem`` and
    ``volumes_problem`` then carry the technical reason and the window journals
    the degraded feature once (R-DEGRADE).
    """

    def __init__(
        self,
        on_change: Callable[[], None],
        *,
        monitor: EventMonitor | None = None,
        volume_monitor: EventMonitor | None = None,
        debounce_ms: int = DEBOUNCE_MS,
    ) -> None:
        self._on_change = on_change
        self._debounce_ms = debounce_ms
        self._timer: int | None = None
        self._connections: list[tuple[EventMonitor, int]] = []
        self._closed = False
        self.problem = ""
        self.volumes_problem = ""

        self._monitor, self.problem = _acquire(
            monitor, _platform_monitor, "mount-table monitor"
        )
        if self._monitor is None:
            self.problem = self.problem or _("Gio.UnixMountMonitor is unavailable")
            _LOG.warning("the mount table will not be watched; the list stays as is")
        else:
            self._connect(self._monitor, ("mounts-changed",))

        self._volume_monitor, self.volumes_problem = _acquire(
            volume_monitor, _platform_volume_monitor, "volume monitor"
        )
        if self._volume_monitor is None:
            self.volumes_problem = self.volumes_problem or _(
                "Gio.VolumeMonitor is unavailable"
            )
            _LOG.warning("the volumes will not be watched; the list stays as is")
        else:
            self._connect(self._volume_monitor, VOLUME_SIGNALS)

    @property
    def available(self) -> bool:
        """Whether mount-table events work; :attr:`problem` says why not."""
        return self._monitor is not None

    @property
    def volumes_available(self) -> bool:
        """Whether volume events work; :attr:`volumes_problem` says why not."""
        return self._volume_monitor is not None

    def close(self) -> None:
        """Disconnect and drop a pending refresh; safe to call twice."""
        if self._closed:
            return

        self._closed = True
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None
        for source, handler in self._connections:
            source.disconnect(handler)
        self._connections.clear()

    def _connect(self, source: EventMonitor, signals: tuple[str, ...]) -> None:
        for signal in signals:
            handler = source.connect(signal, self._on_signal)
            self._connections.append((source, handler))

    def _on_signal(self, _source: object, _item: object = None) -> None:
        if self._closed or self._timer is not None:
            return

        self._timer = GLib.timeout_add(self._debounce_ms, self._flush)

    def _flush(self) -> bool:
        self._timer = None
        if self._closed:
            return False

        self._on_change()
        return False


def _acquire(
    injected: EventMonitor | None,
    factory: Callable[[], EventMonitor],
    name: str,
) -> tuple[EventMonitor | None, str]:
    """The monitor to watch, and the technical reason when there is none."""
    if injected is not None:
        return injected, ""

    try:
        return factory(), ""
    except (AttributeError, GLib.Error) as exc:
        _LOG.warning("cannot create the %s: %s", name, exc)
        return None, str(exc)


def _platform_monitor() -> EventMonitor:
    """GLib's mount-table monitor; raises when this platform has none."""
    return cast(EventMonitor, Gio.UnixMountMonitor.get())


def _platform_volume_monitor() -> EventMonitor:
    """GLib's volume monitor; raises when this platform has none."""
    return cast(EventMonitor, Gio.VolumeMonitor.get())
