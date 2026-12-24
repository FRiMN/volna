"""The background scheduler for directory sizes: timing, generations, queue."""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable

import pytest

from volna import folder_size_service
from volna.folder_size import FolderSize
from volna.folder_size_service import FolderSizeService


class _Runner:
    """Drive the service's dispatcher on this thread, like GLib.idle_add."""

    def __init__(self) -> None:
        self.events: queue.Queue[tuple[Callable[..., None], tuple[object, ...]]] = (
            queue.Queue()
        )
        self.service = FolderSizeService(dispatch=self._dispatch)

    def _dispatch(self, callback: Callable[..., None], *args: object) -> None:
        self.events.put((callback, args))

    def pump_until(self, condition: Callable[[], bool], timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            try:
                callback, args = self.events.get(timeout=0.02)
            except queue.Empty:
                continue
            callback(*args)

        return condition()

    def close(self) -> None:
        self.service.close()


@pytest.fixture
def runner() -> _Runner:
    instance = _Runner()
    yield instance
    instance.close()


def test_start_returns_before_the_measurement_finishes(
    runner: _Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = threading.Event()
    release = threading.Event()

    def blocked_measure(path: str, **_kwargs: object) -> FolderSize:
        started.set()
        release.wait(2.0)
        return FolderSize(path, 42, False)

    monkeypatch.setattr(folder_size_service, "measure_folder", blocked_measure)
    batches: list[tuple[int, tuple[FolderSize, ...]]] = []

    runner.service.start(
        1, ["/one"], on_batch=lambda gen, got: batches.append((gen, got))
    )
    assert started.wait(1.0), "the worker never started"
    assert batches == [], "the caller had to wait for the worker"

    release.set()
    assert runner.pump_until(lambda: bool(batches))
    assert batches == [(1, (FolderSize("/one", 42, False),))]


def test_a_previous_generation_is_cancelled_and_never_delivered(
    runner: _Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_started = threading.Event()

    def measure(path: str, *, cancel: threading.Event, **_kwargs: object) -> FolderSize:
        if path == "/old":
            old_started.set()
            while not cancel.is_set():
                time.sleep(0.002)
            return FolderSize(path, 1, False)
        return FolderSize(path, 2, False)

    monkeypatch.setattr(folder_size_service, "measure_folder", measure)
    batches: list[tuple[int, tuple[FolderSize, ...]]] = []

    runner.service.start(
        1, ["/old"], on_batch=lambda gen, got: batches.append((gen, got))
    )
    assert old_started.wait(1.0)

    runner.service.start(
        2, ["/new"], on_batch=lambda gen, got: batches.append((gen, got))
    )
    assert runner.pump_until(lambda: batches)
    assert batches == [(2, (FolderSize("/new", 2, False),))]


def test_add_measures_more_paths_for_the_same_listing(
    runner: _Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        folder_size_service,
        "measure_folder",
        lambda path, **_kwargs: FolderSize(path, len(path), False),
    )
    batches: list[tuple[int, tuple[FolderSize, ...]]] = []

    runner.service.start(
        7, ["/first"], on_batch=lambda gen, got: batches.append((gen, got))
    )
    assert runner.pump_until(
        lambda: any(FolderSize("/first", 6, False) in got for _, got in batches)
    )
    runner.service.add(7, ["/second"])
    assert runner.pump_until(
        lambda: any(FolderSize("/second", 7, False) in got for _, got in batches)
    )
    assert all(gen == 7 for gen, _got in batches)


def test_closing_stops_later_delivery(
    runner: _Runner, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    monkeypatch.setattr(
        folder_size_service,
        "measure_folder",
        lambda path, **_kwargs: (
            release.wait(2.0),
            FolderSize(path, 1, False),
        )[1],
    )
    batches: list[tuple[int, tuple[FolderSize, ...]]] = []

    runner.service.start(
        3, ["/one"], on_batch=lambda gen, got: batches.append((gen, got))
    )
    runner.service.close()
    release.set()
    assert not runner.pump_until(lambda: bool(batches), timeout=0.3)
