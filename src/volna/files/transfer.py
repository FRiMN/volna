"""Copy and move listing entries into a directory, never overwriting anything.

The paths come from the listing and may be stale, so a source is accepted only
as a direct child of the directory the user was looking at (R-BOUNDARY, the
same ``listed_child`` check as delete and rename). The destination must be an
existing directory and must not lie inside the source tree.

Rules that protect the user's data (design/decisions/files/copy-move.md):

* an existing destination is never replaced or merged: a copy takes a free
  ``name (копия).ext``, a move skips the object and reports the conflict;
* a move removes the source only after the whole copy succeeded;
* only regular files, directories and symlinks are opened; a symlink is copied
  as a link and a recursive walk never enters a symlinked directory; a FIFO or
  a device is renamed at most, never read (``open()`` on it would block);
* a stopped or failed copy removes the half-written file and the directories
  this transfer created, if they are empty.

Everything here runs on a worker thread and touches no widgets.
"""

from __future__ import annotations

import errno
import logging
import os
import stat
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import gi

from ..i18n import _, ngettext

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from ..text import one_line  # noqa: E402
from .delete import delete_tree  # noqa: E402
from .listing import listed_child  # noqa: E402
from .rename import rename_noreplace  # noqa: E402

_LOG = logging.getLogger("volna.transfer")

NAME_MAX = 255
_MAX_COPIES = 1000
_COPY_FLAGS = Gio.FileCopyFlags.NOFOLLOW_SYMLINKS | Gio.FileCopyFlags.ALL_METADATA

# Reported by one top-level object as ``(bytes_done, bytes_total)``; only a
# single regular file has a byte progress worth showing.
ByteProgress = Callable[[int, int], None]


class TransferKind(Enum):
    COPY = "copy"
    MOVE = "move"


class TransferOutcome(Enum):
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class TransferTarget:
    """One entry to copy or move, independent of the view that found it."""

    path: Path
    name: str
    is_dir: bool = False


@dataclass(frozen=True, slots=True)
class TransferResult:
    target: TransferTarget
    outcome: TransferOutcome
    error: str | None = None
    destination: Path | None = None

    @property
    def done(self) -> bool:
        return self.outcome is TransferOutcome.DONE


def transfer_targets(
    kind: TransferKind,
    targets: Iterable[TransferTarget],
    source: Path,
    destination: Path,
    cancellable: Gio.Cancellable | None = None,
) -> tuple[TransferResult, ...]:
    """Transfer every target in order; one failure does not stop the rest."""
    results: list[TransferResult] = []
    for target in targets:
        if cancellable is not None and cancellable.is_cancelled():
            results.append(TransferResult(target, TransferOutcome.CANCELLED))
            continue
        results.append(transfer_target(kind, target, source, destination, cancellable))

    return tuple(results)


def transfer_target(
    kind: TransferKind,
    target: TransferTarget,
    source: Path,
    destination: Path,
    cancellable: Gio.Cancellable | None = None,
    progress: ByteProgress | None = None,
) -> TransferResult:
    """Copy or move one entry into ``destination``."""
    path = listed_child(target.path, source)
    if path is None:
        _LOG.warning(
            "refusing to transfer %s: not a child of %s",
            one_line(target.path),
            one_line(source),
        )
        return _failed(target, "not a direct child of the listed directory")

    refusal = _check_destination(path, destination)
    if refusal is not None:
        return _failed(target, refusal)

    try:
        mode = os.lstat(path).st_mode
    except OSError as exc:
        return _failed(target, _os_reason(exc))

    if kind is TransferKind.MOVE and path.parent == _normal(destination):
        # Moving an object into the directory it is in changes nothing.
        return TransferResult(target, TransferOutcome.DONE, destination=path)

    try:
        if kind is TransferKind.COPY:
            created = _copy_with_free_name(
                path, mode, destination, cancellable, progress
            )
        else:
            created = _move(path, mode, destination, cancellable, progress)
    except _Cancelled:
        return TransferResult(target, TransferOutcome.CANCELLED)
    except _Refused as exc:
        return _failed(target, str(exc))
    except GLib.Error as exc:
        if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
            return TransferResult(target, TransferOutcome.CANCELLED)
        _LOG.warning("cannot transfer %s: %s", one_line(path), one_line(exc.message))
        return _failed(target, exc.message)
    except OSError as exc:
        _LOG.warning("cannot transfer %s: %s", one_line(path), one_line(exc))
        return _failed(target, _os_reason(exc))

    _LOG.info(
        "%s %s -> %s",
        kind.value,
        one_line(path),
        one_line(created),
    )
    return TransferResult(target, TransferOutcome.DONE, destination=created)


def free_name(name: str, is_dir: bool, attempt: int) -> str:
    """The ``attempt``-th conflict-free spelling of ``name``.

    ``attempt`` 1 is ``name (копия).ext``, 2 is ``name (копия 2).ext``; a
    directory keeps its whole name as the stem. The result fits ``NAME_MAX``
    bytes: the stem is cut on a character boundary, the extension is kept.
    """
    stem, suffix = (name, "") if is_dir else os.path.splitext(name)
    mark = (
        _(" (копия)")
        if attempt <= 1
        else _(" (копия %(attempt)d)") % {"attempt": attempt}
    )
    room = NAME_MAX - len((mark + suffix).encode())
    raw = stem.encode()
    if len(raw) > room:
        stem = raw[: max(room, 0)].decode(errors="ignore")

    return f"{stem}{mark}{suffix}"


def transfer_title(kind: TransferKind, targets: Sequence[TransferTarget]) -> str:
    """The operation row's name: one entry by name, a set by its count."""
    verb = _("Копирование") if kind is TransferKind.COPY else _("Перенос")
    if len(targets) == 1:
        return _("%(verb)s %(name)s") % {
            "verb": verb,
            "name": one_line(targets[0].name),
        }
    return ngettext(
        "%(verb)s: %(count)d объект",
        "%(verb)s: %(count)d объекта",
        len(targets),
    ) % {"verb": verb, "count": len(targets)}


def transfer_summary(
    kind: TransferKind,
    results: Sequence[TransferResult],
) -> str:
    """One-line result for the status bar."""
    if not results:
        return (
            _("Нечего копировать")
            if kind is TransferKind.COPY
            else _("Нечего переносить")
        )

    copy = kind is TransferKind.COPY
    done = sum(1 for result in results if result.done)
    if len(results) == 1:
        result = results[0]
        name = one_line(result.target.name)
        if result.done:
            return (
                _("Скопировано: %(name)s") % {"name": name}
                if copy
                else _("Перенесено: %(name)s") % {"name": name}
            )
        if result.outcome is TransferOutcome.CANCELLED:
            return _("Отменено: %(name)s") % {"name": name}
        return (
            _("Не удалось скопировать: %(name)s") % {"name": name}
            if copy
            else _("Не удалось перенести: %(name)s") % {"name": name}
        )

    verb = _("Скопировано") if copy else _("Перенесено")
    if done == len(results):
        return _("%(verb)s: %(done)d") % {"verb": verb, "done": done}
    if done:
        return _("%(verb)s: %(done)d из %(total)d") % {
            "verb": verb,
            "done": done,
            "total": len(results),
        }
    if all(r.outcome is TransferOutcome.CANCELLED for r in results):
        return _("Отменено")
    return (
        _("Не удалось скопировать: %(count)d") % {"count": len(results)}
        if copy
        else _("Не удалось перенести: %(count)d") % {"count": len(results)}
    )


class _Refused(Exception):
    """A reason to leave an object alone, already phrased for the user."""


class _Cancelled(Exception):
    """The transfer was stopped between two steps."""


def _failed(target: TransferTarget, error: str) -> TransferResult:
    return TransferResult(target, TransferOutcome.FAILED, error)


def _normal(path: Path) -> Path:
    return Path(os.path.normpath(os.fspath(path)))


def _check_destination(source: Path, destination: Path) -> str | None:
    """Why ``destination`` cannot receive ``source``, or ``None``."""
    if "\x00" in os.fspath(destination) or not destination.is_absolute():
        return "the destination is not an absolute path"

    try:
        real = Path(os.path.realpath(destination))
        mode = os.stat(real).st_mode
    except OSError as exc:
        return f"the destination is not available: {_os_reason(exc)}"

    if not stat.S_ISDIR(mode):
        return "the destination is not a directory"

    # The source's own location is canonical too, so a symlinked parent cannot
    # hide the nesting; the entry itself is not resolved (a symlink is a link).
    real_source = Path(os.path.realpath(source.parent)) / source.name
    try:
        is_dir = stat.S_ISDIR(os.lstat(source).st_mode)
    except OSError as exc:
        return _os_reason(exc)

    if is_dir and (real == real_source or real_source in real.parents):
        return "the destination is inside the source"

    return None


def _copy_with_free_name(
    path: Path,
    mode: int,
    destination: Path,
    cancellable: Gio.Cancellable | None,
    progress: ByteProgress | None,
) -> Path:
    """Copy under the first name nobody holds; the copy itself never replaces."""
    is_dir = stat.S_ISDIR(mode)
    for attempt in range(_MAX_COPIES):
        name = path.name if attempt == 0 else free_name(path.name, is_dir, attempt)
        target = destination / name
        try:
            _copy_entry(path, mode, target, cancellable, progress)
        except _Occupied:
            continue

        return target

    raise _Refused("no free name for the copy")


class _Occupied(Exception):
    """The top-level destination name already exists."""


def _copy_entry(
    path: Path,
    mode: int,
    target: Path,
    cancellable: Gio.Cancellable | None,
    progress: ByteProgress | None,
) -> None:
    """Copy one top-level entry; on failure leave nothing half-made behind."""
    created: list[Path] = []
    try:
        _copy_node(path, mode, target, cancellable, progress, created, top=True)
    except BaseException:
        _remove_created(created)
        raise


def _copy_node(
    path: Path,
    mode: int,
    target: Path,
    cancellable: Gio.Cancellable | None,
    progress: ByteProgress | None,
    created: list[Path],
    *,
    top: bool,
) -> None:
    if cancellable is not None and cancellable.is_cancelled():
        raise _Cancelled

    source = Gio.File.new_for_path(os.fspath(path))
    destination = Gio.File.new_for_path(os.fspath(target))

    if stat.S_ISDIR(mode):
        try:
            destination.make_directory(cancellable)
        except GLib.Error as exc:
            if top and _is_exists(exc):
                raise _Occupied from exc
            raise

        created.append(target)
        for child in sorted(_child_names(source)):
            child_path = path / child
            child_mode = os.lstat(child_path).st_mode
            _copy_node(
                child_path,
                child_mode,
                target / child,
                cancellable,
                None,
                created,
                top=False,
            )

        _copy_attributes(source, destination)
        return

    if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
        raise _Refused("a special file is not copied")

    callback = None
    if progress is not None and stat.S_ISREG(mode):

        def callback(current: int, total: int, _data: object = None) -> None:
            progress(current, total)

    # Registered before the copy: a failure in the middle may leave a partial
    # file that GIO did not clean up, and only this transfer's own file is
    # removed (``_remove_created`` skips anything it did not create).
    created.append(target)
    try:
        source.copy(destination, _COPY_FLAGS, cancellable, callback, None)
    except GLib.Error as exc:
        if _is_exists(exc):
            # Not ours: GIO refused to touch an existing object.
            created.remove(target)
            if top:
                raise _Occupied from exc
        raise


def _copy_attributes(source: Gio.File, destination: Gio.File) -> None:
    """Directory times and permissions, best effort."""
    try:
        info = source.query_info(
            "unix::mode,time::modified,time::access",
            Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS,
            None,
        )
        destination.set_attributes_from_info(
            info, Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None
        )
    except GLib.Error:
        _LOG.debug("copying directory attributes failed", exc_info=True)


def _child_names(directory: Gio.File) -> Iterator[str]:
    enumerator = directory.enumerate_children(
        Gio.FILE_ATTRIBUTE_STANDARD_NAME,
        Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS,
        None,
    )
    try:
        while True:
            info = enumerator.next_file(None)
            if info is None:
                break
            yield info.get_name()
    finally:
        try:
            enumerator.close(None)
        except GLib.Error:
            _LOG.debug("closing a copied directory failed", exc_info=True)


def _remove_created(created: Sequence[Path]) -> None:
    """Remove what a failed copy made: files it wrote, directories if empty."""
    for path in reversed(created):
        try:
            mode = os.lstat(path).st_mode
        except OSError:
            continue

        try:
            if stat.S_ISDIR(mode):
                os.rmdir(path)
            else:
                os.unlink(path)
        except OSError:
            _LOG.debug("cleanup of %s failed", one_line(path), exc_info=True)


def _move(
    path: Path,
    mode: int,
    destination: Path,
    cancellable: Gio.Cancellable | None,
    progress: ByteProgress | None,
) -> Path:
    """Rename without replacing; across file systems copy first, delete after."""
    target = destination / path.name
    try:
        rename_noreplace(path, target)
    except OSError as exc:
        if exc.errno in (errno.EEXIST, errno.ENOTEMPTY):
            raise _Refused("the name is already taken in the destination") from exc
        if exc.errno not in (errno.EXDEV, errno.ENOSYS, errno.EINVAL):
            raise
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode)):
            raise _Refused("a special file moves only within one file system") from exc
    else:
        return target

    try:
        _copy_entry(path, mode, target, cancellable, progress)
    except _Occupied as exc:
        raise _Refused("the name is already taken in the destination") from exc

    # The copy is complete; only now does the source go.
    delete_tree(Gio.File.new_for_path(os.fspath(path)))
    return target


def _is_exists(exc: GLib.Error) -> bool:
    return bool(
        exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.EXISTS)
        or exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.WOULD_MERGE)
    )


def _os_reason(exc: OSError) -> str:
    return exc.strerror or str(exc)
