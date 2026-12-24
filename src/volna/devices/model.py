"""Mounted volumes: discovery for the left panel sections «Устройства»/«Сеть».

Pure data, no Gtk: the window renders the entries (``devices/panel.py``) and turns
a row click into a navigation of the active tab. Volume discovery stays here so
it can be tested without a display.

Network filesystems are not local storage: they belong to «Сеть»
(design/decisions/panels/network.md), so :func:`read_devices` skips them and
:func:`network_mounts` returns them for the network section.
"""

from __future__ import annotations

import logging
import os
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ..i18n import _

_LOG = logging.getLogger("volna.devices")

# Mount points a user navigates to: the root and user storage roots. Everything
# else (block devices, /dev, /proc, /sys, /run, /tmp) is a pseudo mount, not a
# device to browse.
_STORAGE_ROOTS = ("/", "/home", "/mnt", "/run/media", "/media")
# Filesystem types backed by a remote server: they are shown in «Сеть», not
# «Устройства». ``sshfs`` appears as ``fuse.sshfs`` in /proc/mounts; the other
# fuse entries (portal, gvfsd-fuse) are not network shares.
NETWORK_FSTYPES = frozenset(
    {
        "9p",
        "afs",
        "ceph",
        "cifs",
        "davfs",
        "davfs2",
        "fuse.curlftpfs",
        "fuse.davfs2",
        "fuse.rclone",
        "fuse.smbnetfs",
        "fuse.sshfs",
        "glusterfs",
        "nfs",
        "nfs4",
        "smb3",
        "smbfs",
        "sshfs",
    }
)
# Pseudo filesystems: never shown as a device.
_PSEUDO_PREFIXES = (
    "/dev",
    "/proc",
    "/sys",
    "/run",
    "/boot",
    "/etc",
    "/var",
    "/usr",
    "/lib",
    "/snap",
    "/initrd",
    "/root",
    "/tmp",
)


@dataclass(frozen=True)
class DeviceEntry:
    """A mounted volume and how full it is.

    ``usage`` is the used share as a percent (0..100) for the tooltip;
    ``used``/``free``/``total`` are bytes for the tooltip. ``device`` is the
    backing node (``/dev/nvme0n1p5``) and ``fstype`` its filesystem type; both
    are empty when ``/proc/mounts`` had nothing usable. ``readonly`` is the
    mount's ``ro`` option.
    """

    path: Path
    label: str
    usage: float
    used: int
    free: int
    total: int
    device: str = ""
    fstype: str = ""
    readonly: bool = False


@dataclass(frozen=True, slots=True)
class DeviceList:
    """The mounted volumes, or why the mount table could not be read.

    ``error`` is a ready-to-show line for the journal; an empty ``entries``
    with an empty ``error`` is a real «no volumes» state, not a failure.
    """

    entries: tuple[DeviceEntry, ...] = ()
    error: str = ""


class Mount(NamedTuple):
    """One ``/proc/mounts`` line: device node, mount point, fs type, read-only."""

    device: str
    point: str
    fstype: str
    readonly: bool

    @property
    def short_name(self) -> str:
        """Status-bar label: the block device, else the fs type for virtual ones.

        A real disk's node (``/dev/nvme0n1p5``) is a stable, short identifier;
        ecryptfs/tmpfs/fuse report a path or a pseudo-device there, which is
        either confusing (``.Private``) or not a device at all, so they name
        their filesystem instead.
        """
        if self.device.startswith("/dev/"):
            return Path(self.device).name
        return self.fstype or Path(self.point).name


def is_network_fs(fstype: str) -> bool:
    """Whether ``fstype`` is a remote filesystem, i.e. belongs to «Сеть»."""
    return fstype in NETWORK_FSTYPES


def network_mounts() -> list[Mount]:
    """Mounted network filesystems, sorted by mount point."""
    return [mount for mount in _mounts() or () if is_network_fs(mount.fstype)]


def read_devices() -> DeviceList:
    """Mounted volumes on this machine: one entry per device number.

    Reads ``/proc/mounts`` and keeps the mounts a user navigates to (the root
    and the user storage roots). Nested bind mounts and pseudo filesystems are
    dropped, and a device that appears under several mount points is reported
    once, under its shortest path. An unreadable mount table is reported as
    ``error``, not raised: the section stays empty and says why (R-DEGRADE).
    """
    mounts = _mounts()
    if mounts is None:
        return DeviceList(error=_("Не удалось прочитать список томов"))

    points = [mount.point for mount in mounts]
    entries: list[DeviceEntry] = []
    seen_devices: set[int] = set()

    for mount in mounts:
        point = mount.point
        if is_network_fs(mount.fstype):
            # Remote shares are the network section's rows
            # (design/decisions/panels/network.md): a CIFS/NFS mount under
            # /mnt is not local storage.
            continue
        if not point.startswith(_STORAGE_ROOTS) and point != "/":
            continue
        if any(point.startswith(prefix) for prefix in _PSEUDO_PREFIXES):
            continue
        if _nested(point, points):
            continue

        try:
            usage = shutil.disk_usage(point)
            device = os.stat(point).st_dev
        except (OSError, PermissionError):
            continue

        if usage.total <= 0 or device in seen_devices:
            continue
        seen_devices.add(device)

        entries.append(
            DeviceEntry(
                path=Path(point),
                label=_device_label(point),
                usage=usage.used / usage.total * 100,
                used=usage.used,
                free=usage.free,
                total=usage.total,
                device=mount.device,
                fstype=mount.fstype,
                readonly=mount.readonly,
            )
        )

    return DeviceList(entries=tuple(entries))


def mount_for(path: Path) -> Mount | None:
    """The mount point whose tree holds ``path``; the longest prefix wins.

    Unlike :func:`read_devices` this does not filter pseudo or bind mounts: the
    status bar asks about whatever filesystem the active directory lives on.
    """
    best: Mount | None = None
    for mount in _mounts() or ():
        point = Path(mount.point)
        if path != point and point not in path.parents:
            continue
        if best is None or len(point.parts) > len(Path(best.point).parts):
            best = mount
    return best


def free_space(path: Path) -> int | None:
    """Free bytes on the filesystem holding ``path``, or ``None`` if unreadable."""
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def _mounts() -> list[Mount] | None:
    """The mount table, or ``None`` when ``/proc/mounts`` cannot be read."""
    try:
        text = Path("/proc/mounts").read_text()
    except OSError as exc:
        _LOG.warning("cannot read /proc/mounts: %s", exc)
        return None

    table: dict[str, Mount] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        device, point, fstype, options = parts[0], parts[1], parts[2], parts[3]
        table[point] = Mount(device, point, fstype, "ro" in options.split(","))

    return sorted(table.values(), key=lambda mount: mount.point)


def _nested(point: str, mounts: Sequence[str]) -> bool:
    """``point`` sits strictly inside another mount point, so it is a bind mount."""
    return any(other != point and point.startswith(other + "/") for other in mounts)


def _device_label(point: str) -> str:
    """The mount point's last component; the root shows as ``/``."""
    name = Path(point).name
    return name if name else point
