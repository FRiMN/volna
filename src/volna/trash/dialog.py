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

from ..dialogs import dialog_button, dialog_card, escape_cancels  # noqa: E402
from .restore import display_path  # noqa: E402

_EMPHASIS = '<span foreground="#dfe1e5" weight="600">{}</span>'
_PATH = '<span foreground="#dfe1e5" weight="600" font_family="monospace">{}</span>'


def _value(value: str, *, path: bool = False) -> str:
    """Markup for a count or a path, with the value escaped first."""
    escaped = GLib.markup_escape_text(value)
    return (_PATH if path else _EMPHASIS).format(escaped)


class _ConfirmDialog:
    """Shared card, buttons and Esc handling for the trash confirmations."""

    def __init__(
        self,
        parent: Gtk.Window,
        *,
        confirm_label: str,
        confirm_class: str,
    ) -> None:
        self._on_confirm: Callable[[], None] | None = None
        self._root, card = dialog_card(parent)

        self._title = Gtk.Label()
        self._title.set_halign(Gtk.Align.START)
        self._title.set_wrap(True)
        self._title.add_css_class("volna-preset-dialog-title")
        card.append(self._title)

        self._text = Gtk.Label()
        self._text.set_halign(Gtk.Align.START)
        self._text.set_wrap(True)
        self._text.set_xalign(0)
        self._text.add_css_class("volna-preset-dialog-text")
        card.append(self._text)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        self._cancel_button = dialog_button("Отмена", "is-cancel")
        self._cancel_button.connect("clicked", lambda _button: self.cancel())
        self._confirm_button = dialog_button(confirm_label, confirm_class)
        self._confirm_button.connect("clicked", lambda _button: self._confirm())
        buttons.append(self._cancel_button)
        buttons.append(self._confirm_button)
        card.append(buttons)

        escape_cancels(card, self.cancel)
        escape_cancels(self._root, self.cancel)

    @property
    def widget(self) -> Gtk.Widget:
        """The card; tests and the window walk it, never the window node."""
        return self._root.get_child()

    @property
    def is_open(self) -> bool:
        return self._root.get_visible()

    def _open(
        self,
        *,
        title: str,
        text: str,
        confirm_label: str,
        enabled: bool,
        on_confirm: Callable[[], None],
        focus_confirm: bool = True,
        default_confirm: bool = True,
    ) -> None:
        self._on_confirm = on_confirm
        self._title.set_text(title)
        self._text.set_markup(text)
        self._confirm_button.set_label(confirm_label)
        self._confirm_button.set_sensitive(enabled)
        # Enter follows the default widget, and an explicit focus can differ.
        # The destructive dialog keeps «Отмена» as both the safe default and
        # the focus: deleting data needs a deliberate click or Tab to confirm.
        default = (
            self._confirm_button if enabled and default_confirm else self._cancel_button
        )
        self._root.set_default_widget(default)
        self._root.present()
        focus = (
            self._confirm_button if enabled and focus_confirm else self._cancel_button
        )
        GLib.idle_add(lambda: focus.grab_focus() and False)

    def close(self) -> None:
        if not self._root.get_visible():
            return

        self._on_confirm = None
        self._root.set_visible(False)

    def cancel(self) -> None:
        self.close()

    def _confirm(self) -> None:
        callback = self._on_confirm
        self._on_confirm = None
        self.close()
        if callback is not None:
            callback()


class RestoreDialog(_ConfirmDialog):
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


class EmptyTrashDialog(_ConfirmDialog):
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
