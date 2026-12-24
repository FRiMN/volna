"""The modeless window that renames one listing entry.

It is a window, not a modal dialog and not an editor inside the row: a modal
dialog stops the main window until the name is typed, and a row editor would
need its own life in three recycled views, breaking on scroll and on a mode
change. The window survives a navigation and keeps the target it took when it
opened (design/decisions/files/rename.md).

Focus loss does nothing: neither a cancel nor a commit. The window has its own
waiting state while the background rename runs, and an error keeps the typed
name so it can be corrected instead of retyped.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from ..dialogs import dialog_button, dialog_card, escape_cancels  # noqa: E402
from .rename import base_name_length  # noqa: E402

BUSY_TEXT = _("Переименование…")


class RenameWindow:
    """One modeless rename window per main window."""

    def __init__(self, parent: Gtk.Window) -> None:
        self._on_confirm: Callable[[str], None] | None = None
        self._busy = False
        # Decorated like the settings window: a modeless window must be
        # movable, and the title bar is what the desktop uses as its handle.
        self._root, card = dialog_card(parent, modal=False, decorated=True)
        self._root.add_css_class("volna-rename-window")
        self._root.set_title(_("Переименовать"))
        # The title bar's close button hides the window: a destroyed one would
        # paint black when presented again, and the renamed object may still be
        # waiting for an answer (R-RECOVER, like the settings window).
        self._root.set_hide_on_close(True)

        caption = Gtk.Label(label=_("Новое имя"))
        caption.set_halign(Gtk.Align.START)
        caption.add_css_class("volna-preset-dialog-label")
        card.append(caption)

        self._entry = Gtk.Entry()
        self._entry.add_css_class("volna-preset-dialog-entry")
        self._entry.connect("activate", lambda _entry: self._confirm())
        escape_cancels(self._entry, self.cancel)
        card.append(self._entry)

        self._note = Gtk.Label()
        self._note.set_halign(Gtk.Align.START)
        self._note.set_wrap(True)
        self._note.set_xalign(0)
        self._note.add_css_class("volna-preset-dialog-text")
        self._note.set_visible(False)
        card.append(self._note)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        self._cancel_button = dialog_button(_("Отмена"), "is-cancel")
        self._cancel_button.connect("clicked", lambda _button: self.cancel())
        self._confirm_button = dialog_button(_("Переименовать"), "is-primary")
        self._confirm_button.connect("clicked", lambda _button: self._confirm())
        buttons.append(self._cancel_button)
        buttons.append(self._confirm_button)
        card.append(buttons)

        escape_cancels(card, self.cancel)
        escape_cancels(self._root, self.cancel)
        self._root.set_default_widget(self._confirm_button)

    # -- public surface ---------------------------------------------------

    @property
    def widget(self) -> Gtk.Widget:
        """The card; tests and the window walk it, never the window node."""
        return self._root.get_child()

    @property
    def is_open(self) -> bool:
        return self._root.get_visible()

    @property
    def is_busy(self) -> bool:
        return self._busy

    @property
    def text(self) -> str:
        return self._entry.get_text()

    @property
    def note(self) -> str:
        return self._note.get_text()

    def open(
        self,
        *,
        name: str,
        is_dir: bool,
        on_confirm: Callable[[str], None],
    ) -> None:
        """Show the window for ``name``; ``on_confirm`` gets the typed text."""
        self._on_confirm = on_confirm
        self._set_busy(False)
        self._entry.set_text(name)
        self._root.set_default_widget(self._confirm_button)
        self._root.present()
        # A mapped window is required before focus can land in the entry; the
        # selection covers the stem so typing replaces the name's core and
        # leaves a file's extension alone.
        length = base_name_length(name, is_dir)
        GLib.idle_add(lambda: self._select_name(length) and False)

    def present(self) -> None:
        """Raise an open window without changing its target or typed text."""
        self._root.present()

    def show_error(self, text: str) -> None:
        """The rename did not happen: show why and keep the typed name."""
        self._set_busy(False)
        self._show_note(text, warning=True)
        self._entry.grab_focus()

    def show_busy(self) -> None:
        """The rename is running: the name can no longer change."""
        self._set_busy(True)
        self._show_note(BUSY_TEXT, warning=False)

    def close(self) -> None:
        if not self._root.get_visible():
            return

        self._on_confirm = None
        self._set_busy(False)
        self._root.set_visible(False)

    def cancel(self) -> None:
        """Esc and «Отмена»: no write, no error, nothing to clean up."""
        if self._busy:
            # The rename is already on its way to the filesystem; closing the
            # window now would hide its outcome, not stop it.
            return

        self.close()

    # -- internals --------------------------------------------------------

    def _confirm(self) -> None:
        callback = self._on_confirm
        if self._busy or callback is None:
            return

        callback(self._entry.get_text())

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._entry.set_sensitive(not busy)
        self._cancel_button.set_sensitive(not busy)
        self._confirm_button.set_sensitive(not busy)

    def _show_note(self, text: str, *, warning: bool) -> None:
        self._note.set_text(text)
        self._note.remove_css_class("is-warning")
        if warning:
            self._note.add_css_class("is-warning")
        self._note.set_visible(bool(text))

    def _select_name(self, length: int) -> bool:
        self._entry.grab_focus()
        self._entry.select_region(0, length)
        return False
