"""Confirmation dialogs for the trash actions.

The dialogs own the copy: they turn one target, a whole restore batch or the
whole trash into the title, the text with primary counts/paths and the confirm
label. The window decides what to do and runs the operation.

They use the same small modal window as the preset dialogs (design/spec 04
§2.2) and keep «Отмена» reachable by Esc. The confirm button is disabled when
the action cannot be performed, so a dialog never promises work it cannot do.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from ..dialogs import ConfirmDialog  # noqa: E402
from .restore import display_path  # noqa: E402

_EMPHASIS = '<span foreground="#dfe1e5" weight="600">{}</span>'
_PATH = '<span foreground="#dfe1e5" weight="600" font_family="monospace">{}</span>'


def _value(value: str, *, path: bool = False) -> str:
    """Markup for a count or a path, with the value escaped first."""
    escaped = GLib.markup_escape_text(value)
    return (_PATH if path else _EMPHASIS).format(escaped)


class RestoreDialog(ConfirmDialog):
    """A confirmation with the copy for one object or for the whole trash."""

    def __init__(self, parent: Gtk.Window) -> None:
        super().__init__(
            parent,
            confirm_label=_("Restore"),
            confirm_class="is-primary",
        )

    def open_single(
        self,
        *,
        name: str,
        origin: str | None,
        is_dir: bool,
        on_confirm: Callable[[], None],
    ) -> None:
        """Confirm restoring one object to ``origin`` (``None`` = unusable)."""
        title = _("Restore folder?") if is_dir else _("Restore file?")
        kind = _("Folder") if is_dir else _("File")

        if origin is None:
            text = _(
                "The original path is unknown or invalid. The object cannot be restored."
            )
        else:
            escaped_name = GLib.markup_escape_text(display_path(name))
            path = _value(display_path(origin), path=True)
            text = _(
                "%(kind)s “%(name)s” will return to:\n%(path)s\n\nAn existing object will not be overwritten."
            ) % {"kind": kind, "name": escaped_name, "path": path}

        self._open(
            title=title,
            text=text,
            confirm_label=_("Restore"),
            enabled=origin is not None,
            on_confirm=on_confirm,
        )

    def open_set(
        self,
        *,
        count: int,
        invalid: int,
        on_confirm: Callable[[], None],
    ) -> None:
        """Confirm restoring the selected objects, not the whole trash."""
        text = _(
            "Objects to restore: %(count)s.\nExisting objects will not be overwritten."
        ) % {"count": _value(str(count))}
        if invalid:
            text += _(
                "\nWithout a valid original path: %(count)s — they will stay in the Trash."
            ) % {"count": _value(str(invalid))}

        self._open(
            title=_("Restore objects?"),
            text=text,
            confirm_label=_("Restore"),
            enabled=count > invalid,
            on_confirm=on_confirm,
        )

    def open_all(
        self,
        *,
        count: int,
        hidden: int,
        invalid: int,
        on_confirm: Callable[[], None],
    ) -> None:
        """Confirm restoring every item; ``invalid`` ones cannot be restored."""
        text = _(
            "Objects to restore: %(count)s.\nExisting objects will not be overwritten."
        ) % {"count": _value(str(count))}
        if hidden:
            text += _("\nIncluding hidden: %(count)s.") % {"count": _value(str(hidden))}
        if invalid:
            text += _(
                "\nWithout a valid original path: %(count)s — they will stay in the Trash."
            ) % {"count": _value(str(invalid))}

        self._open(
            title=_("Restore everything?"),
            text=text,
            confirm_label=_("Restore everything"),
            enabled=count > invalid,
            on_confirm=on_confirm,
        )


class EmptyTrashDialog(ConfirmDialog):
    """The irreversible confirmation for emptying the whole trash."""

    def __init__(self, parent: Gtk.Window) -> None:
        super().__init__(
            parent,
            confirm_label=_("Empty Trash"),
            confirm_class="is-danger",
        )

    def open(self, *, on_confirm: Callable[[], None]) -> None:
        """Confirm permanent deletion of every trashed object."""
        self._open(
            title=_("Empty Trash?"),
            text=(
                _(
                    "All objects in the Trash will be deleted permanently.\nThis action cannot be undone."
                )
            ),
            confirm_label=_("Empty Trash"),
            enabled=True,
            on_confirm=on_confirm,
            focus_confirm=False,
            default_confirm=False,
        )
