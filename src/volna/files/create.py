"""Create an empty file or directory as a direct child of a local directory.

The name comes from a dialog and is therefore untrusted input: it is validated
as one path component before any filesystem call, and the creation itself uses
``O_EXCL``/``mkdir`` so an existing object is never replaced, even when it
appears between the check and the call.
"""

from __future__ import annotations

import errno
import logging
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from ..i18n import _
from ..text import one_line

_LOG = logging.getLogger("volna.create")

NAME_MAX = 255

_INVALID_NAME = _("Недопустимое имя")
_EMPTY_NAME = _("Введите имя")
_LONG_NAME = _("Имя слишком длинное")
_EXISTS = _("Объект с таким именем уже существует")
_NO_ACCESS = _("Нет прав на создание в этом каталоге")
_READ_ONLY = _("Каталог доступен только для чтения")
_NO_SPACE = _("Недостаточно места на диске")
_NO_DIRECTORY = _("Каталог больше не существует")
_NOT_DIRECTORY = _("Указанный путь не является каталогом")
_BAD_DIRECTORY = _("Недопустимый путь к каталогу")


class CreateKind(Enum):
    """What the dialog asks the filesystem to create."""

    FILE = "file"
    DIRECTORY = "directory"


@dataclass(frozen=True, slots=True)
class CreateTarget:
    """One entry to create directly inside ``directory``."""

    directory: Path
    name: str
    kind: CreateKind

    @property
    def path(self) -> Path:
        return self.directory / self.name


@dataclass(frozen=True, slots=True)
class CreateResult:
    """The result the dialog and the listing act on."""

    target: CreateTarget
    created: bool
    error: str | None = None


def validate_name(name: str) -> str | None:
    """Return a user-facing reason when ``name`` is not one file name."""
    if not name or not name.strip():
        return _EMPTY_NAME
    if name in (".", "..") or "/" in name or "\0" in name:
        return _INVALID_NAME
    try:
        encoded = name.encode("utf-8")
    except UnicodeEncodeError:
        return _INVALID_NAME
    if len(encoded) > NAME_MAX:
        return _LONG_NAME
    return None


def create_entry(
    directory: Path,
    name: str,
    kind: CreateKind,
) -> CreateResult:
    """Create one empty file or directory without replacing anything."""
    raw_directory = Path(os.fspath(directory))
    if not raw_directory.is_absolute():
        return CreateResult(
            CreateTarget(raw_directory, name, kind),
            False,
            _BAD_DIRECTORY,
        )

    normalized = Path(os.path.normpath(os.fspath(raw_directory)))
    target = CreateTarget(normalized, name, kind)
    error = validate_name(name)
    if error is not None:
        return CreateResult(target, False, error)
    if target.path.parent != normalized:
        return CreateResult(target, False, _INVALID_NAME)

    try:
        if kind is CreateKind.FILE:
            descriptor = os.open(
                target.path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o666,
            )
            os.close(descriptor)
        else:
            os.mkdir(target.path, 0o777)
    except OSError as exc:
        _LOG.warning(
            "cannot create %s: %s",
            one_line(target.path),
            one_line(exc),
        )
        return CreateResult(target, False, _error_message(exc))

    _LOG.info(
        "created %s (%s)",
        one_line(target.path),
        "file" if kind is CreateKind.FILE else "directory",
    )
    return CreateResult(target, True)


def _error_message(exc: OSError) -> str:
    code = exc.errno
    if code == errno.EEXIST:
        return _EXISTS
    if code in (errno.EACCES, errno.EPERM):
        return _NO_ACCESS
    if code == errno.EROFS:
        return _READ_ONLY
    if code in (errno.ENOSPC, errno.EDQUOT):
        return _NO_SPACE
    if code == errno.ENAMETOOLONG:
        return _LONG_NAME
    if code == errno.ENOENT:
        return _NO_DIRECTORY
    if code == errno.ENOTDIR:
        return _NOT_DIRECTORY

    reason = exc.strerror or str(exc)
    return _("Не удалось создать: %(reason)s") % {"reason": one_line(reason)}
