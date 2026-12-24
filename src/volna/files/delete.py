"""Delete a listing entry: move it to the trash or remove it permanently.

The path comes from the listing and may be stale, so a target is accepted only
as a direct child of the directory the user is looking at. That check is the
trust boundary: a context menu must never be able to delete an arbitrary path
just because an entry's path was modified.

The recoverable action is ``Gio.File.trash``; permanent deletion is reserved
for the explicit Shift action (design/decisions/files/context-menu-delete.md).
Neither follows a final symlink: a link is moved or deleted as a link, and the
recursive permanent delete does not descend into a symlinked directory.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import gi

from ..i18n import _, ngettext

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from ..text import one_line  # noqa: E402
from .listing import listed_child  # noqa: E402

_LOG = logging.getLogger("volna.delete")


class DeleteKind(Enum):
    TRASHED = "trashed"
    REMOVED = "removed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class DeleteTarget:
    """One listing entry to delete, independent of the view that found it."""

    path: Path
    name: str
    is_dir: bool = False


@dataclass(frozen=True, slots=True)
class DeleteResult:
    target: DeleteTarget
    kind: DeleteKind
    error: str | None = None

    @property
    def done(self) -> bool:
        return self.kind is not DeleteKind.FAILED


def delete_targets(
    targets: Iterable[DeleteTarget],
    directory: Path,
    permanent: bool,
) -> tuple[DeleteResult, ...]:
    """Delete every target in order; one failure does not stop the rest."""
    return tuple(delete_target(target, directory, permanent) for target in targets)


def delete_target(
    target: DeleteTarget,
    directory: Path,
    permanent: bool,
) -> DeleteResult:
    """Move one entry to the trash, or delete it permanently."""
    path = listed_child(target.path, directory)
    if path is None:
        _LOG.warning(
            "refusing to delete %s: not a child of %s",
            one_line(target.path),
            one_line(directory),
        )
        return DeleteResult(
            target,
            DeleteKind.FAILED,
            "not a direct child of the listed directory",
        )

    file = Gio.File.new_for_path(os.fspath(path))
    try:
        if permanent:
            delete_tree(file)
            kind = DeleteKind.REMOVED
        else:
            if not _move_to_trash(file):
                return DeleteResult(
                    target,
                    DeleteKind.FAILED,
                    "the trash is not available",
                )
            kind = DeleteKind.TRASHED
    except GLib.Error as exc:
        # The entry disappeared while the menu was open: the user's goal is
        # already met, and a second delete must not report a failure.
        if _is_not_found(exc):
            return DeleteResult(
                target,
                DeleteKind.REMOVED if permanent else DeleteKind.TRASHED,
            )
        _LOG.warning(
            "cannot delete %s: %s",
            one_line(path),
            one_line(exc.message),
        )
        return DeleteResult(target, DeleteKind.FAILED, exc.message)

    _LOG.info("deleted %s (%s)", one_line(path), "permanent" if permanent else "trash")
    return DeleteResult(target, kind)


def delete_tree(file: Gio.File) -> None:
    """Delete ``file`` and its children without following a final symlink.

    The first attempt is a plain delete, which handles a file, an empty
    directory and a symlink. The local backend rejects a non-empty directory
    with ``NOT_EMPTY``, so only that error falls back to deleting the children
    first.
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
        delete_tree(child)

    try:
        file.delete(None)
    except GLib.Error as exc:
        if not _is_not_found(exc):
            raise


def delete_title(targets: Sequence[DeleteTarget]) -> str:
    """The operation row's name: one entry by name, a set by its count."""
    if len(targets) == 1:
        return _("Удаление %(name)s") % {"name": one_line(targets[0].name)}
    return ngettext(
        "Удаление: %(count)d объект",
        "Удаление: %(count)d объекта",
        len(targets),
    ) % {"count": len(targets)}


def delete_summary(
    results: Sequence[DeleteResult],
    permanent: bool,
) -> str:
    """One-line result for the status bar after a delete."""
    if not results:
        return _("Нечего удалять")

    done = sum(1 for result in results if result.done)
    if len(results) == 1:
        result = results[0]
        name = one_line(result.target.name)
        if result.kind is DeleteKind.TRASHED:
            return _("В корзину: %(name)s") % {"name": name}
        if result.kind is DeleteKind.REMOVED:
            return _("Удалено: %(name)s") % {"name": name}
        return _("Не удалось удалить: %(name)s") % {"name": name}

    verb = _("Удалено") if permanent else _("В корзину")
    if done == len(results):
        return _("%(verb)s: %(done)d") % {"verb": verb, "done": done}
    if done:
        return _("%(verb)s: %(done)d из %(total)d") % {
            "verb": verb,
            "done": done,
            "total": len(results),
        }
    return _("Не удалось удалить: %(count)d") % {"count": len(results)}


def _move_to_trash(file: Gio.File) -> bool:
    """Thin Gio call, kept separate so tests can replace the trash backend."""
    return bool(file.trash(None))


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
            _LOG.debug("closing a deleted directory failed", exc_info=True)

    return tuple(children)


def _is_not_found(exc: GLib.Error) -> bool:
    return bool(exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_FOUND))


def _is_not_empty(exc: GLib.Error) -> bool:
    return bool(exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_EMPTY))
