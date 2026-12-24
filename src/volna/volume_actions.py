"""Volume operations: mount, unmount and eject as cancellable «Операции» rows.

One mount or unmount runs at a time. ``GVolume.mount`` is asynchronous, but a
slow udisks response used to look like a dead click: the operation row says
what the mount waits for and its ✕ cancels it through a ``Gio.Cancellable``.
An encrypted volume asks for its password in the operation's own dialog; the
``Gtk.MountOperation`` stays referenced here until its callback has run,
because a Python wrapper dropped while the dialog is open loses the callback.

Navigation stays in the window: which tab moves out of an unmounted directory
is window policy, so this module reports through :class:`VolumeHost` instead
of reaching into tabs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, Gtk  # noqa: E402

from .journal import Journal, Level  # noqa: E402
from .operations import Operation, OperationBook, OperationState  # noqa: E402
from .volumes import (  # noqa: E402
    MOUNT_CANCELLED,
    STOP_CANCELLED,
    UNMOUNT_CANCELLED,
    find_mounted_volume,
    find_volume,
    mount_volume,
    stop_drive,
    stoppable_drive_mounts,
    unmount_volume,
)


class VolumeHost(Protocol):
    """What volume operations need from the window that owns them."""

    @property
    def closing(self) -> bool:
        """True once the window has started to close; no UI updates then."""
        ...

    def note(self, text: str) -> None:
        """Show a short status-bar note."""
        ...

    def update_status(self) -> None:
        """Refresh the status bar after the operation's row changed."""
        ...

    def volumes_changed(self) -> None:
        """The mount table changed: rebuild the volume rows."""
        ...

    def navigate(self, path: Path) -> None:
        """Open the directory a volume was just mounted at."""
        ...

    def leave_unmounted(self, mount_path: Path | None) -> None:
        """Move the active tab out of a directory that was unmounted."""
        ...


class VolumeActions:
    """Mount, unmount and eject volumes, one operation at a time."""

    def __init__(
        self,
        host: VolumeHost,
        *,
        parent: Gtk.Widget,
        operations: OperationBook,
        journal: Journal,
    ) -> None:
        self._host = host
        self._parent = parent
        self._operations = operations
        self._journal = journal
        self._job: Operation | None = None
        self._cancellable: Gio.Cancellable | None = None
        self._operation: Gtk.MountOperation | None = None
        self._reply_status = ""
        self._unmount_path: Path | None = None
        self._stop_paths: tuple[Path, ...] = ()

    @property
    def job(self) -> Operation | None:
        """The running mount/unmount row, or ``None`` when idle."""
        return self._job

    @property
    def busy(self) -> bool:
        return self._job is not None

    def mount(self, volume_id: str) -> None:
        """Start mounting a volume as one row of «Операции».

        The click already chose the volume, so an encrypted one only asks for
        its password in the operation dialog.
        """
        if self._busy():
            return

        volume = find_volume(volume_id)
        if volume is None:
            self._host.note(_("The volume is no longer mounted"))
            return

        detail = " · ".join(part for part in (volume.drive, volume.device) if part)
        self._start(
            _("Connecting: %(label)s") % {"label": volume.label},
            detail,
            reply_status=_("Mounting…"),
        )
        mount_volume(
            volume_id,
            self._operation,
            self._on_mounted,
            cancellable=self._cancellable,
        )
        self._host.update_status()

    def unmount(self, path: Path) -> None:
        """Unmount the volume at ``path`` as a cancellable operation."""
        if self._busy():
            return

        volume = find_mounted_volume(path)
        if volume is None:
            self._host.note(_("The volume is already unmounted"))
            return

        detail = " · ".join(part for part in (volume.drive, volume.device) if part)
        self._unmount_path = volume.path
        self._start(
            _("Unmounting: %(label)s") % {"label": volume.label},
            detail,
            reply_status=_("Unmounting…"),
        )
        unmount_volume(
            volume.id,
            self._operation,
            self._on_unmounted,
            cancellable=self._cancellable,
        )
        self._host.update_status()

    def stop(self, path: Path) -> None:
        """Unmount every volume of the drive at ``path`` and cut its power.

        This is what a USB drive needs before the cable is pulled; ``stop``
        also fails on a busy drive, and there is no force.
        """
        if self._busy():
            return

        target = stoppable_drive_mounts(path)
        if target is None:
            self._host.note(_("The drive does not support safe removal"))
            return

        drive_name, mount_paths = target
        self._start(
            _("Removing: %(name)s") % {"name": drive_name or Path(path).name},
            _("All volumes of the drive"),
            reply_status=_("Removing…"),
        )
        self._stop_paths = mount_paths
        stop_drive(
            path,
            self._operation,
            self._on_drive_stopped,
            cancellable=self._cancellable,
        )
        self._host.update_status()

    def close(self) -> None:
        """Stop a mount that outlives the window and drop its UI objects.

        A mount left running behind a dead window is a child of nothing: the
        cancellable is the only way to stop the D-Bus call.
        """
        if self._cancellable is not None:
            self._cancellable.cancel()

        self._clear()

    def _busy(self) -> bool:
        if self._job is None:
            return False

        self._host.note(_("Wait for the volume operation to finish"))
        return True

    def _start(self, title: str, detail: str, *, reply_status: str) -> None:
        operation = self._operations.add(
            "drive",
            title,
            total=0,
            detail=detail,
            cancel=self._cancel,
        )
        self._operations.start(operation.id)
        self._operations.status(operation.id, _("Waiting for a response"))
        self._job = operation
        self._reply_status = reply_status
        self._stop_paths = ()
        self._cancellable = Gio.Cancellable()
        self._operation = Gtk.MountOperation(parent=self._parent)
        self._operation.connect("reply", self._on_reply)

    def _on_reply(
        self, _operation: Gtk.MountOperation, reply: Gio.MountOperationResult
    ) -> None:
        """The credential dialog was answered: the volume work itself starts."""
        if self._job is None or reply != Gio.MountOperationResult.HANDLED:
            return

        self._operations.status(self._job.id, self._reply_status)
        self._host.update_status()

    def _cancel(self) -> None:
        """Stop a mount or unmount that waits too long; the callback says so."""
        if self._job is None:
            return

        self._operations.status(self._job.id, _("Cancelling…"))
        if self._cancellable is not None:
            self._cancellable.cancel()
        self._host.update_status()

    def _on_mounted(self, path: Path | None, error: str) -> None:
        operation = self._take_job()
        if self._host.closing:
            return

        if operation is not None:
            self._finish_mount(operation, path, error)

        if error:
            self._host.note(error)
            if error != MOUNT_CANCELLED:
                self._journal.record(Level.ERROR, "devices", error)
            return

        if path is None or not path.is_dir():
            self._journal.record(
                Level.ERROR, "devices", _("The mounted volume is unavailable")
            )
            self._host.note(_("The mounted volume is unavailable"))
            return

        self._host.navigate(path)
        self._host.volumes_changed()

    def _on_drive_stopped(self, error: str) -> None:
        operation = self._job
        mount_paths = self._stop_paths
        self._clear()
        if self._host.closing:
            return

        if operation is not None:
            if error == STOP_CANCELLED:
                self._operations.finish(
                    operation.id, OperationState.CANCELLED, status=_("Cancelled")
                )
            elif error:
                self._operations.finish(
                    operation.id,
                    OperationState.FAILED,
                    status=_("Failed"),
                    detail=error,
                )
            else:
                self._operations.finish(
                    operation.id,
                    OperationState.DONE,
                    status=_("Removed"),
                    detail=", ".join(str(path) for path in mount_paths),
                )

        if error:
            self._host.note(error)
            if error != STOP_CANCELLED:
                self._journal.record(Level.ERROR, "devices", error)
            return

        for mount_path in mount_paths:
            self._host.leave_unmounted(mount_path)
        self._host.volumes_changed()
        self._host.update_status()

    def _on_unmounted(self, error: str) -> None:
        operation = self._job
        mount_path = self._unmount_path
        self._clear()
        if self._host.closing:
            return

        if operation is not None:
            self._finish_unmount(operation, mount_path, error)

        if error:
            self._host.note(error)
            if error != UNMOUNT_CANCELLED:
                self._journal.record(Level.ERROR, "devices", error)
            return

        self._host.leave_unmounted(mount_path)
        self._host.volumes_changed()
        self._host.update_status()

    def _finish_mount(
        self, operation: Operation, path: Path | None, error: str
    ) -> None:
        if error == MOUNT_CANCELLED:
            self._operations.finish(
                operation.id, OperationState.CANCELLED, status=_("Cancelled")
            )
        elif error:
            self._operations.finish(
                operation.id,
                OperationState.FAILED,
                status=_("Failed"),
                detail=error,
            )
        elif path is None or not path.is_dir():
            self._operations.finish(
                operation.id,
                OperationState.FAILED,
                status=_("Failed"),
                detail=_("The volume is mounted but has no local path"),
            )
        else:
            self._operations.finish(
                operation.id,
                OperationState.DONE,
                status=_("Connected"),
                detail=str(path),
            )

    def _finish_unmount(
        self, operation: Operation, mount_path: Path | None, error: str
    ) -> None:
        if error == UNMOUNT_CANCELLED:
            self._operations.finish(
                operation.id, OperationState.CANCELLED, status=_("Cancelled")
            )
        elif error:
            self._operations.finish(
                operation.id,
                OperationState.FAILED,
                status=_("Failed"),
                detail=error,
            )
        else:
            self._operations.finish(
                operation.id,
                OperationState.DONE,
                status=_("Unmounted"),
                detail=str(mount_path) if mount_path is not None else "",
            )

    def _take_job(self) -> Operation | None:
        operation = self._job
        self._clear()
        return operation

    def _clear(self) -> None:
        self._job = None
        self._cancellable = None
        self._operation = None
        self._unmount_path = None
        self._stop_paths = ()
