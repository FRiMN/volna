"""Modal dialog that collects a name for a new file or directory.

The dialog only collects the name: ``on_submit`` creates the object and
returns an error message to keep the dialog open, so validation and the
filesystem call stay in :mod:`volna.files.create` and the window.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from ..dialogs import dialog_button, dialog_card, escape_cancels  # noqa: E402
from ..size import px  # noqa: E402
from .create import CreateKind  # noqa: E402


class CreateDialog:
    """Collect one name for an empty file or an empty directory."""

    def __init__(self, parent: Gtk.Window) -> None:
        self._on_submit: Callable[[str], str | None] | None = None
        self._destroyed = False
        self._root, card = dialog_card(parent)
        self._card = card

        self._title = Gtk.Label()
        self._title.set_halign(Gtk.Align.START)
        self._title.add_css_class("volna-preset-dialog-title")
        card.append(self._title)

        self._caption = Gtk.Label()
        self._caption.set_halign(Gtk.Align.START)
        self._caption.add_css_class("volna-preset-dialog-label")
        card.append(self._caption)

        self._entry = Gtk.Entry()
        self._entry.add_css_class("volna-preset-dialog-entry")
        self._entry.connect("activate", lambda _entry: self._confirm())
        escape_cancels(self._entry, self.cancel)
        card.append(self._entry)

        self._hint = Gtk.Label()
        self._hint.set_halign(Gtk.Align.START)
        self._hint.set_wrap(True)
        self._hint.add_css_class("volna-preset-hint")
        self._hint.add_css_class("is-warning")
        self._hint.set_visible(False)
        card.append(self._hint)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        buttons.set_halign(Gtk.Align.END)
        cancel = dialog_button(_("Отмена"), "is-cancel")
        cancel.connect("clicked", lambda _button: self.cancel())
        self._submit_button = dialog_button(_("Создать"), "is-primary")
        self._submit_button.connect("clicked", lambda _button: self._confirm())
        buttons.append(cancel)
        buttons.append(self._submit_button)
        card.append(buttons)

        escape_cancels(card, self.cancel)
        escape_cancels(self._root, self.cancel)

    @property
    def widget(self) -> Gtk.Widget:
        """The card; tests and the window walk it, never the window node."""
        return self._card

    @property
    def is_open(self) -> bool:
        return bool(self._root.get_visible())

    def open(self, kind: CreateKind, on_submit: Callable[[str], str | None]) -> None:
        self._on_submit = on_submit
        if kind is CreateKind.FILE:
            title, caption, default = _("Создать файл"), _("Имя файла"), _("Новый файл")
        else:
            title, caption, default = (
                _("Создать папку"),
                _("Имя папки"),
                _("Новая папка"),
            )

        self._title.set_text(title)
        self._caption.set_text(caption)
        self._entry.update_property([Gtk.AccessibleProperty.LABEL], [caption])
        self._entry.set_text(default)
        self._hint.set_visible(False)
        self._root.set_default_widget(self._submit_button)
        self._root.present()
        GLib.idle_add(self._focus_entry)

    def _focus_entry(self) -> bool:
        self._entry.grab_focus()
        self._entry.select_region(0, -1)
        return False

    def _confirm(self) -> None:
        callback = self._on_submit
        if callback is None:
            return

        error = callback(self._entry.get_text())
        if error is not None:
            self._hint.set_text(error)
            self._hint.set_visible(True)
            self._entry.grab_focus()
            return

        self.close()

    def close(self) -> None:
        if not self._root.get_visible():
            return

        self._on_submit = None
        self._root.set_visible(False)

    def destroy(self) -> None:
        """Release the dialog window with the window that owns it."""
        self._on_submit = None
        if self._destroyed:
            return

        self._destroyed = True
        self._root.destroy()

    def cancel(self) -> None:
        self.close()
