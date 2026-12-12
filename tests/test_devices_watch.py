"""Live mount-table changes: one coalesced refresh callback per burst.

The mount table cannot be watched with inotify, so the event source is GLib's
``Gio.UnixMountMonitor``. The tests replace it with a fake: they must not
depend on what this machine mounts or on the platform monitor, and a real
mount in a test would need root.

The watcher imports Gio and GLib but no Gtk, so these tests run headless.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import pytest

pytest.importorskip("gi")


class _FakeMonitor:
    """What ``Gio.UnixMountMonitor`` offers the watcher: connect and disconnect."""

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

    def emit(self) -> None:
        for handler in list(self.handlers.values()):
            handler(self)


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


def _watcher(monitor: _FakeMonitor, calls: list[None], debounce_ms: int = 20):
    from volna.devices_watch import DeviceWatcher

    return DeviceWatcher(
        lambda: calls.append(None), monitor=monitor, debounce_ms=debounce_ms
    )


def test_a_mount_event_refreshes_once() -> None:
    fake = _FakeMonitor()
    calls: list[None] = []
    watcher = _watcher(fake, calls)
    try:
        fake.emit()

        assert _pump_until(lambda: bool(calls))
        assert calls == [None]
    finally:
        watcher.close()


def test_a_burst_of_mount_events_is_coalesced_into_one_refresh() -> None:
    fake = _FakeMonitor()
    calls: list[None] = []
    watcher = _watcher(fake, calls, debounce_ms=50)
    try:
        for _ in range(5):
            fake.emit()

        assert _pump_until(lambda: bool(calls))
        # Nothing else arrives after the first batch: the burst was one change.
        _pump_until(lambda: False, 0.15)
        assert calls == [None]
    finally:
        watcher.close()


def test_close_disconnects_and_drops_a_pending_refresh() -> None:
    fake = _FakeMonitor()
    calls: list[None] = []
    watcher = _watcher(fake, calls, debounce_ms=100)
    try:
        fake.emit()
        watcher.close()

        _pump_until(lambda: False, 0.25)

        assert calls == []
        assert fake.handlers == {}
        assert len(fake.disconnected) == 1
    finally:
        watcher.close()


def test_close_is_idempotent() -> None:
    fake = _FakeMonitor()
    watcher = _watcher(fake, [])
    try:
        watcher.close()
        watcher.close()

        assert len(fake.disconnected) == 1
    finally:
        watcher.close()


def test_a_missing_platform_monitor_degrades_instead_of_raising(monkeypatch) -> None:
    import volna.devices_watch as watch_module

    calls: list[None] = []
    monkeypatch.setattr(watch_module, "_platform_monitor", lambda: None)

    watcher = watch_module.DeviceWatcher(lambda: calls.append(None))

    try:
        assert watcher.available is False
        assert watcher.problem
        assert calls == []
    finally:
        watcher.close()
