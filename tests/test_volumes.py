"""Removable volumes without a mount point: discovery and mounting.

The volume monitor is replaced with fakes: the tests must not depend on what
this machine has plugged in, and mounting a real device would need the user's
password. GLib is used as-is (no display needed).
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("gi")

from gi.repository import Gio, GLib  # noqa: E402

from volna.volumes import (  # noqa: E402
    MOUNT_CANCELLED,
    RemovableVolume,
    find_volume,
    mount_volume,
    read_volumes,
)

_GIO = Gio.io_error_quark()


class _Drive:
    def __init__(self, name: str = "USB disk", *, removable: bool = True) -> None:
        self._name = name
        self._removable = removable

    def get_name(self) -> str:
        return self._name

    def is_removable(self) -> bool:
        return self._removable


class _Root:
    def __init__(self, path: Path | None) -> None:
        self._path = path

    def get_path(self) -> str | None:
        return str(self._path) if self._path is not None else None


class _Mount:
    def __init__(self, path: Path | None) -> None:
        self._path = path

    def get_root(self) -> _Root:
        return _Root(self._path)


_NO_DRIVE = object()


class _Volume:
    def __init__(
        self,
        name: str = "usb",
        *,
        mount: _Mount | None = None,
        drive: _Drive | None | object = _NO_DRIVE,
        uuid: str | None = None,
        device: str | None = None,
        can_mount: bool = True,
    ) -> None:
        self._name = name
        self._mount = mount
        self._drive = _Drive() if drive is _NO_DRIVE else drive
        self._uuid = uuid
        self._device = device
        self._can_mount = can_mount

    def get_name(self) -> str:
        return self._name

    def get_mount(self) -> _Mount | None:
        return self._mount

    def get_drive(self) -> _Drive | None:
        return self._drive

    def get_uuid(self) -> str | None:
        return self._uuid

    def can_mount(self) -> bool:
        return self._can_mount

    def get_identifier(self, kind: str) -> str | None:
        if kind == Gio.VOLUME_IDENTIFIER_KIND_UNIX_DEVICE:
            return self._device
        return None


class _MountingVolume(_Volume):
    """A volume that records the mount request so the test can finish it."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.completion: tuple[object, object, object] | None = None
        self.error: GLib.Error | None = None
        self.cancellable: object = None

    def mount(
        self,
        _flags: object,
        _operation: object,
        _cancellable: object,
        callback: object,
        volume: object,
        on_done: object,
    ) -> None:
        self.cancellable = _cancellable
        self.completion = (callback, volume, on_done)

    def mount_finish(self, _result: object) -> bool:
        if self.error is not None:
            raise self.error
        return True

    def complete(self, mount: _Mount | None) -> None:
        assert self.completion is not None
        self._mount = mount
        callback, volume, on_done = self.completion
        callback(volume, None, volume, on_done)  # type: ignore[operator]


class _Monitor:
    def __init__(self, volumes: list[_Volume]) -> None:
        self._volumes = volumes

    def get_volumes(self) -> list[_Volume]:
        return list(self._volumes)


def _gio_error(code: Gio.IOErrorEnum, message: str) -> GLib.Error:
    return GLib.Error.new_literal(_GIO, message, int(code))


def _entry(volume: _Volume, monitor: _Monitor | None = None) -> RemovableVolume | None:
    rows = read_volumes(monitor or _Monitor([volume]))
    return rows[0] if rows else None


# -- discovery ---------------------------------------------------------------


def test_an_unmounted_removable_volume_is_a_row() -> None:
    volume = _Volume("usb", uuid="u-1", device="/dev/sdb1")

    entry = _entry(volume)

    assert entry == RemovableVolume(
        id="u-1", label="usb", drive="USB disk", device="/dev/sdb1"
    )


def test_a_mounted_volume_is_not_an_unmounted_row() -> None:
    volume = _Volume("usb", mount=_Mount(Path("/media/usb")))

    assert _entry(volume) is None


def test_a_fixed_drive_is_not_shown() -> None:
    volume = _Volume("disk", drive=_Drive("ST2000", removable=False))

    assert _entry(volume) is None


def test_a_volume_without_a_drive_is_not_shown() -> None:
    assert _entry(_Volume("loop", drive=None)) is None


def test_a_volume_that_cannot_be_mounted_is_not_shown() -> None:
    volume = _Volume("broken", can_mount=False)

    assert _entry(volume) is None


def test_the_label_falls_back_to_the_device_name() -> None:
    volume = _Volume("", device="/dev/sdb1")

    entry = _entry(volume)

    assert entry is not None
    assert entry.label == "sdb1"


def test_the_id_prefers_uuid_then_device_then_name() -> None:
    def entry_id(**kwargs: object) -> str | None:
        found = _entry(_Volume("usb", **kwargs))  # type: ignore[arg-type]
        return found.id if found is not None else None

    assert entry_id(uuid="u-1", device="/dev/sdb1") == "u-1"
    assert entry_id(device="/dev/sdb1") == "/dev/sdb1"
    assert entry_id() == "usb"


def test_rows_are_sorted_by_label() -> None:
    monitor = _Monitor(
        [
            _Volume("beta", uuid="b", device="/dev/sdb1"),
            _Volume("alpha", uuid="a", device="/dev/sdc1"),
        ]
    )

    assert [row.label for row in read_volumes(monitor)] == ["alpha", "beta"]


def test_a_broken_monitor_degrades_to_no_rows(caplog) -> None:
    class _Broken:
        def get_volumes(self) -> list[object]:
            raise AttributeError("no volume monitor")

    assert read_volumes(_Broken()) == []
    assert "cannot list removable volumes" in caplog.text


# -- mounting ----------------------------------------------------------------


def _mount(
    volume: _MountingVolume, volume_id: str = "u-1"
) -> list[tuple[Path | None, str]]:
    done: list[tuple[Path | None, str]] = []
    mount_volume(
        volume_id,
        object(),  # type: ignore[arg-type]
        lambda path, error: done.append((path, error)),
        monitor=_Monitor([volume]),
    )
    return done


def test_mount_reports_the_local_path() -> None:
    volume = _MountingVolume("usb", uuid="u-1", device="/dev/sdb1")
    done = _mount(volume)

    assert volume.completion is not None
    volume.complete(_Mount(Path("/run/media/u/usb")))

    assert done == [(Path("/run/media/u/usb"), "")]


def test_a_cancelled_dialog_is_not_an_error() -> None:
    volume = _MountingVolume("usb", uuid="u-1")
    volume.error = _gio_error(Gio.IOErrorEnum.CANCELLED, "cancelled")
    done = _mount(volume)

    volume.complete(None)

    assert done == [(None, MOUNT_CANCELLED)]


def test_a_failed_mount_names_the_volume_and_the_reason() -> None:
    volume = _MountingVolume("usb", uuid="u-1")
    volume.error = _gio_error(Gio.IOErrorEnum.FAILED, "not authorized")
    done = _mount(volume)

    volume.complete(None)

    assert done and done[0][0] is None
    assert "Не удалось подключить «usb»" in done[0][1]
    assert "not authorized" in done[0][1]


def test_a_mount_without_a_local_path_is_reported() -> None:
    volume = _MountingVolume("usb", uuid="u-1")
    done = _mount(volume)

    volume.complete(_Mount(None))

    assert done == [(None, "Том подключён, но локального пути нет")]


def test_find_volume_names_an_attached_unmounted_volume() -> None:
    volume = _Volume("usb", uuid="u-1", device="/dev/sdb1")

    found = find_volume("u-1", _Monitor([volume]))

    assert found is not None
    assert found.label == "usb"


def test_find_volume_returns_none_when_it_is_gone() -> None:
    assert find_volume("u-1", _Monitor([])) is None


def test_mount_hands_the_cancellable_to_gio() -> None:
    volume = _MountingVolume("usb", uuid="u-1")
    token = object()

    mount_volume(
        "u-1",
        object(),  # type: ignore[arg-type]
        lambda _path, _error: None,
        cancellable=token,  # type: ignore[arg-type]
        monitor=_Monitor([volume]),
    )

    assert volume.cancellable is token


def test_a_vanished_volume_is_reported() -> None:
    done: list[tuple[Path | None, str]] = []

    mount_volume(
        "gone",
        object(),  # type: ignore[arg-type]
        lambda path, error: done.append((path, error)),
        monitor=_Monitor([]),
    )

    assert done == [(None, "Том больше не подключён")]
