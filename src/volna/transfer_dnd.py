"""Drag and drop of listing entries inside and outside the application.

One internal content type, ``application/x-volna-transfer``, carries a drag
inside this window; the payload holds the drag's id and the paths wait in a
:class:`DragSession`. The same provider also offers ``text/uri-list`` and
``text/plain``, so other programs and other Волна windows can accept the same
drag. A foreign drop is read asynchronously from ``text/uri-list``, validated
on the trust boundary, and queued like a paste.

Zones do not move anything: they resolve the pointer to a directory and report
the drop to the session, which queues the transfer.
"""

from __future__ import annotations

import itertools
import logging
import os
import stat
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from .files.transfer import TransferKind, TransferTarget  # noqa: E402
from .files.uri_list import URI_LIST_MIME, parse_uri_list  # noqa: E402
from .transfer_clipboard import (  # noqa: E402
    file_content_provider,
    read_stream_bounded,
)
from .trash import is_trash_location  # noqa: E402

_LOG = logging.getLogger("volna.transfer_dnd")

TRANSFER_MIME = "application/x-volna-transfer"
HOT_CLASS = "is-drop-target"


@dataclass(frozen=True, slots=True)
class DropRequest:
    """One accepted drop: destination, operation and the objects' provenance."""

    destination: Path
    kind: TransferKind
    paths: tuple[Path, ...]
    source: Path | None = None
    targets: tuple[TransferTarget, ...] = ()
    ignored: int = 0


# What a drop reports: the directory, the operation and the paths.
DropHandler = Callable[[DropRequest], None]


@dataclass(frozen=True, slots=True)
class DragPayload:
    """The paths of one running drag and where the listing showed them."""

    id: int
    source: Path
    targets: tuple[TransferTarget, ...]


class DragSession:
    """The drag that is running in this window, if any.

    The internal content carries only the drag's id; the paths stay in the
    session, so a drop inside the same window can validate them against the
    listing. External drops are validated from their ``text/uri-list``.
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
        internal = Gdk.ContentProvider.new_for_bytes(
            TRANSFER_MIME, GLib.Bytes.new(str(payload.id).encode())
        )
        external = file_content_provider([target.path for target in targets], cut=None)
        return Gdk.ContentProvider.new_union([internal, external])

    def end(self) -> None:
        """The drag is over, dropped or not: forget its paths."""
        self._payload = None

    def accepts(self, destination: Path) -> bool:
        """Whether the running internal drag may be dropped into ``destination``."""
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

    def accepts_external(self, destination: Path, paths: Sequence[Path]) -> bool:
        """Whether foreign paths may be dropped into ``destination``."""
        if is_trash_location(destination) or not destination.is_absolute():
            return False
        for path in paths:
            if not path.is_absolute() or is_trash_location(path):
                return False
            if destination == path or path in destination.parents:
                return False
        return True

    def drop(self, destination: Path, copy: bool) -> bool:
        """Finish an internal drag: queue it through the owning window."""
        payload = self._payload
        if payload is None or not self.accepts(destination):
            return False

        kind = TransferKind.COPY if copy else TransferKind.MOVE
        self._on_drop(
            DropRequest(
                destination,
                kind,
                tuple(target.path for target in payload.targets),
                payload.source,
                payload.targets,
            )
        )
        return True

    def drop_external(
        self,
        destination: Path,
        kind: TransferKind,
        paths: Sequence[Path],
        *,
        ignored: int = 0,
    ) -> bool:
        """Finish a foreign drop; its paths were validated from uri-list."""
        if kind not in (TransferKind.COPY, TransferKind.MOVE) or not paths:
            return False
        if not self.accepts_external(destination, paths):
            return False

        self._on_drop(
            DropRequest(
                destination,
                kind,
                tuple(paths),
                ignored=ignored,
            )
        )
        return True


Resolver = Callable[[float, float], "tuple[Path, Gtk.Widget] | None"]


class _ForeignDrag:
    """State of one foreign drag over this zone."""

    def __init__(self, drop: Gdk.Drop) -> None:
        self.drop = drop
        self.cancellable = Gio.Cancellable()
        self.paths: tuple[Path, ...] = ()
        self.ignored = 0
        self.error: str | None = None
        self.ready = False
        self.default_move: dict[Path, bool] = {}
        self.checking: set[Path] = set()
        self.pending: tuple[Path, bool, bool, Gdk.DragAction] | None = None


class DropZone:
    """A drop target on ``widget`` that resolves the pointer to a directory.

    ``resolve`` maps a point to the directory under it and the widget to
    highlight, or ``None`` when the point is not a target. A listing resolves
    to the folder row under the pointer, or to the current directory on empty
    space; a tab header or a bookmark row resolves to its own path at every
    point. The zone is installed once per widget and reads the session at
    event time (R-REBIND).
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
        self._foreign: _ForeignDrag | None = None

        target = Gtk.DropTargetAsync.new(
            Gdk.ContentFormats.new([TRANSFER_MIME, URI_LIST_MIME]),
            Gdk.DragAction.COPY | Gdk.DragAction.MOVE,
        )
        target.connect("accept", self._on_accept)
        target.connect("drag-enter", self._on_over)
        target.connect("drag-motion", self._on_over)
        target.connect("drag-leave", self._on_exit)
        target.connect("drop", self._on_drop)
        widget.add_controller(target)

    def _on_accept(self, _target: Gtk.DropTargetAsync, drop: Gdk.Drop) -> bool:
        formats = drop.get_formats()
        if self._session.payload is not None and formats.contain_mime_type(
            TRANSFER_MIME
        ):
            return True
        return bool(formats.contain_mime_type(URI_LIST_MIME))

    def _on_over(
        self, _target: Gtk.DropTargetAsync, drop: Gdk.Drop, x: float, y: float
    ) -> Gdk.DragAction:
        if self._on_motion is not None:
            self._on_motion(x, y)

        spot = self._resolve(x, y)
        if spot is None:
            self._heat(None)
            return Gdk.DragAction(0)

        destination = spot[0]
        formats = drop.get_formats()
        offered = drop.get_actions()
        ctrl, shift = _modifiers(drop)

        if self._session.payload is not None and formats.contain_mime_type(
            TRANSFER_MIME
        ):
            if not self._session.accepts(destination):
                self._heat(None)
                return Gdk.DragAction(0)
            action = _choose_action(offered, ctrl, shift, default_move=True)
            if action == Gdk.DragAction(0):
                self._heat(None)
                return action
            self._heat(spot[1])
            return action

        if not formats.contain_mime_type(URI_LIST_MIME):
            self._heat(None)
            return Gdk.DragAction(0)

        foreign = self._ensure_foreign(drop)
        if foreign.ready and (
            foreign.error is not None
            or not foreign.paths
            or not self._session.accepts_external(destination, foreign.paths)
        ):
            self._heat(None)
            return Gdk.DragAction(0)

        if foreign.ready and foreign.paths and not ctrl and not shift:
            self._request_default_action(foreign, destination)
        action = _choose_action(
            offered,
            ctrl,
            shift,
            foreign.default_move.get(destination, False),
        )
        if action == Gdk.DragAction(0):
            self._heat(None)
            return action
        self._heat(spot[1])
        return action

    def _on_exit(self, _target: Gtk.DropTargetAsync, _drop: Gdk.Drop) -> None:
        self._heat(None)
        if self._on_leave is not None:
            self._on_leave()
        if self._foreign is not None and self._foreign.pending is None:
            self._cancel_foreign(self._foreign)
            self._foreign = None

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

        destination = spot[0]
        formats = drop.get_formats()
        if self._session.payload is not None and formats.contain_mime_type(
            TRANSFER_MIME
        ):
            copy = _wants_copy(drop)
            action = Gdk.DragAction.COPY if copy else Gdk.DragAction.MOVE
            accepted = self._session.drop(destination, copy)
            drop.finish(action if accepted else Gdk.DragAction(0))
            return accepted

        if not formats.contain_mime_type(URI_LIST_MIME):
            drop.finish(Gdk.DragAction(0))
            return False

        foreign = self._ensure_foreign(drop)
        ctrl, shift = _modifiers(drop)
        offered = drop.get_actions()
        if not self._foreign_ready(foreign, destination, ctrl, shift):
            foreign.pending = (destination, ctrl, shift, offered)
            if foreign.ready and foreign.paths and not ctrl and not shift:
                self._request_default_action(foreign, destination)
            self._resolve_foreign(foreign)
            return True

        action = self._foreign_action(foreign, destination, ctrl, shift, offered)
        return self._finish_foreign(foreign, destination, action)

    def _ensure_foreign(self, drop: Gdk.Drop) -> _ForeignDrag:
        current = self._foreign
        if current is not None and current.drop == drop:
            return current
        if current is not None:
            self._cancel_foreign(current)

        foreign = _ForeignDrag(drop)
        self._foreign = foreign
        self._read_foreign(foreign)
        return foreign

    def _read_foreign(self, foreign: _ForeignDrag) -> None:
        def on_stream(_source: Gdk.Drop, result: Gio.AsyncResult) -> None:
            try:
                stream, _mime = foreign.drop.read_finish(result)
            except Exception as exc:  # noqa: BLE001 — the source may have gone
                self._foreign_data(foreign, None, _error_message(exc))
                return
            if stream is None:
                self._foreign_data(foreign, None, "the drop is empty")
                return
            read_stream_bounded(
                stream,
                lambda data, error: self._foreign_data(foreign, data, error),
                cancellable=foreign.cancellable,
            )

        try:
            foreign.drop.read_async(
                [URI_LIST_MIME],
                GLib.PRIORITY_DEFAULT,
                foreign.cancellable,
                on_stream,
            )
        except Exception as exc:  # noqa: BLE001 — a gone source is not a crash
            self._foreign_data(foreign, None, _error_message(exc))

    def _foreign_data(
        self, foreign: _ForeignDrag, data: bytes | None, error: str | None
    ) -> None:
        if self._foreign is not foreign:
            return
        if error is not None or data is None:
            foreign.error = error or "cannot read the drop"
            _LOG.warning("cannot read a foreign drop: %s", foreign.error)
            foreign.ready = True
            self._resolve_foreign(foreign)
            return

        parsed = parse_uri_list(data)
        if parsed.error is not None:
            _LOG.warning("invalid foreign drop: %s", parsed.error)
        elif parsed.ignored:
            _LOG.warning("foreign drop ignored paths: %d", parsed.ignored)
        foreign.paths = parsed.paths
        foreign.ignored = parsed.ignored
        foreign.error = parsed.error
        foreign.ready = True
        self._resolve_foreign(foreign)

    def _request_default_action(self, foreign: _ForeignDrag, destination: Path) -> None:
        if (
            destination in foreign.default_move
            or destination in foreign.checking
            or not foreign.paths
        ):
            return
        foreign.checking.add(destination)
        paths = foreign.paths

        def check() -> None:
            result = _can_move(paths, destination)
            GLib.idle_add(self._on_default_checked, foreign, destination, result)

        threading.Thread(
            target=check,
            name="volna-drop-action",
            daemon=True,
        ).start()

    def _on_default_checked(
        self, foreign: _ForeignDrag, destination: Path, result: bool
    ) -> bool:
        if self._foreign is not foreign:
            return False
        foreign.checking.discard(destination)
        foreign.default_move[destination] = result
        self._resolve_foreign(foreign)
        return False

    def _foreign_ready(
        self,
        foreign: _ForeignDrag,
        destination: Path,
        ctrl: bool,
        shift: bool,
    ) -> bool:
        if not foreign.ready:
            return False
        if foreign.error is not None or not foreign.paths:
            return True
        if ctrl or shift:
            return True
        return destination in foreign.default_move

    def _foreign_action(
        self,
        foreign: _ForeignDrag,
        destination: Path,
        ctrl: bool,
        shift: bool,
        offered: Gdk.DragAction,
    ) -> Gdk.DragAction:
        if foreign.error is not None or not foreign.paths:
            return Gdk.DragAction(0)
        if not self._session.accepts_external(destination, foreign.paths):
            return Gdk.DragAction(0)
        if not ctrl and not shift:
            self._request_default_action(foreign, destination)
        return _choose_action(
            offered,
            ctrl,
            shift,
            foreign.default_move.get(destination, False),
        )

    def _resolve_foreign(self, foreign: _ForeignDrag) -> None:
        pending = foreign.pending
        if pending is None or self._foreign is not foreign:
            return
        destination, ctrl, shift, offered = pending
        if (
            foreign.ready
            and foreign.paths
            and foreign.error is None
            and not ctrl
            and not shift
        ):
            # The default copy/move check needs a destination; a drop that
            # waited for the data starts it now.
            self._request_default_action(foreign, destination)
        if not self._foreign_ready(foreign, destination, ctrl, shift):
            return
        foreign.pending = None
        action = self._foreign_action(foreign, destination, ctrl, shift, offered)
        self._finish_foreign(foreign, destination, action)

    def _finish_foreign(
        self,
        foreign: _ForeignDrag,
        destination: Path,
        action: Gdk.DragAction,
    ) -> bool:
        accepted = False
        if (
            action != Gdk.DragAction(0)
            and foreign.error is None
            and foreign.paths
            and self._session.accepts_external(destination, foreign.paths)
        ):
            kind = (
                TransferKind.MOVE if action & Gdk.DragAction.MOVE else TransferKind.COPY
            )
            accepted = self._session.drop_external(
                destination,
                kind,
                foreign.paths,
                ignored=foreign.ignored,
            )
        foreign.drop.finish(action if accepted else Gdk.DragAction(0))
        if self._foreign is foreign:
            self._foreign = None
        return accepted

    def _cancel_foreign(self, foreign: _ForeignDrag) -> None:
        foreign.cancellable.cancel()

    def _heat(self, widget: Gtk.Widget | None) -> None:
        if widget is self._hot:
            return

        if self._hot is not None:
            self._hot.remove_css_class(HOT_CLASS)
        self._hot = widget
        if widget is not None:
            widget.add_css_class(HOT_CLASS)


def _modifiers(drop: Gdk.Drop) -> tuple[bool, bool]:
    """Whether Ctrl and Shift are held during the drag.

    ``Gdk.Drop`` lists every offered action whatever the modifiers are, and
    the selected action is the one the target returned last, so neither tells
    the target what the user asked. The seat's keyboard carries the modifier
    state during a drag (checked on X11, 2026-12-15); the pointer device does
    not.
    """
    drag = drop.get_drag()
    device = drag.get_device() if drag is not None else None
    if device is None:
        return False, False

    seat = device.get_seat()
    keyboard = seat.get_keyboard() if seat is not None else None
    state = device.get_modifier_state()
    if keyboard is not None:
        state |= keyboard.get_modifier_state()

    return (
        bool(state & Gdk.ModifierType.CONTROL_MASK),
        bool(state & Gdk.ModifierType.SHIFT_MASK),
    )


def _wants_copy(drop: Gdk.Drop) -> bool:
    return _modifiers(drop)[0]


def _choose_action(
    offered: Gdk.DragAction,
    ctrl: bool,
    shift: bool,
    default_move: bool,
) -> Gdk.DragAction:
    allowed = offered & (Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
    if allowed == Gdk.DragAction(0):
        return Gdk.DragAction(0)

    if ctrl:
        return (
            Gdk.DragAction.COPY if allowed & Gdk.DragAction.COPY else Gdk.DragAction(0)
        )
    if shift:
        return (
            Gdk.DragAction.MOVE if allowed & Gdk.DragAction.MOVE else Gdk.DragAction(0)
        )

    preferred = Gdk.DragAction.MOVE if default_move else Gdk.DragAction.COPY
    if allowed & preferred:
        return preferred
    if allowed & Gdk.DragAction.COPY:
        return Gdk.DragAction.COPY
    if allowed & Gdk.DragAction.MOVE:
        return Gdk.DragAction.MOVE
    return Gdk.DragAction(0)


def _can_move(paths: Sequence[Path], destination: Path) -> bool:
    """Whether a plain drop should move: one filesystem, source writable."""
    try:
        target = os.stat(destination)
        if not stat.S_ISDIR(target.st_mode):
            return False
        if not os.access(destination, os.W_OK | os.X_OK):
            return False
        for path in paths:
            parent = path.parent
            parent_stat = os.stat(parent)
            if parent_stat.st_dev != target.st_dev:
                return False
            if not os.access(parent, os.W_OK | os.X_OK):
                return False
        return True
    except OSError:
        return False


def _error_message(exc: BaseException) -> str:
    message = getattr(exc, "message", None)
    return str(message) if message else str(exc)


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
