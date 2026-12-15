"""Confirmation for permanently deleting a listing entry.

The copy belongs to the dialog; the window decides what to do after the user
confirms. Permanent deletion is destructive, so the safe button is both the
default and the focused one, like «Очистить корзину».
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from ..dialogs import ConfirmDialog  # noqa: E402
from ..text import one_line  # noqa: E402


class FileDeleteDialog(ConfirmDialog):
    """The irreversible confirmation for one listing entry or a set."""

    def __init__(self, parent: Gtk.Window) -> None:
        super().__init__(
            parent,
            confirm_label="Удалить",
            confirm_class="is-danger",
        )

    def open_single(
        self,
        *,
        name: str,
        is_dir: bool,
        on_confirm: Callable[[], None],
    ) -> None:
        """Confirm deleting one file, or one directory and its contents."""
        escaped = GLib.markup_escape_text(one_line(name))
        if is_dir:
            title = "Удалить папку?"
            text = (
                f"Папка «{escaped}» и всё её содержимое будут удалены безвозвратно.\n"
                "Это действие нельзя отменить."
            )
        else:
            title = "Удалить файл?"
            text = (
                f"Файл «{escaped}» будет удалён безвозвратно.\n"
                "Это действие нельзя отменить."
            )

        self._open(
            title=title,
            text=text,
            confirm_label="Удалить",
            enabled=True,
            on_confirm=on_confirm,
            focus_confirm=False,
            default_confirm=False,
        )

    def open_set(self, *, count: int, on_confirm: Callable[[], None]) -> None:
        """Confirm deleting several entries and their contents for good."""
        text = (
            f"Будет удалено объектов: {count}.\n"
            "Папки будут удалены вместе с содержимым.\n"
            "Это действие нельзя отменить."
        )
        self._open(
            title="Удалить объекты?",
            text=text,
            confirm_label="Удалить",
            enabled=True,
            on_confirm=on_confirm,
            focus_confirm=False,
            default_confirm=False,
        )
