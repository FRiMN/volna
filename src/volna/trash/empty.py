"""Permanently delete everything in ``trash:///``.

``Gio.File.delete`` removes a top-level child of the trash root permanently;
there is no "empty trash" call in GIO, so this module enumerates the root and
deletes each child. GVfs rejects modifications inside a trashed directory
(“Items in the trash may not be modified”), so an item is deleted whole, not
child by child. One failure does not stop the rest: the failed object stays in
the trash and is reported, like a failed restore.

Only direct children of the configured trash root are accepted. The URI comes
from GIO, but a bad value must never turn "empty the trash" into a delete of an
arbitrary path, so the parent check is the guard at the trust boundary.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from .location import TRASH_URI  # noqa: E402

_LOG = logging.getLogger("volna.trash")


class EmptyError(RuntimeError):
    """The trash root could not be enumerated."""


class EmptyOutcome(Enum):
    REMOVED = "removed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class EmptyTarget:
    """One trashed item to delete permanently."""

    uri: str
    name: str


@dataclass(frozen=True, slots=True)
class EmptyResult:
    target: EmptyTarget
    outcome: EmptyOutcome
    error: str | None = None

    @property
    def removed(self) -> bool:
        return self.outcome is EmptyOutcome.REMOVED


def empty_trash(uri: str = TRASH_URI) -> tuple[EmptyResult, ...]:
    """Enumerate the trash root and permanently delete every child."""
    root = Gio.File.new_for_uri(uri)
    try:
        enumerator = root.enumerate_children(
            Gio.FILE_ATTRIBUTE_STANDARD_NAME,
            Gio.FileQueryInfoFlags.NONE,
            None,
        )
    except GLib.Error as exc:
        raise EmptyError(exc.message) from exc

    targets: list[EmptyTarget] = []
    try:
        while True:
            try:
                info = enumerator.next_file(None)
            except GLib.Error as exc:
                raise EmptyError(exc.message) from exc
            if info is None:
                break

            child = enumerator.get_child(info)
            if child is None:
                _LOG.warning("trash child %r has no URI", info.get_name())
                continue
            targets.append(EmptyTarget(child.get_uri(), info.get_name()))
    finally:
        try:
            enumerator.close(None)
        except GLib.Error:
            _LOG.debug("closing the trash enumerator failed", exc_info=True)

    return empty_targets(targets, root_uri=uri)


def empty_targets(
    targets: Iterable[EmptyTarget],
    *,
    root_uri: str = TRASH_URI,
) -> tuple[EmptyResult, ...]:
    """Delete every target in order; one failure does not stop the rest."""
    return tuple(empty_target(target, root_uri=root_uri) for target in targets)


def empty_target(target: EmptyTarget, *, root_uri: str = TRASH_URI) -> EmptyResult:
    """Permanently delete one item if it is a direct child of ``root_uri``."""
    root = Gio.File.new_for_uri(root_uri)
    file = Gio.File.new_for_uri(target.uri)
    parent = file.get_parent()
    if parent is None or not parent.equal(root):
        return EmptyResult(
            target,
            EmptyOutcome.FAILED,
            "not a direct child of the trash",
        )

    try:
        _delete_tree(file)
    except GLib.Error as exc:
        # A concurrent deletion already achieved the goal.
        if _is_not_found(exc):
            return EmptyResult(target, EmptyOutcome.REMOVED)
        return EmptyResult(target, EmptyOutcome.FAILED, exc.message)

    return EmptyResult(target, EmptyOutcome.REMOVED)


def _delete_tree(file: Gio.File) -> None:
    """Delete ``file`` without following a final symlink.

    The first attempt is a plain ``Gio.File.delete``. The GVfs trash backend
    accepts it only for a **top-level** item and removes the whole item, even a
    non-empty directory; trying to delete its children is exactly what the
    backend rejects with “Items in the trash may not be modified”. A local
    backend (the test root) returns ``NOT_EMPTY`` for a directory instead, so
    only that error falls back to deleting the children first.
    """
    try:
        file.delete(None)
        return
    except GLib.Error as exc:
        if _is_not_found(exc):
            return
        if not _is_not_empty(exc):
            raise

    children = _children(file)
    for child in children:
        _delete_tree(child)
    try:
        file.delete(None)
    except GLib.Error as exc:
        if not _is_not_found(exc):
            raise


def _children(file: Gio.File) -> tuple[Gio.File, ...]:
    try:
        enumerator = file.enumerate_children(
            Gio.FILE_ATTRIBUTE_STANDARD_NAME,
            Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS,
            None,
        )
    except GLib.Error as exc:
        if _is_not_found(exc):
            return ()
        raise

    children: list[Gio.File] = []
    try:
        while True:
            info = enumerator.next_file(None)
            if info is None:
                break
            child = enumerator.get_child(info)
            if child is not None:
                children.append(child)
    finally:
        try:
            enumerator.close(None)
        except GLib.Error:
            _LOG.debug("closing a trash directory failed", exc_info=True)

    return tuple(children)


def _is_not_found(exc: GLib.Error) -> bool:
    return bool(exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_FOUND))


def _is_not_empty(exc: GLib.Error) -> bool:
    return bool(exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_EMPTY))


def empty_summary(results: Sequence[EmptyResult]) -> str:
    """One-line result for the status bar after emptying the trash."""
    if not results:
        return "Корзина уже пуста"

    removed = sum(1 for result in results if result.removed)
    if removed == len(results):
        return f"Корзина очищена: {removed}"
    if removed:
        return f"Удалено: {removed} из {len(results)}"
    return f"Не удалось очистить корзину: {len(results)}"
