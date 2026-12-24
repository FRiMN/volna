"""Put trashed items back where they came from.

The source is a ``trash:///`` URI, the destination is the original path from
the item's ``trash::orig-path`` metadata. Restoring never overwrites: a path
that is already occupied is reported and the item stays in the trash. Missing
parent directories are recreated, which is what makes restoring an item whose
old folder was deleted useful.

The metadata is user data, so the original path is validated as an absolute,
normalized path before it reaches GIO (CWE-22 style traversal is not meaningful
for an absolute path, but a relative or empty value must never become a
destination). Control characters are escaped for UI and logs.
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

_LOG = logging.getLogger("volna.restore")

_CONTROL = str.maketrans({code: f"\\x{code:02x}" for code in (*range(0x20), 0x7F)})


class RestoreOutcome(Enum):
    RESTORED = "restored"
    INVALID_ORIGIN = "invalid-origin"
    EXISTS = "exists"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RestoreTarget:
    """One item to restore, independent of the listing model that found it."""

    uri: str
    name: str
    origin: str | None
    is_dir: bool = False


@dataclass(frozen=True, slots=True)
class RestoreResult:
    target: RestoreTarget
    outcome: RestoreOutcome
    error: str | None = None

    @property
    def restored(self) -> bool:
        return self.outcome is RestoreOutcome.RESTORED


def display_path(value: str) -> str:
    """A path safe for a single-line label or a log record."""
    return value.translate(_CONTROL)


def original_path(raw: str | None) -> Path | None:
    """The stored original path as an absolute :class:`Path`, if usable."""
    if not raw or "\x00" in raw:
        return None

    try:
        if not os.path.isabs(raw):
            return None
        path = Path(os.path.normpath(raw))
    except (OSError, ValueError):
        return None

    if not path.is_absolute() or str(path) in ("/", "//"):
        return None
    return path


def restore_targets(targets: Iterable[RestoreTarget]) -> tuple[RestoreResult, ...]:
    """Restore every target in order; one failure does not stop the rest."""
    return tuple(restore_target(target) for target in targets)


def restore_title(targets: Sequence[RestoreTarget]) -> str:
    """The operation row's name: one item by name, a set by its count."""
    if len(targets) == 1:
        return _("Восстановление %(name)s") % {"name": display_path(targets[0].name)}
    return ngettext(
        "Восстановление: %(count)d объект",
        "Восстановление: %(count)d объекта",
        len(targets),
    ) % {"count": len(targets)}


def restore_summary(results: Sequence[RestoreResult]) -> str:
    """One-line result for the status bar after a restore."""
    if not results:
        return _("Нечего восстанавливать")

    restored = sum(1 for result in results if result.restored)
    if len(results) == 1:
        result = results[0]
        name = display_path(result.target.name)
        if result.outcome is RestoreOutcome.RESTORED:
            return _("Восстановлено: %(name)s") % {"name": name}
        if result.outcome is RestoreOutcome.EXISTS:
            return _("Уже существует: %(name)s") % {"name": name}
        if result.outcome is RestoreOutcome.INVALID_ORIGIN:
            return _("Некорректный исходный путь: %(name)s") % {"name": name}
        return _("Не удалось восстановить: %(name)s") % {"name": name}

    if restored == len(results):
        return _("Восстановлено: %(count)d") % {"count": restored}
    if restored:
        return _("Восстановлено: %(done)d из %(total)d") % {
            "done": restored,
            "total": len(results),
        }
    return _("Не удалось восстановить: %(count)d") % {"count": len(results)}


def restore_target(target: RestoreTarget) -> RestoreResult:
    """Move one trashed item to its original path."""
    origin = original_path(target.origin)
    if origin is None:
        return RestoreResult(
            target,
            RestoreOutcome.INVALID_ORIGIN,
            "the original path is missing or not absolute",
        )

    try:
        source = Gio.File.new_for_uri(target.uri)
        destination = Gio.File.new_for_path(str(origin))
        if _entry_exists(destination):
            return RestoreResult(
                target,
                RestoreOutcome.EXISTS,
                "the original path already exists",
            )
        if not _ensure_parent(destination):
            return RestoreResult(
                target,
                RestoreOutcome.FAILED,
                "cannot create the original parent directory",
            )
        source.move(
            destination,
            Gio.FileCopyFlags.NOFOLLOW_SYMLINKS,
            None,
            None,
        )
    except GLib.Error as exc:
        if _is_exists(exc):
            return RestoreResult(target, RestoreOutcome.EXISTS, exc.message)
        return RestoreResult(target, RestoreOutcome.FAILED, exc.message)

    return RestoreResult(target, RestoreOutcome.RESTORED)


def _entry_exists(path: Gio.File) -> bool:
    """Whether the path itself exists, without following a final symlink.

    ``query_exists`` follows symlinks, so a broken symlink at the original
    path would look absent and ``move`` could replace it. The restore contract
    is "never overwrite", so the entry itself is what matters.
    """
    try:
        path.query_info(
            Gio.FILE_ATTRIBUTE_STANDARD_TYPE,
            Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS,
            None,
        )
    except GLib.Error as exc:
        if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_FOUND):
            return False
        raise
    return True


def _ensure_parent(destination: Gio.File) -> bool:
    parent = destination.get_parent()
    if parent is None:
        return False
    try:
        if parent.query_exists(None):
            return True
        parent.make_directory_with_parents(None)
    except GLib.Error as exc:
        if _is_exists(exc) and parent.query_exists(None):
            return True
        _LOG.warning(
            "cannot create restore parent %r: %r",
            parent.get_path(),
            exc.message,
        )
        return False
    return True


def _is_exists(exc: GLib.Error) -> bool:
    return exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.EXISTS)
