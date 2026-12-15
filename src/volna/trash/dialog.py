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
            confirm_label="Восстановить",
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
        title = "Восстановить папку?" if is_dir else "Восстановить файл?"
        kind = "Папка" if is_dir else "Файл"

        if origin is None:
            text = (
                "Исходный путь неизвестен или некорректен. Восстановить объект нельзя."
            )
        else:
            escaped_name = GLib.markup_escape_text(display_path(name))
            path = _value(display_path(origin), path=True)
            text = (
                f"{kind} «{escaped_name}» вернётся в:\n"
                f"{path}\n\n"
                "Существующий объект не будет перезаписан."
            )

        self._open(
            title=title,
            text=text,
            confirm_label="Восстановить",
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
        text = (
            f"Будет восстановлено объектов: {_value(str(count))}.\n"
            "Существующие объекты не будут перезаписаны."
        )
        if invalid:
            text += (
                f"\nБез корректного исходного пути: {_value(str(invalid))} — "
                "они останутся в корзине."
            )

        self._open(
            title="Восстановить объекты?",
            text=text,
            confirm_label="Восстановить",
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
        text = (
            f"Будет восстановлено объектов: {_value(str(count))}.\n"
            "Существующие объекты не будут перезаписаны."
        )
        if hidden:
            text += f"\nВ том числе скрытых: {_value(str(hidden))}."
        if invalid:
            text += (
                f"\nБез корректного исходного пути: {_value(str(invalid))} — "
                "они останутся в корзине."
            )

        self._open(
            title="Восстановить всё?",
            text=text,
            confirm_label="Восстановить всё",
            enabled=count > invalid,
            on_confirm=on_confirm,
        )


class EmptyTrashDialog(ConfirmDialog):
    """The irreversible confirmation for emptying the whole trash."""

    def __init__(self, parent: Gtk.Window) -> None:
        super().__init__(
            parent,
            confirm_label="Очистить корзину",
            confirm_class="is-danger",
        )

    def open(self, *, on_confirm: Callable[[], None]) -> None:
        """Confirm permanent deletion of every trashed object."""
        self._open(
            title="Очистить корзину?",
            text=(
                "Все объекты из корзины будут удалены безвозвратно.\n"
                "Это действие нельзя отменить."
            ),
            confirm_label="Очистить корзину",
            enabled=True,
            on_confirm=on_confirm,
            focus_confirm=False,
            default_confirm=False,
        )
