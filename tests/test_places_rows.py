"""Rows for the optional «Места» groups: bookmarks, volumes and network mounts.

The mapping is pure; the device and network sources are replaced with fakes,
so the tests do not depend on this machine's mounts or GVfs.
"""

from __future__ import annotations

from pathlib import Path

from volna.bookmarks import Bookmark
from volna.devices import DeviceEntry, DeviceList, Mount
from volna.network import NetworkPlace
from volna.places_rows import (
    bookmark_rows,
    device_rows,
    network_rows,
    unmounted_rows,
)
from volna.volumes import RemovableVolume


def _device(path: Path, label: str) -> DeviceEntry:
    return DeviceEntry(
        path=path,
        label=label,
        usage=25.0,
        used=25,
        free=75,
        total=100,
        device="/dev/fake",
        fstype="ext4",
    )


def test_bookmark_rows_keep_the_book_order_and_name() -> None:
    first = Path("/home/frimm/first")
    second = Path("/home/frimm/second")

    rows = bookmark_rows((Bookmark(first, "Первый"), Bookmark(second, "Второй")))

    assert [row.label for row in rows] == ["Первый", "Второй"]
    assert [row.path for row in rows] == [first, second]
    assert [row.icon for row in rows] == ["folder", "folder"]


def test_device_rows_carry_the_volume_and_its_free_space(monkeypatch) -> None:
    import volna.places_rows as places_rows

    disk = Path("/mnt/disk")
    monkeypatch.setattr(
        places_rows, "read_devices", lambda: DeviceList((_device(disk, "disk"),))
    )

    rows = device_rows()

    assert [(row.label, row.path, row.icon) for row in rows] == [
        ("disk", disk, "drive")
    ]
    assert rows[0].summary is not None
    assert "свободно" in rows[0].summary
    assert str(disk) in rows[0].summary


def test_network_rows_merge_system_and_gvfs_mounts(monkeypatch) -> None:
    import volna.places_rows as places_rows

    share = Path("/mnt/share")
    gvfs = Path("/run/user/1000/gvfs/smb-share")
    monkeypatch.setattr(
        places_rows,
        "network_mounts",
        lambda: [Mount("//server/share", str(share), "cifs", False)],
    )
    monkeypatch.setattr(
        places_rows,
        "volume_places",
        lambda: [NetworkPlace("smb://server/gvfs", "gvfs", "SMB", gvfs)],
    )

    rows = network_rows()

    assert [(row.label, row.path, row.icon) for row in rows] == [
        ("share", share, "network"),
        ("gvfs", gvfs, "network"),
    ]
    assert rows[0].summary == f"{share} · cifs"
    assert rows[1].summary == "smb://server/gvfs · SMB"


def test_network_rows_deduplicate_the_same_mount_point(monkeypatch) -> None:
    import volna.places_rows as places_rows

    share = Path("/mnt/share")
    monkeypatch.setattr(
        places_rows,
        "network_mounts",
        lambda: [Mount("//server/share", str(share), "cifs", False)],
    )
    monkeypatch.setattr(
        places_rows,
        "volume_places",
        lambda: [NetworkPlace("smb://server/share", "share", "SMB", share)],
    )

    assert len(network_rows()) == 1


def test_network_rows_skip_gvfs_places_without_a_local_path(monkeypatch) -> None:
    import volna.places_rows as places_rows

    monkeypatch.setattr(places_rows, "network_mounts", lambda: [])
    monkeypatch.setattr(
        places_rows,
        "volume_places",
        lambda: [NetworkPlace("smb://server/", "server", "SMB")],
    )

    assert network_rows() == ()


def test_a_failing_volume_monitor_keeps_the_system_mounts(monkeypatch) -> None:
    import volna.places_rows as places_rows

    share = Path("/mnt/share")
    monkeypatch.setattr(
        places_rows,
        "network_mounts",
        lambda: [Mount("//server/share", str(share), "cifs", False)],
    )

    def broken() -> list[NetworkPlace]:
        raise OSError("session bus is gone")

    monkeypatch.setattr(places_rows, "volume_places", broken)

    assert [row.label for row in network_rows()] == ["share"]


def test_an_empty_source_keeps_the_other_rows(monkeypatch) -> None:
    import volna.places_rows as places_rows

    monkeypatch.setattr(places_rows, "read_devices", lambda: DeviceList())

    assert device_rows() == ()


def test_unmounted_rows_name_the_volume_for_mounting() -> None:
    volume = RemovableVolume("u-1", "usb", "USB disk", "/dev/sdb1")

    rows = unmounted_rows([volume])

    assert [(row.id, row.volume_id, row.label, row.icon) for row in rows] == [
        ("volume:u-1", "u-1", "usb", "drive")
    ]
    assert "не смонтирован" in rows[0].summary
    assert "USB disk" in rows[0].summary
    assert "/dev/sdb1" in rows[0].summary


def test_unmounted_rows_are_empty_without_volumes() -> None:
    assert unmounted_rows([]) == ()
