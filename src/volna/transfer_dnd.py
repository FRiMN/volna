"""Drag and drop of listing entries inside the application.

One internal content type, ``application/x-volna-transfer``, carries the drag
from the listing to a drop zone. The payload itself never leaves the window:
the content only holds the drag's id, and the paths wait in a
:class:`DragSession`. A drop zone accepts a drop only when it offers that type
*and* the session holds a drag, so ``text/uri-list`` from a file manager is not
accepted, and a drag from this window offers no path to another program
(design/decisions/files/copy-move.md).

Zones do not move anything: they resolve the pointer to a directory and report
the drop to the session, which queues the transfer.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .files.transfer import TransferTarget  # noqa: E402
from .trash import is_trash_location  # noqa: E402

_LOG = logging.getLogger("volna.transfer_dnd")

TRANSFER_MIME = "application/x-volna-transfer"
HOT_CLASS = "is-drop-target"

# What a drop reports: the directory, and whether the user asked for a copy.
DropHandler = Callable[[Path, bool], None]


@dataclass(frozen=True, slots=True)
class DragPayload:
    """The paths of one running drag and where the listing showed them."""

    id: int
    source: Path
    targets: tuple[TransferTarget, ...]


class DragSession:
    """The drag that is running in this window, if any.

    The content provider carries only the drag's id; the paths stay here, so a
    foreign program that reads the content learns nothing it can use.
    """

    def __init__(self, on_drop: DropHandler) -> None:
        self._ids = itertools.count(1)
        self._payload: DragPayload | None = None
        self._on_drop = on_drop

    @property
    def payload(self) -> DragPayload | None:
        return self._payload

    def begin(
        self, source: Path, targets: Sequence[TransferTarget]
    ) -> Gdk.ContentProvider | None:
        """Start a drag of ``targets`` shown in ``source``; ``None`` refuses."""
        if not targets or is_trash_location(source) or not source.is_absolute():
            return None
        if any(target.path.parent != source for target in targets):
            # A stale row must not put a path outside the listing into a drag.
            return None

        payload = DragPayload(next(self._ids), source, tuple(targets))
        self._payload = payload
        return Gdk.ContentProvider.new_for_bytes(
            TRANSFER_MIME, GLib.Bytes.new(str(payload.id).encode())
        )

    def end(self) -> None:
        """The drag is over, dropped or not: forget its paths."""
        self._payload = None

    def accepts(self, destination: Path) -> bool:
        """Whether the running drag may be dropped into ``destination``."""
        payload = self._payload
        if payload is None:
            return False
        if is_trash_location(destination) or not destination.is_absolute():
            return False

        for target in payload.targets:
            # Into itself or into its own subtree: refused before the drop,
            # so the pointer shows it; the engine checks again on real paths.
            if target.is_dir and (
                destination == target.path or target.path in destination.parents
            ):
                return False

        return True

    def drop(self, destination: Path, copy: bool) -> bool:
        if not self.accepts(destination):
            return False

        self._on_drop(destination, copy)
        return True


Resolver = Callable[[float, float], "tuple[Path, Gtk.Widget] | None"]


class DropZone:
    """A drop target on ``widget`` that resolves the pointer to a directory.

    ``resolve`` maps a point to the directory under it and the widget to
    highlight, or ``None`` when the point is not a target. A listing resolves
    to the folder row under the pointer; a tab header or a bookmark row
    resolves to its own path at every point. The zone is installed once per
    widget and reads the session at event time (R-REBIND).
    """

    def __init__(
        self,
        widget: Gtk.Widget,
        session: DragSession,
        resolve: Resolver,
        *,
        on_motion: Callable[[float, float], None] | None = None,
        on_leave: Callable[[], None] | None = None,
    ) -> None:
        self._session = session
        self._resolve = resolve
        self._on_motion = on_motion
        self._on_leave = on_leave
        self._hot: Gtk.Widget | None = None

        target = Gtk.DropTargetAsync.new(
            Gdk.ContentFormats.new([TRANSFER_MIME]),
            Gdk.DragAction.COPY | Gdk.DragAction.MOVE,
        )
        target.connect("accept", self._on_accept)
        target.connect("drag-enter", self._on_over)
        target.connect("drag-motion", self._on_over)
        target.connect("drag-leave", self._on_exit)
        target.connect("drop", self._on_drop)
        widget.add_controller(target)

    def _on_accept(self, _target: Gtk.DropTargetAsync, drop: Gdk.Drop) -> bool:
        # Only this window's own type, and only while a drag of ours runs.
        return (
            self._session.payload is not None
            and drop.get_formats().contain_mime_type(TRANSFER_MIME)
        )

    def _on_over(
        self, _target: Gtk.DropTargetAsync, drop: Gdk.Drop, x: float, y: float
    ) -> Gdk.DragAction:
        if self._on_motion is not None:
            self._on_motion(x, y)

        spot = self._resolve(x, y)
        if spot is None or not self._session.accepts(spot[0]):
            self._heat(None)
            return Gdk.DragAction(0)

        self._heat(spot[1])
        return Gdk.DragAction.COPY if _wants_copy(drop) else Gdk.DragAction.MOVE

    def _on_exit(self, _target: Gtk.DropTargetAsync, _drop: Gdk.Drop) -> None:
        self._heat(None)
        if self._on_leave is not None:
            self._on_leave()

    def _on_drop(
        self, _target: Gtk.DropTargetAsync, drop: Gdk.Drop, x: float, y: float
    ) -> bool:
        spot = self._resolve(x, y)
        self._heat(None)
        if self._on_leave is not None:
            self._on_leave()
        if spot is None:
            drop.finish(Gdk.DragAction(0))
            return False

        copy = _wants_copy(drop)
        accepted = self._session.drop(spot[0], copy)
        drop.finish(
            (Gdk.DragAction.COPY if copy else Gdk.DragAction.MOVE)
            if accepted
            else Gdk.DragAction(0)
        )
        return accepted

    def _heat(self, widget: Gtk.Widget | None) -> None:
        if widget is self._hot:
            return

        if self._hot is not None:
            self._hot.remove_css_class(HOT_CLASS)
        self._hot = widget
        if widget is not None:
            widget.add_css_class(HOT_CLASS)


def _wants_copy(drop: Gdk.Drop) -> bool:
    """Whether Ctrl is held: the toolkit's own pick would only echo our answer.

    ``Gdk.Drop`` lists every offered action whatever the modifiers are, and the
    selected action is the one the target returned last, so neither tells the
    target what the user asked. The seat's keyboard carries the modifier state
    during a drag (checked on X11, 2026-12-15); the pointer device does not.
    """
    drag = drop.get_drag()
    device = drag.get_device() if drag is not None else None
    if device is None:
        return False

    keyboard = device.get_seat().get_keyboard()
    state = device.get_modifier_state()
    if keyboard is not None:
        state |= keyboard.get_modifier_state()

    return bool(state & Gdk.ModifierType.CONTROL_MASK)


def install_fixed_zone(
    widget: Gtk.Widget,
    session: DragSession,
    path: Path | Callable[[], Path | None],
) -> DropZone:
    """A zone whose every point is one directory: fixed, or read at event time."""

    def resolve(_x: float, _y: float) -> tuple[Path, Gtk.Widget] | None:
        current = path if isinstance(path, Path) else path()
        return None if current is None else (current, widget)

    return DropZone(widget, session, resolve)
