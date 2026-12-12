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
    STOP_CANCELLED,
    UNMOUNT_CANCELLED,
    RemovableVolume,
    find_mounted_volume,
    find_volume,
    mount_volume,
    read_mounted_volumes,
    read_volumes,
    stop_drive,
    stoppable_drive_mounts,
    unmount_volume,
)

_GIO = Gio.io_error_quark()


class _Drive:
    def __init__(
        self,
        name: str = "USB disk",
        *,
        removable: bool = True,
        can_stop: bool = True,
    ) -> None:
        self._name = name
        self._removable = removable
        self._can_stop = can_stop
        self.volumes: list[_Volume] = []

    def get_name(self) -> str:
        return self._name

    def is_removable(self) -> bool:
        return self._removable

    def can_stop(self) -> bool:
        return self._can_stop

    def get_volumes(self) -> list[_Volume]:
        return list(self.volumes)


class _StoppingDrive(_Drive):
    """A drive that records the stop request so the test can finish it."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.completion: tuple[object, object, object] | None = None
        self.error: GLib.Error | None = None
        self.cancellable: object = None

    def stop(
        self,
        _flags: object,
        _operation: object,
        cancellable: object,
        callback: object,
        drive: object,
        on_done: object,
    ) -> None:
        self.cancellable = cancellable
        self.completion = (callback, drive, on_done)

    def stop_finish(self, _result: object) -> bool:
        if self.error is not None:
            raise self.error
        return True

    def complete(self) -> None:
        assert self.completion is not None
        callback, drive, on_done = self.completion
        callback(self, None, drive, on_done)  # type: ignore[operator]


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


class _UnmountingMount(_Mount):
    """A mount that records the unmount request so the test can finish it."""

    def __init__(self, path: Path | None) -> None:
        super().__init__(path)
        self.completion: tuple[object, object, object] | None = None
        self.error: GLib.Error | None = None
        self.cancellable: object = None

    def unmount_with_operation(
        self,
        _flags: object,
        _operation: object,
        cancellable: object,
        callback: object,
        volume: object,
        on_done: object,
    ) -> None:
        self.cancellable = cancellable
        self.completion = (callback, volume, on_done)

    def unmount_with_operation_finish(self, _result: object) -> bool:
        if self.error is not None:
            raise self.error
        return True

    def complete(self) -> None:
        assert self.completion is not None
        callback, volume, on_done = self.completion
        callback(self, None, volume, on_done)  # type: ignore[operator]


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


def test_an_unmountable_volume_is_reported_with_its_mount_point() -> None:
    mount = _UnmountingMount(Path("/media/frimn/archive6"))
    volume = _Volume("archive6", mount=mount, uuid="a-6", device="/dev/sda1")

    rows = read_mounted_volumes(_Monitor([volume]))

    assert [(row.path, row.id, row.label) for row in rows] == [
        (Path("/media/frimn/archive6"), "a-6", "archive6")
    ]


def test_system_mounts_are_not_offered_for_unmount() -> None:
    root = _Volume("root", mount=_Mount(Path("/")), uuid="r")
    home = _Volume("home", mount=_Mount(Path("/home")), uuid="h")
    home_dir = Path.home()

    rows = read_mounted_volumes(_Monitor([root, home]))

    assert all(row.path != Path("/") for row in rows)
    assert all(row.path not in home_dir.parents for row in rows)


def test_find_mounted_volume_matches_the_mount_point() -> None:
    volume = _Volume(
        "archive6",
        mount=_Mount(Path("/media/frimn/archive6")),
        uuid="a-6",
    )
    monitor = _Monitor([volume])

    assert find_mounted_volume(Path("/media/frimn/archive6"), monitor) is not None
    assert find_mounted_volume(Path("/media/frimn/other"), monitor) is None


def test_a_mounted_drive_reports_whether_it_can_be_stopped() -> None:
    drive = _Drive(can_stop=True)
    volume = _Volume("usb", mount=_Mount(Path("/media/usb")), uuid="u-1", drive=drive)
    drive.volumes = [volume]

    rows = read_mounted_volumes(_Monitor([volume]))

    assert [(row.path, row.can_stop) for row in rows] == [(Path("/media/usb"), True)]


def test_a_drive_that_cannot_stop_is_not_reported_as_stoppable() -> None:
    drive = _Drive(can_stop=False)
    volume = _Volume("disk", mount=_Mount(Path("/media/disk")), uuid="d-1", drive=drive)
    drive.volumes = [volume]

    rows = read_mounted_volumes(_Monitor([volume]))

    assert rows[0].can_stop is False


def test_a_stoppable_drive_lists_every_mounted_volume() -> None:
    drive = _Drive("Seagate", can_stop=True)
    first = _Volume("one", mount=_Mount(Path("/media/one")), uuid="1", drive=drive)
    second = _Volume("two", mount=_Mount(Path("/media/two")), uuid="2", drive=drive)
    drive.volumes = [first, second]

    target = stoppable_drive_mounts(Path("/media/one"), _Monitor([first, second]))

    assert target == ("Seagate", (Path("/media/one"), Path("/media/two")))


def test_a_drive_without_stop_has_no_target() -> None:
    drive = _Drive(can_stop=False)
    volume = _Volume("disk", mount=_Mount(Path("/media/disk")), uuid="d-1", drive=drive)
    drive.volumes = [volume]

    assert stoppable_drive_mounts(Path("/media/disk"), _Monitor([volume])) is None


def test_stop_drive_reports_success() -> None:
    drive = _StoppingDrive("USB", can_stop=True)
    volume = _Volume("usb", mount=_Mount(Path("/media/usb")), uuid="u-1", drive=drive)
    drive.volumes = [volume]
    done: list[str] = []

    stop_drive(Path("/media/usb"), object(), done.append, monitor=_Monitor([volume]))  # type: ignore[arg-type]
    drive.complete()

    assert done == [""]


def test_a_cancelled_stop_is_not_an_error() -> None:
    drive = _StoppingDrive("USB", can_stop=True)
    volume = _Volume("usb", mount=_Mount(Path("/media/usb")), uuid="u-1", drive=drive)
    drive.volumes = [volume]
    drive.error = _gio_error(Gio.IOErrorEnum.CANCELLED, "cancelled")
    done: list[str] = []

    stop_drive(Path("/media/usb"), object(), done.append, monitor=_Monitor([volume]))  # type: ignore[arg-type]
    drive.complete()

    assert done == [STOP_CANCELLED]


def test_a_failed_stop_names_the_drive_and_the_reason() -> None:
    drive = _StoppingDrive("USB", can_stop=True)
    volume = _Volume("usb", mount=_Mount(Path("/media/usb")), uuid="u-1", drive=drive)
    drive.volumes = [volume]
    drive.error = _gio_error(Gio.IOErrorEnum.BUSY, "device is busy")
    done: list[str] = []

    stop_drive(Path("/media/usb"), object(), done.append, monitor=_Monitor([volume]))  # type: ignore[arg-type]
    drive.complete()

    assert done and "Не удалось извлечь «USB»" in done[0]
    assert "device is busy" in done[0]


def test_a_drive_that_cannot_stop_is_reported() -> None:
    drive = _Drive("SATA", can_stop=False)
    volume = _Volume("disk", mount=_Mount(Path("/media/disk")), uuid="d-1", drive=drive)
    drive.volumes = [volume]
    done: list[str] = []

    stop_drive(Path("/media/disk"), object(), done.append, monitor=_Monitor([volume]))  # type: ignore[arg-type]

    assert done == ["Диск не поддерживает безопасное извлечение"]


def test_unmount_reports_success() -> None:
    mount = _UnmountingMount(Path("/media/frimn/archive6"))
    volume = _Volume("archive6", mount=mount, uuid="a-6")
    done: list[str] = []

    unmount_volume(
        "a-6",
        object(),  # type: ignore[arg-type]
        done.append,
        monitor=_Monitor([volume]),
    )
    mount.complete()

    assert done == [""]


def test_a_cancelled_unmount_is_not_an_error() -> None:
    mount = _UnmountingMount(Path("/media/frimn/archive6"))
    mount.error = _gio_error(Gio.IOErrorEnum.CANCELLED, "cancelled")
    volume = _Volume("archive6", mount=mount, uuid="a-6")
    done: list[str] = []

    unmount_volume(
        "a-6",
        object(),  # type: ignore[arg-type]
        done.append,
        monitor=_Monitor([volume]),
    )
    mount.complete()

    assert done == [UNMOUNT_CANCELLED]


def test_a_failed_unmount_names_the_volume_and_the_reason() -> None:
    mount = _UnmountingMount(Path("/media/frimn/archive6"))
    mount.error = _gio_error(Gio.IOErrorEnum.BUSY, "target is busy")
    volume = _Volume("archive6", mount=mount, uuid="a-6")
    done: list[str] = []

    unmount_volume(
        "a-6",
        object(),  # type: ignore[arg-type]
        done.append,
        monitor=_Monitor([volume]),
    )
    mount.complete()

    assert done and "Не удалось отмонтировать «archive6»" in done[0]
    assert "target is busy" in done[0]


def test_unmounting_a_volume_that_is_gone_is_reported() -> None:
    done: list[str] = []

    unmount_volume(
        "gone",
        object(),  # type: ignore[arg-type]
        done.append,
        monitor=_Monitor([]),
    )

    assert done == ["Том уже отключён"]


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
