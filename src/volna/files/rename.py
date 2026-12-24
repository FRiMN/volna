"""Rename one listing entry in place: never replace another object.

The only operation is a change of the last path component under the same
parent. Nothing is copied, followed or opened: a symlink is renamed as a link,
a FIFO or a device as a directory record, so a special file cannot block the
call.

The refusal of an occupied name is the data-loss boundary of this feature. A
check in front of ``rename()`` leaves a window in which an external writer
creates the name, and POSIX ``rename()`` then silently destroys it. The engine
therefore asks the kernel for an atomic no-replace rename (``renameat2`` with
``RENAME_NOREPLACE`` on Linux) and takes the refusal from that call. Where the
platform or the filesystem cannot do it, the rename is refused with a reason
instead of being emulated: an emulation that falls back to ``rename()`` would
reintroduce exactly the race it is meant to close
(design/decisions/files/rename.md).

The path comes from the listing and may be stale, so a target is accepted only
as a direct child of the directory that listing shows (``listed_child``).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from pathlib import Path

from ..i18n import _
from ..text import one_line
from .listing import listed_child

_LOG = logging.getLogger("volna.rename")

# The two constants of the syscall; named here so a reader does not have to
# hold the libc headers open, and so the test can assert the flag it passes.
AT_FDCWD = -100
RENAME_NOREPLACE = 1

# ``PC_NAME_MAX`` is per filesystem; this is the value every local one returns
# and what a directory that cannot answer falls back to.
_FALLBACK_NAME_MAX = 255

# The kernel reports "I do not know this flag" these ways, depending on the
# layer that refuses: no syscall, an old or unusual filesystem.
_UNSUPPORTED = frozenset(
    {
        errno.ENOSYS,
        errno.EINVAL,
        errno.EOPNOTSUPP,
        getattr(errno, "ENOTSUP", errno.EOPNOTSUPP),
    }
)


class RenameKind(Enum):
    RENAMED = "renamed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RenameTarget:
    """One listing entry to rename, independent of the view that found it."""

    path: Path
    name: str
    is_dir: bool = False


@dataclass(frozen=True, slots=True)
class RenameResult:
    target: RenameTarget
    kind: RenameKind
    new_path: Path | None = None
    # The reason the window shows in the rename dialog; already Russian.
    error: str | None = None
    # The technical reason for the journal's detail: errno name and message.
    detail: str = ""

    @property
    def done(self) -> bool:
        return self.kind is RenameKind.RENAMED


def rename_target(
    target: RenameTarget,
    directory: Path,
    new_name: str,
) -> RenameResult:
    """Rename one direct child of ``directory`` to ``new_name``."""
    path = listed_child(target.path, directory)
    if path is None:
        _LOG.warning(
            "refusing to rename %s: not a child of %s",
            one_line(target.path),
            one_line(directory),
        )
        return _failed(
            target,
            _("Object is not from this directory"),
            _("path is outside the listing directory"),
        )

    problem = validate_name(new_name, directory)
    if problem is not None:
        return _failed(target, problem, _("name is not a single path component"))

    destination = path.parent / new_name
    if destination == path:
        # The dialog closes on an unchanged name without a write; the engine
        # keeps that rule for a caller that asks anyway (R-IDEMPOTENT).
        return RenameResult(target, RenameKind.RENAMED, destination)

    try:
        _rename_noreplace(path, destination)
    except FileExistsError:
        if not _is_same_object(path, destination):
            _LOG.info(
                "cannot rename %s: %s is taken", one_line(path), one_line(destination)
            )
            return _failed(
                target, _("Name is already taken"), _("destination already exists")
            )
        # A case-only change on a case-insensitive filesystem is the object
        # colliding with itself, not with another one: the plain call lets the
        # filesystem apply the new spelling.
        try:
            os.rename(path, destination)
        except OSError as exc:
            return _failed_from_os(target, path, exc)
    except OSError as exc:
        return _failed_from_os(target, path, exc)

    _LOG.info("renamed %s to %s", one_line(path), one_line(destination))
    return RenameResult(target, RenameKind.RENAMED, destination)


def validate_name(name: str, directory: Path) -> str | None:
    """The reason ``name`` cannot be one path component, or ``None``."""
    if not name:
        return _("Name cannot be empty")
    if name in (".", ".."):
        return _("The special name “.” or “..” is not allowed")
    if "/" in name:
        return _("Name cannot contain “/”")
    if "\x00" in name:
        return _("Name contains an invalid character")

    limit = name_max(directory)
    if len(os.fsencode(name)) > limit:
        return _("Name is longer than %(limit)d bytes") % {"limit": limit}

    return None


def name_max(directory: Path) -> int:
    """Bytes a name may take in ``directory``'s filesystem."""
    try:
        return int(os.pathconf(directory, "PC_NAME_MAX"))
    except (OSError, ValueError):
        return _FALLBACK_NAME_MAX


def base_name_length(name: str, is_dir: bool) -> int:
    """How much of ``name`` the rename field selects at first.

    A regular file with a known extension is usually renamed by its stem, so
    the extension stays; a directory, a name without a dot and a dotfile have
    no extension to keep, and the whole name is selected.
    """
    if is_dir or name.startswith("."):
        return len(name)

    stem, dot, _extension = name.rpartition(".")
    if not dot:
        return len(name)

    return len(stem)


def rename_report(old_name: str, new_name: str, done: bool) -> str:
    """The journal's one line: what happened to which name."""
    verb = _("Renamed") if done else _("Failed to rename")
    return f"{verb}: {one_line(old_name)} → {one_line(new_name)}"


def _failed(target: RenameTarget, error: str, detail: str) -> RenameResult:
    return RenameResult(target, RenameKind.FAILED, error=error, detail=detail)


def _failed_from_os(target: RenameTarget, path: Path, exc: OSError) -> RenameResult:
    code = exc.errno or errno.EIO
    detail = f"{errno.errorcode.get(code, code)}: {exc.strerror or exc}"
    error = _reason(code, exc)
    _LOG.warning(
        "cannot rename %s: %s",
        one_line(path),
        one_line(detail),
    )
    return RenameResult(target, RenameKind.FAILED, error=error, detail=detail)


def _reason(code: int, exc: OSError) -> str:
    if code in _UNSUPPORTED:
        return _("The filesystem does not support rename without replacement")
    if code == errno.EEXIST:
        return _("Name is already taken")
    if code == errno.ENOENT:
        return _("Object disappeared")
    if code in (errno.EACCES, errno.EROFS):
        return _("Directory is read-only")
    if code == errno.EPERM:
        return _("No permission to rename")
    if code == errno.EBUSY:
        return _("Object is busy")
    if code == errno.EXDEV:
        return _("Object is on another filesystem")
    if code == errno.ENAMETOOLONG:
        return _("Name is longer than the filesystem limit")

    return exc.strerror or _("Failed to rename")


def _is_same_object(left: Path, right: Path) -> bool:
    """Whether two names are the same directory record, without following links."""
    try:
        one = os.lstat(left)
        other = os.lstat(right)
    except OSError:
        return False

    return (one.st_dev, one.st_ino) == (other.st_dev, other.st_ino)


def rename_noreplace(source: Path, destination: Path) -> None:
    """Atomic rename that never replaces; ``OSError`` carries the errno.

    Shared with the move engine, which needs the same guarantee.
    """
    _rename_noreplace(source, destination)


def _rename_noreplace(source: Path, destination: Path) -> None:
    """``renameat2(..., RENAME_NOREPLACE)``, or ``OSError`` with its errno."""
    renameat2 = _renameat2()
    ctypes.set_errno(0)
    result = renameat2(
        AT_FDCWD,
        os.fsencode(source),
        AT_FDCWD,
        os.fsencode(destination),
        RENAME_NOREPLACE,
    )
    if result == 0:
        return

    code = ctypes.get_errno() or errno.EIO
    raise OSError(code, os.strerror(code), os.fspath(destination))


def _renameat2() -> Callable[..., int]:
    """The libc entry point; a platform without it raises ``OSError(ENOSYS)``."""
    function = getattr(_libc(), "renameat2", None)
    if function is None:
        raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))

    return function  # type: ignore[no-any-return]


@lru_cache(maxsize=1)
def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(ctypes.util.find_library("c") or None, use_errno=True)
