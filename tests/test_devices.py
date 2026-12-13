"""Devices left-panel section: volume discovery and the row renderer.

``read_devices`` parses ``/proc/mounts`` and dedupes by device number; the
:class:`DevicesPanel` renders the entries the window hands it and reports a
click as the row's path. The discovery tests pin the parsing rules with the
filesystem calls mocked, so they do not depend on what this machine actually
mounts; the panel tests build the real widgets under a private display.

The ``volna`` imports are lazy: ``devices`` imports Gtk, and Gtk must not be
imported before the ``gtk_display`` fixture has started its private Xvfb.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("gi")


class _Usage:
    """What ``shutil.disk_usage`` returns: shares, not a real statvfs result."""

    def __init__(self, used: int, free: int, total: int) -> None:
        self.used = used
        self.free = free
        self.total = total


def _install_fs(
    monkeypatch: pytest.MonkeyPatch,
    mounts: list[str],
    *,
    usage_pcent: dict[str, float] | None = None,
    total: int = 100 * 1024**3,
    devs: dict[str, int] | None = None,
    failing: set[str] | None = None,
    fstype: str = "ext4",
    fstypes: dict[str, str] | None = None,
    readonly: bool = False,
) -> None:
    """Point ``read_devices`` at controlled mounts and disk usage.

    The fakes replace the ``os`` and ``shutil`` names on the devices module, so
    patching ``os.stat`` here does not leak onto the real ``os`` used elsewhere.
    Each mount gets a distinct device number by default; pass ``devs`` to make
    two points read as one device.
    """
    import volna.devices.model as devices

    usage_pcent = usage_pcent or {point: 50.0 for point in mounts}
    devs = devs if devs is not None else {point: i for i, point in enumerate(mounts)}
    failing = failing or set()

    class _Stat:
        def stat(self, point: str, *_args: object, **_kw: object) -> SimpleNamespace:
            if point in failing:
                raise OSError("permission denied")
            return SimpleNamespace(st_dev=devs[point])

    class _Shutil:
        def disk_usage(self, point: object) -> _Usage:
            key = str(point)
            used = int(total * usage_pcent.get(key, 0.0) / 100)
            return _Usage(used, total - used, total)

    fstypes = fstypes or {}
    table = [
        devices.Mount(f"/dev/fake{index}", point, fstypes.get(point, fstype), readonly)
        for index, point in enumerate(mounts)
    ]
    monkeypatch.setattr(
        devices, "_mounts", lambda: sorted(table, key=lambda mount: mount.point)
    )
    monkeypatch.setattr(devices, "os", _Stat())
    monkeypatch.setattr(devices, "shutil", _Shutil())


def _read_devices():
    from volna.devices import read_devices

    return read_devices().entries


def _names(entries: list) -> list[Path]:
    return [entry.path for entry in entries]


# -- discovery: the parsing rules, filesystem mocked --------------------------


def test_read_devices_keeps_the_root_and_storage_roots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fs(monkeypatch, ["/", "/home", "/mnt/usb"])

    entries = _read_devices()

    assert _names(entries) == [Path("/"), Path("/home"), Path("/mnt/usb")]
    assert all(entry.usage == 50.0 for entry in entries)


def test_read_devices_drops_pseudo_filesystems(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fs(
        monkeypatch,
        [
            "/",
            "/proc",
            "/dev",
            "/sys",
            "/run",
            "/boot",
            "/tmp",
            "/etc",
            "/var",
            "/usr",
            "/lib",
            "/snap",
            "/initrd",
            "/root",
        ],
    )

    entries = _read_devices()

    assert _names(entries) == [Path("/")]


def test_read_devices_drops_nested_bind_mounts(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fs(monkeypatch, ["/home", "/home/nik", "/home/nik/project"])

    entries = _read_devices()

    # The point itself is not nested in itself: only a point strictly inside
    # another mount is a bind mount, and the root of the tree is the one kept.
    assert _names(entries) == [Path("/home")]


def test_read_devices_dedupes_by_device_number(monkeypatch: pytest.MonkeyPatch) -> None:
    # / and /home read as one device -> reported once, under the first point.
    _install_fs(monkeypatch, ["/", "/home"], devs={"/": 1, "/home": 1})

    entries = _read_devices()

    assert _names(entries) == [Path("/")]


def test_read_devices_reports_the_shortest_path_of_a_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fs(monkeypatch, ["/media/small", "/media"])

    entries = _read_devices()

    assert _names(entries) == [Path("/media")]


def test_read_devices_skips_an_unreadable_mount(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fs(monkeypatch, ["/", "/home"], failing={"/home"})

    entries = _read_devices()

    assert _names(entries) == [Path("/")]


def test_read_devices_reports_an_unreadable_mount_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import volna.devices.model as devices

    monkeypatch.setattr(devices, "_mounts", lambda: None)

    found = devices.read_devices()

    assert found.entries == ()
    assert "Не удалось прочитать" in found.error


def test_read_devices_keeps_an_empty_table_without_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import volna.devices.model as devices

    monkeypatch.setattr(devices, "_mounts", lambda: [])

    found = devices.read_devices()

    assert found.entries == ()
    assert found.error == ""


def test_read_devices_real_root_is_present() -> None:
    assert Path("/") in _names(_read_devices())


def test_read_devices_real_entries_are_valid() -> None:
    for entry in _read_devices():
        assert 0.0 <= entry.usage <= 100.0
        assert entry.used <= entry.total
        assert entry.free <= entry.total
        assert entry.label


def test_read_devices_reports_the_device_node_and_filesystem(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fs(monkeypatch, ["/"], fstype="btrfs")

    entry = _read_devices()[0]

    assert entry.device == "/dev/fake0"
    assert entry.fstype == "btrfs"


def test_read_devices_reports_used_free_and_total_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fs(monkeypatch, ["/"], usage_pcent={"/": 25.0}, total=100 * 1024**3)

    entry = _read_devices()[0]

    assert entry.total == 100 * 1024**3
    assert entry.used == 25 * 1024**3
    assert entry.free == 75 * 1024**3
    assert entry.usage == 25.0


def test_read_devices_reports_a_read_only_mount(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fs(monkeypatch, ["/media/cd"], readonly=True)

    assert _read_devices()[0].readonly is True


def test_read_devices_drops_network_filesystems(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fs(
        monkeypatch,
        ["/", "/mnt/nas", "/media/usb"],
        fstypes={"/mnt/nas": "cifs", "/media/usb": "ext4"},
    )

    entries = _read_devices()

    # The CIFS share belongs to «Сеть»; the local stick stays in «Устройства».
    assert _names(entries) == [Path("/"), Path("/media/usb")]


@pytest.mark.parametrize(
    ("fstype", "remote"),
    [
        ("cifs", True),
        ("nfs4", True),
        ("fuse.sshfs", True),
        ("davfs", True),
        ("ext4", False),
        ("btrfs", False),
        ("fuse.gvfsd-fuse", False),
    ],
)
def test_is_network_fs(fstype: str, remote: bool) -> None:
    from volna.devices import is_network_fs

    assert is_network_fs(fstype) is remote


def test_network_mounts_lists_the_remote_filesystems(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import volna.devices.model as devices

    table = [
        devices.Mount("/dev/nvme0n1p5", "/", "btrfs", False),
        devices.Mount("//server/share", "/mnt/nas", "cifs", False),
        devices.Mount("server:/export", "/srv/data", "nfs4", True),
        devices.Mount("user@host:/srv", "/home/nik/remote", "fuse.sshfs", False),
    ]
    monkeypatch.setattr(devices, "_mounts", lambda: table)

    mounts = devices.network_mounts()

    assert [mount.point for mount in mounts] == [
        "/mnt/nas",
        "/srv/data",
        "/home/nik/remote",
    ]
    assert [mount.readonly for mount in mounts] == [False, True, False]


def test_network_mounts_are_empty_without_a_mount_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import volna.devices.model as devices

    monkeypatch.setattr(devices, "_mounts", lambda: None)

    assert devices.network_mounts() == []


def test_mount_for_returns_none_without_a_mount_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import volna.devices.model as devices

    monkeypatch.setattr(devices, "_mounts", lambda: None)

    assert devices.mount_for(Path("/")) is None


def test_mount_for_picks_the_longest_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    from volna.devices import mount_for

    _install_fs(monkeypatch, ["/", "/home", "/home/nik/project"])

    assert mount_for(Path("/home/nik/project/file")).point == "/home/nik/project"


def test_mount_for_falls_back_to_the_root(monkeypatch: pytest.MonkeyPatch) -> None:
    from volna.devices import mount_for

    _install_fs(monkeypatch, ["/", "/home"])

    assert mount_for(Path("/tmp/x")).point == "/"


def test_free_space_reports_the_free_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    from volna.devices import free_space

    _install_fs(monkeypatch, ["/"], usage_pcent={"/": 25.0})

    assert free_space(Path("/")) == 75 * 1024**3


def test_mount_short_name_prefers_a_block_device() -> None:
    from volna.devices import Mount

    mount = Mount("/dev/nvme0n1p5", "/home", "btrfs", False)

    assert mount.short_name == "nvme0n1p5"


def test_mount_short_name_falls_back_to_the_filesystem() -> None:
    from volna.devices import Mount

    mount = Mount("/home/nik/.Private", "/home/nik", "ecryptfs", False)

    assert mount.short_name == "ecryptfs"


# -- panel: the renderer -----------------------------------------------------


_GIB = 1024**3


def _entries() -> list:
    from volna.devices import DeviceEntry

    return [
        DeviceEntry(
            Path("/home"),
            "home",
            85.0,
            85 * _GIB,
            15 * _GIB,
            100 * _GIB,
            "/dev/sda1",
            "ext4",
        ),
        DeviceEntry(
            Path("/"),
            "/",
            38.1,
            305 * _GIB,
            490 * _GIB,
            800 * _GIB,
            "/dev/nvme0n1p5",
            "btrfs",
        ),
        DeviceEntry(
            Path("/mnt/usb"),
            "usb",
            10.0,
            10 * _GIB,
            90 * _GIB,
            100 * _GIB,
            "/dev/sdb1",
            "vfat",
        ),
    ]


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _panel(on_select, on_mount=None, on_unmount=None, on_stop=None, **kwargs) -> object:
    from volna.devices.panel import DevicesPanel

    return DevicesPanel(on_select, on_mount, on_unmount, on_stop, **kwargs)


def test_devices_panel_renders_a_row_per_device(gtk_display) -> None:
    panel = _panel(lambda _path: None)
    panel.show(_entries())

    assert len(_by_class(panel.widget, "volna-device-row")) == 3


def test_devices_panel_renders_the_labels_sorted_by_path(gtk_display) -> None:
    panel = _panel(lambda _path: None)
    panel.show(_entries())

    labels = [
        label.get_text() for label in _by_class(panel.widget, "volna-device-name")
    ]

    # sorted by mount point: / , /home, /mnt/usb -> labels "/", "home", "usb"
    assert labels == ["/", "home", "usb"]


def test_devices_panel_tooltip_shows_the_device_statistics(gtk_display) -> None:
    panel = _panel(lambda _path: None)
    panel.show(_entries())

    # the root row is first once sorted by path
    tooltip = _by_class(panel.widget, "volna-device-row")[0].get_tooltip_markup()

    assert "<b>/</b>" in tooltip
    assert "Свободно 490,0 ГиБ из 800,0 ГиБ" in tooltip
    assert "Занято 305,0 ГиБ (38 %)" in tooltip
    assert "Устройство /dev/nvme0n1p5 · btrfs" in tooltip


def test_devices_panel_tooltip_leaves_out_the_device_when_unknown() -> None:
    from volna.devices import DeviceEntry

    panel = _panel(lambda _path: None)
    panel.show([DeviceEntry(Path("/mnt/usb"), "usb", 10.0, 10, 90, 100)])

    tooltip = _by_class(panel.widget, "volna-device-row")[0].get_tooltip_markup()

    assert "Устройство" not in tooltip


def test_devices_panel_tooltip_marks_a_read_only_mount() -> None:
    from volna.devices import DeviceEntry

    panel = _panel(lambda _path: None)
    panel.show(
        [
            DeviceEntry(
                Path("/media/cd"), "cd", 95.0, 95, 5, 100, "/dev/sr0", "iso9660", True
            )
        ]
    )

    tooltip = _by_class(panel.widget, "volna-device-row")[0].get_tooltip_markup()

    assert "Только чтение" in tooltip


def test_devices_panel_renders_no_usage_bar(gtk_display) -> None:
    panel = _panel(lambda _path: None)
    panel.show(_entries())

    assert _by_class(panel.widget, "volna-device-bar") == []


def test_devices_panel_shows_free_space_next_to_the_name(gtk_display) -> None:
    panel = _panel(lambda _path: None)
    panel.show(_entries())

    labels = [
        label.get_text() for label in _by_class(panel.widget, "volna-device-free-space")
    ]

    assert labels == ["490,0 ГиБ", "15,0 ГиБ", "90,0 ГиБ"]


def test_devices_panel_marks_low_free_space_in_red(gtk_display) -> None:
    panel = _panel(lambda _path: None, low_space_threshold=20)
    panel.show(_entries())

    labels = _by_class(panel.widget, "volna-device-free-space")
    assert [label.has_css_class("is-low") for label in labels] == [False, True, False]


def test_devices_panel_names_low_space_in_the_tooltip(gtk_display) -> None:
    panel = _panel(lambda _path: None, low_space_threshold=20)
    panel.show(_entries())

    # The 15 GiB row sorted by path is /home; it is below the 20 GiB threshold.
    tooltip = _by_class(panel.widget, "volna-device-row")[1].get_tooltip_markup()

    assert "Мало места: свободно 15,0 ГиБ из 100,0 ГиБ" in tooltip
    assert "Порог — не больше 20 ГиБ" in tooltip


def test_devices_panel_tells_assistive_technology_about_low_space(
    gtk_display, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gi.repository import Gtk

    recorded: list[tuple[list[object], list[str]]] = []
    original = Gtk.Button.update_property

    def update_property(
        button: object, properties: list[object], values: list[str]
    ) -> None:
        recorded.append((list(properties), list(values)))
        original(button, properties, values)

    monkeypatch.setattr(Gtk.Button, "update_property", update_property)

    panel = _panel(lambda _path: None, low_space_threshold=20)
    panel.show(_entries())

    descriptions = [
        values[1]
        for properties, values in recorded
        if Gtk.AccessibleProperty.DESCRIPTION in properties and len(values) > 1
    ]
    assert any(
        description.startswith("/home.") and "Мало места" in description
        for description in descriptions
    )


def test_devices_panel_scales_the_threshold_to_small_volumes(gtk_display) -> None:
    from volna.devices import DeviceEntry

    panel = _panel(lambda _path: None, low_space_threshold=10)
    panel.show(
        [
            DeviceEntry(Path("/tiny"), "tiny", 50.0, 5, 5, 10),
            DeviceEntry(Path("/big"), "big", 5.0, 5, 95, 100 * _GIB),
        ]
    )

    labels = _by_class(panel.widget, "volna-device-free-space")
    assert [label.has_css_class("is-low") for label in labels] == [True, False]


def test_devices_panel_empty_renders_no_rows(gtk_display) -> None:
    panel = _panel(lambda _path: None)
    panel.show([])

    assert _by_class(panel.widget, "volna-device-row") == []


def test_devices_panel_click_reports_the_row_path(gtk_display) -> None:
    calls: list[Path] = []
    panel = _panel(calls.append)
    panel.show(_entries())

    rows = _by_class(panel.widget, "volna-device-row")
    # the row for "/mnt/usb" is the third once sorted by path
    rows[2].emit("clicked")

    assert calls == [Path("/mnt/usb")]


def test_devices_panel_update_rebuilds_the_rows(gtk_display) -> None:
    from volna.devices import DeviceEntry

    panel = _panel(lambda _path: None)
    panel.show(_entries())
    panel.show([DeviceEntry(Path("/var"), "var", 5.0, 5, 95, 100)])

    labels = [
        label.get_text() for label in _by_class(panel.widget, "volna-device-name")
    ]
    assert labels == ["var"]


# -- panel: attached but unmounted volumes -----------------------------------


def _volumes() -> list:
    from volna.volumes import RemovableVolume

    return [
        RemovableVolume("u-1", "stick", "USB disk", "/dev/sdb1"),
        RemovableVolume("u-2", "backup", "Seagate", "/dev/sdc1"),
    ]


def test_devices_panel_renders_unmounted_volumes_after_mounted_rows(
    gtk_display,
) -> None:
    panel = _panel(lambda _path: None, lambda _id: None)
    panel.show(_entries(), _volumes())

    labels = [
        label.get_text() for label in _by_class(panel.widget, "volna-device-name")
    ]
    assert labels == ["/", "home", "usb", "stick", "backup"]


def test_an_unmounted_volume_has_no_usage_bar(gtk_display) -> None:
    panel = _panel(lambda _path: None, lambda _id: None)
    panel.show([], _volumes())

    volume_rows = [
        row
        for row in _by_class(panel.widget, "volna-device-row")
        if row.has_css_class("is-unmounted")
    ]
    assert len(volume_rows) == 2
    assert all(not _by_class(row, "volna-device-bar") for row in volume_rows)


def test_a_mounted_row_has_no_unmounted_mark(gtk_display) -> None:
    panel = _panel(lambda _path: None, lambda _id: None)
    panel.show(_entries(), _volumes())

    mounted = _by_class(panel.widget, "volna-device-row")[0]
    assert not mounted.has_css_class("is-unmounted")


def test_an_unmounted_volume_tooltip_names_the_drive_and_the_node(
    gtk_display,
) -> None:
    panel = _panel(lambda _path: None, lambda _id: None)
    panel.show([], _volumes())

    tooltip = _by_class(panel.widget, "volna-device-row")[0].get_tooltip_markup()
    assert "<b>stick</b>" in tooltip
    assert "Не смонтирован" in tooltip
    assert "Диск USB disk" in tooltip
    assert "Устройство /dev/sdb1" in tooltip


def test_clicking_an_unmounted_volume_asks_to_mount_it(gtk_display) -> None:
    mounted: list[Path] = []
    volumes: list[str] = []
    panel = _panel(mounted.append, volumes.append)
    panel.show(_entries(), _volumes())

    rows = _by_class(panel.widget, "volna-device-row")
    rows[3].emit("clicked")  # the first unmounted row

    assert volumes == ["u-1"]
    assert mounted == []
