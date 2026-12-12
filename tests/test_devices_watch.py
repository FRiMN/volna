"""Live mount-table and volume changes: one coalesced refresh per burst.

The event sources are replaced with fakes: the tests must not depend on what
this machine mounts or on GLib's own monitors, and a real mount would need
root.

The watcher imports Gio and GLib but no Gtk, so these tests run headless.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

pytest.importorskip("gi")

from volna.volumes import VOLUME_SIGNALS  # noqa: E402


class _FakeMonitor:
    """What a GLib monitor offers the watcher: connect and disconnect."""

    def __init__(self) -> None:
        self.handlers: dict[int, Callable[..., None]] = {}
        self.disconnected: list[int] = []
        self._next = 0

    def connect(self, _signal: str, handler: Callable[..., None]) -> int:
        self._next += 1
        self.handlers[self._next] = handler
        return self._next

    def disconnect(self, handler_id: int) -> None:
        self.disconnected.append(handler_id)
        self.handlers.pop(handler_id, None)

    def emit(self, item: object = None) -> None:
        for handler in list(self.handlers.values()):
            handler(self, item)


def _pump_until(predicate: Callable[[], bool], seconds: float = 1.0) -> bool:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if predicate():
            return True
        time.sleep(0.005)

    return predicate()


class _Rig:
    def __init__(self, calls: list[None], *, debounce_ms: int = 20):
        from volna.devices_watch import DeviceWatcher

        self.mounts = _FakeMonitor()
        self.volumes = _FakeMonitor()
        self.calls = calls
        self.watcher = DeviceWatcher(
            lambda: calls.append(None),
            monitor=self.mounts,
            volume_monitor=self.volumes,
            debounce_ms=debounce_ms,
        )

    def close(self) -> None:
        self.watcher.close()


def test_a_mount_event_refreshes_once() -> None:
    calls: list[None] = []
    rig = _Rig(calls)
    try:
        rig.mounts.emit()

        assert _pump_until(lambda: bool(calls))
        assert calls == [None]
    finally:
        rig.close()


def test_a_volume_event_refreshes_once() -> None:
    calls: list[None] = []
    rig = _Rig(calls)
    try:
        # The volume monitor reports plugging and pulling a stick, and a
        # volume-changed when it gains or loses a mount point.
        rig.volumes.emit(object())

        assert _pump_until(lambda: bool(calls))
        assert calls == [None]
    finally:
        rig.close()


def test_a_burst_of_events_is_coalesced_into_one_refresh() -> None:
    calls: list[None] = []
    rig = _Rig(calls, debounce_ms=50)
    try:
        for _ in range(3):
            rig.mounts.emit()
        for _ in range(3):
            rig.volumes.emit(object())

        assert _pump_until(lambda: bool(calls))
        # Nothing else arrives after the first batch: the burst was one change.
        _pump_until(lambda: False, 0.15)
        assert calls == [None]
    finally:
        rig.close()


def test_the_watcher_subscribes_to_every_volume_signal() -> None:
    rig = _Rig([])
    try:
        assert len(rig.mounts.handlers) == 1
        assert len(rig.volumes.handlers) == len(VOLUME_SIGNALS)
    finally:
        rig.close()


def test_close_disconnects_and_drops_a_pending_refresh() -> None:
    calls: list[None] = []
    rig = _Rig(calls, debounce_ms=100)
    try:
        rig.mounts.emit()
        rig.close()

        _pump_until(lambda: False, 0.25)

        assert calls == []
        assert rig.mounts.handlers == {}
        assert rig.volumes.handlers == {}
        assert len(rig.mounts.disconnected) == 1
        assert len(rig.volumes.disconnected) == len(VOLUME_SIGNALS)
    finally:
        rig.close()


def test_close_is_idempotent() -> None:
    rig = _Rig([])
    try:
        rig.close()
        rig.close()

        assert len(rig.mounts.disconnected) == 1
        assert len(rig.volumes.disconnected) == len(VOLUME_SIGNALS)
    finally:
        rig.close()


def test_a_missing_platform_monitor_degrades_instead_of_raising(monkeypatch) -> None:
    import volna.devices_watch as watch_module

    calls: list[None] = []
    monkeypatch.setattr(watch_module, "_platform_monitor", lambda: None)
    monkeypatch.setattr(watch_module, "_platform_volume_monitor", lambda: None)

    watcher = watch_module.DeviceWatcher(lambda: calls.append(None))

    try:
        assert watcher.available is False
        assert watcher.volumes_available is False
        assert watcher.problem
        assert watcher.volumes_problem
        assert calls == []
    finally:
        watcher.close()


def test_a_missing_volume_monitor_keeps_the_mount_table_watched(
    monkeypatch,
) -> None:
    import volna.devices_watch as watch_module

    mount_monitor = _FakeMonitor()
    calls: list[None] = []
    monkeypatch.setattr(watch_module, "_platform_volume_monitor", lambda: None)

    watcher = watch_module.DeviceWatcher(
        lambda: calls.append(None), monitor=mount_monitor, debounce_ms=20
    )
    try:
        assert watcher.available is True
        assert watcher.volumes_available is False
        assert watcher.volumes_problem

        mount_monitor.emit()
        assert _pump_until(lambda: bool(calls))
        assert calls == [None]
    finally:
        watcher.close()
