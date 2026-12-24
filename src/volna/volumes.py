"""Removable volumes without a mount point: discovery and mounting.

«Устройства» shows the mounted volumes (:mod:`volna.devices`) and, like
Dolphin, the removable volumes that are attached but not mounted yet
(design/decisions/panels/devices-unmounted.md). The source is
``Gio.VolumeMonitor``: udisks/GVfs creates a volume per filesystem even when
nothing is mounted, so a plugged stick is visible before the user mounts it.

Mounting is the privileged action of the panel. It goes through the same
GVfs/udisks path as the desktop; an encrypted volume asks for a password
through the ``Gtk.MountOperation`` the window passes in. The callback reports
the local root path, or a ready-to-show message. Cancelling the dialog is not
an error.

No Gtk import: Gio needs no display, so discovery is testable headless.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import gi

from .i18n import _

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

_LOG = logging.getLogger("volna.volumes")

#: What the user sees when the credential dialog was closed without mounting.
MOUNT_CANCELLED = _("Mounting cancelled")

#: What the user sees when an unmount was stopped before udisks finished.
UNMOUNT_CANCELLED = _("Unmounting cancelled")

#: What the user sees when a drive stop was cancelled before udisks finished.
STOP_CANCELLED = _("Removal cancelled")

#: The volume monitor signals that can add, remove or change a row. Mount
#: events are not here: the mount table has its own monitor (devices/watch.py).
VOLUME_SIGNALS = (
    "volume-added",
    "volume-removed",
    "volume-changed",
    "drive-connected",
    "drive-disconnected",
)


@dataclass(frozen=True, slots=True)
class MountedVolume:
    """A mounted volume the user may unmount.

    ``path`` is the mount point (what the «Устройства» row navigates to) and
    ``id`` matches :class:`RemovableVolume`: UUID, else the device node, else
    the name. System mounts (the root and the filesystem holding the home
    directory) are not rows here.
    """

    path: Path
    id: str
    label: str
    drive: str = ""
    device: str = ""
    can_stop: bool = False


@dataclass(frozen=True, slots=True)
class RemovableVolume:
    """An attached removable volume that has no mount point.

    ``id`` is what the mount callback names: the filesystem UUID when the
    volume has one, else the device node, else the label. ``drive`` is the
    drive's name and ``device`` the node (``/dev/sdb1``); both are empty when
    the monitor does not report them.
    """

    id: str
    label: str
    drive: str
    device: str = ""


def read_volumes(monitor: Gio.VolumeMonitor | None = None) -> list[RemovableVolume]:
    """Removable volumes with no mount point, sorted by label.

    ``monitor`` is injectable for tests; the production call reads the
    main-context singleton and must run on the UI thread. A failing monitor
    degrades to an empty list: the mounted volumes keep working (R-DEGRADE).
    """
    volumes = _volumes(monitor)
    if volumes is None:
        return []

    found: list[RemovableVolume] = []
    for volume in volumes:
        entry = _volume_entry(volume)
        if entry is not None:
            found.append(entry)

    found.sort(key=lambda entry: (entry.label.casefold(), entry.device))
    return found


def read_mounted_volumes(
    monitor: Gio.VolumeMonitor | None = None,
) -> list[MountedVolume]:
    """Mounted volumes that may be unmounted, sorted by mount point.

    Everything the volume monitor has a mount for is eligible except the
    system mounts: the root and any mount that holds the home directory are
    not offered, or the session would lose its own storage. A failing monitor
    degrades to an empty list (R-DEGRADE).
    """
    volumes = _volumes(monitor)
    if volumes is None:
        return []

    home = Path.home()
    found: list[MountedVolume] = []
    for volume in volumes:
        mount = volume.get_mount()
        root = mount.get_root() if mount is not None else None
        path_text = root.get_path() if root is not None else None
        if not path_text:
            continue

        path = Path(path_text)
        if path == Path("/") or path == home or path in home.parents:
            continue

        entry = _mounted_entry(volume, path)
        if entry is not None:
            found.append(entry)

    found.sort(key=lambda entry: (entry.path, entry.label.casefold()))
    return found


def find_mounted_volume(
    path: Path, monitor: Gio.VolumeMonitor | None = None
) -> MountedVolume | None:
    """The unmountable volume mounted at ``path``, if it is still mounted."""
    for volume in read_mounted_volumes(monitor):
        if volume.path == path:
            return volume

    return None


def unmount_volume(
    volume_id: str,
    operation: Gio.MountOperation,
    on_done: Callable[[str], None],
    *,
    cancellable: Gio.Cancellable | None = None,
    monitor: Gio.VolumeMonitor | None = None,
) -> None:
    """Unmount ``volume_id`` and report ``""`` or a ready-to-show reason.

    The mount, not the volume, is unmounted: an eject would also cut power to
    a removable drive. A busy mount may show the operation's dialog and then
    fail with its reason; cancellation reports :data:`UNMOUNT_CANCELLED`.
    """
    volume = _find_mounted(volume_id, monitor)
    if volume is None:
        on_done(_("The volume is already unmounted"))
        return

    mount = volume.get_mount()
    if mount is None:
        on_done(_("The volume is already unmounted"))
        return

    mount.unmount_with_operation(
        Gio.MountUnmountFlags.NONE,
        operation,
        cancellable,
        _unmounted,
        volume,
        on_done,
    )


def _unmounted(
    mount: Gio.Mount,
    result: Gio.AsyncResult,
    volume: Gio.Volume,
    on_done: Callable[[str], None],
) -> None:
    try:
        mount.unmount_with_operation_finish(result)
    except GLib.Error as exc:
        if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
            on_done(UNMOUNT_CANCELLED)
        else:
            on_done(
                _("Failed to unmount “%(name)s”: %(reason)s")
                % {"name": volume.get_name(), "reason": _message(exc)}
            )
        return

    on_done("")


def stoppable_drive_mounts(
    path: Path, monitor: Gio.VolumeMonitor | None = None
) -> tuple[str, tuple[Path, ...]] | None:
    """The drive name and every mount point of the drive holding ``path``.

    ``None`` means the volume is not mounted, has no drive, or the drive does
    not support ``GDrive.stop`` (an internal disk cannot be powered off this
    way). The mount points are what a tab may have to leave after the stop.
    """
    volume = _find_mounted_by_path(path, monitor)
    if volume is None:
        return None

    drive = volume.get_drive()
    if drive is None or not drive.can_stop():
        return None

    paths: list[Path] = []
    for candidate in drive.get_volumes():
        mount_path = _mount_path(candidate)
        if mount_path is not None:
            paths.append(mount_path)

    return (drive.get_name() or "", tuple(paths) if paths else (path,))


def stop_drive(
    path: Path,
    operation: Gio.MountOperation,
    on_done: Callable[[str], None],
    *,
    cancellable: Gio.Cancellable | None = None,
    monitor: Gio.VolumeMonitor | None = None,
) -> None:
    """Unmount every volume of the drive at ``path`` and power it off.

    This is the safe-removal action for a USB drive: ``GDrive.stop`` flushes
    and unmounts all its filesystems and then cuts the drive's power, so the
    cable can be pulled. A busy drive refuses; there is no ``FORCE``.
    """
    volume = _find_mounted_by_path(path, monitor)
    if volume is None:
        on_done(_("The volume is already unmounted"))
        return

    drive = volume.get_drive()
    if drive is None or not drive.can_stop():
        on_done(_("The drive does not support safe removal"))
        return

    drive.stop(
        Gio.MountUnmountFlags.NONE, operation, cancellable, _stopped, drive, on_done
    )


def _stopped(
    drive: Gio.Drive,
    result: Gio.AsyncResult,
    target: Gio.Drive,
    on_done: Callable[[str], None],
) -> None:
    try:
        drive.stop_finish(result)
    except GLib.Error as exc:
        if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
            on_done(STOP_CANCELLED)
        else:
            on_done(
                _("Failed to remove “%(name)s”: %(reason)s")
                % {"name": target.get_name(), "reason": _message(exc)}
            )
        return

    on_done("")


def find_volume(
    volume_id: str, monitor: Gio.VolumeMonitor | None = None
) -> RemovableVolume | None:
    """The unmounted removable volume named ``volume_id``, if it is still attached."""
    for volume in read_volumes(monitor):
        if volume.id == volume_id:
            return volume

    return None


def mount_volume(
    volume_id: str,
    operation: Gio.MountOperation,
    on_done: Callable[[Path | None, str], None],
    *,
    cancellable: Gio.Cancellable | None = None,
    monitor: Gio.VolumeMonitor | None = None,
) -> None:
    """Mount ``volume_id`` and report the local root path, or why there is none.

    ``on_done`` runs on the main context of ``operation``: ``(path, "")`` on
    success, ``(None, message)`` otherwise. :data:`MOUNT_CANCELLED` marks a
    cancelled mount — a closed credential dialog or :meth:`close` of the
    window — which is not an error to journal. ``cancellable`` lets the
    «Операции» row stop a mount that takes too long.
    """
    volume = _find(volume_id, monitor)
    if volume is None:
        on_done(None, _("The volume is no longer mounted"))
        return

    volume.mount(
        Gio.MountMountFlags.NONE, operation, cancellable, _mounted, volume, on_done
    )


def _mounted(
    volume: Gio.Volume,
    result: Gio.AsyncResult,
    target: Gio.Volume,
    on_done: Callable[[Path | None, str], None],
) -> None:
    try:
        volume.mount_finish(result)
    except GLib.Error as exc:
        # ``matches`` wants the error domain as a GQuark, not the enum type:
        # the type never equals the quark, so the cancellation would read as a
        # failure and get journaled.
        if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
            on_done(None, MOUNT_CANCELLED)
        else:
            on_done(
                None,
                _("Failed to mount “%(name)s”: %(reason)s")
                % {"name": target.get_name(), "reason": _message(exc)},
            )
        return

    mount = target.get_mount()
    root = mount.get_root() if mount is not None else None
    path = root.get_path() if root is not None else None
    if path is None:
        on_done(None, _("The volume is mounted but has no local path"))
        return

    on_done(Path(path), "")


def _volumes(monitor: Gio.VolumeMonitor | None) -> list[Gio.Volume] | None:
    try:
        source = monitor if monitor is not None else Gio.VolumeMonitor.get()
        return list(source.get_volumes())
    except (AttributeError, GLib.Error) as exc:
        _LOG.warning("cannot list removable volumes: %s", exc)
        return None


def _find(volume_id: str, monitor: Gio.VolumeMonitor | None) -> Gio.Volume | None:
    for volume in _volumes(monitor) or ():
        entry = _volume_entry(volume)
        if entry is not None and entry.id == volume_id:
            return volume

    return None


def _find_mounted(
    volume_id: str, monitor: Gio.VolumeMonitor | None
) -> Gio.Volume | None:
    for volume in _volumes(monitor) or ():
        path = _mount_path(volume)
        if path is None:
            continue
        entry = _mounted_entry(volume, path)
        if entry is not None and entry.id == volume_id:
            return volume

    return None


def _find_mounted_by_path(
    path: Path, monitor: Gio.VolumeMonitor | None
) -> Gio.Volume | None:
    for volume in _volumes(monitor) or ():
        if _mount_path(volume) == path:
            return volume

    return None


def _mounted_entry(volume: Gio.Volume, path: Path) -> MountedVolume | None:
    device = volume.get_identifier(Gio.VOLUME_IDENTIFIER_KIND_UNIX_DEVICE) or ""
    label = volume.get_name() or (Path(device).name if device else "")
    volume_id = _volume_id(volume, device)
    if not volume_id or not label:
        return None

    drive = volume.get_drive()
    return MountedVolume(
        path=path,
        id=volume_id,
        label=label,
        drive=drive.get_name() if drive is not None else "",
        device=device,
        can_stop=drive.can_stop() if drive is not None else False,
    )


def _mount_path(volume: Gio.Volume) -> Path | None:
    mount = volume.get_mount()
    root = mount.get_root() if mount is not None else None
    path = root.get_path() if root is not None else None
    return Path(path) if path else None


def _volume_entry(volume: Gio.Volume) -> RemovableVolume | None:
    """The row for ``volume``, or ``None`` when it is not a removable orphan."""
    if volume.get_mount() is not None:
        return None

    drive = volume.get_drive()
    if drive is None or not drive.is_removable() or not volume.can_mount():
        return None

    device = volume.get_identifier(Gio.VOLUME_IDENTIFIER_KIND_UNIX_DEVICE) or ""
    label = volume.get_name() or (Path(device).name if device else "")
    volume_id = _volume_id(volume, device)
    if not volume_id or not label:
        return None

    return RemovableVolume(
        id=volume_id,
        label=label,
        drive=drive.get_name() or "",
        device=device,
    )


def _volume_id(volume: Gio.Volume, device: str) -> str:
    """The stable name of the volume across monitor refreshes."""
    return (volume.get_uuid() or device or volume.get_name() or "").strip()


def _message(exc: BaseException) -> str:
    """A human-readable reason; GError's own message is localized by udisks."""
    text: object = getattr(exc, "message", "") or str(exc)
    return str(text)
