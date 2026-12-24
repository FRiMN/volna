"""Shared chrome for the app's small modal windows.

The presets and the trash confirmation use the same card, buttons and Esc
handling; the CSS class names still carry the ``preset`` prefix because the
stylesheet predates the second dialog family. Keeping the helpers here means a
dialog does not have to import another dialog module to look like the rest of
the app.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402


def dialog_button(text: str, css: str) -> Gtk.Button:
    button = Gtk.Button(label=text)
    button.add_css_class("volna-preset-dialog-button")
    button.add_css_class(css)
    return button


def dialog_card(
    parent: Gtk.Window,
    *,
    modal: bool = True,
    decorated: bool = False,
) -> tuple[Gtk.Window, Gtk.Box]:
    """The dialog's own window and the card filling it.

    ``modal=False`` is the rename window: it stays above the main window but
    does not stop it, because the user must be able to keep working while the
    name is typed and the rename runs. ``decorated=True`` gives that same
    window a title bar, so it can be moved out of the way; a confirmation does
    not need one and keeps the borderless card look
    (design/decisions/files/rename.md).
    """
    window = Gtk.Window()
    window.set_transient_for(parent)
    window.set_modal(modal)
    window.set_decorated(decorated)
    window.set_resizable(False)
    window.set_destroy_with_parent(True)
    window.add_css_class("volna-preset-dialog-window")
    window.set_visible(False)

    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    card.add_css_class("volna-preset-dialog")
    window.set_child(card)
    return window, card


def escape_cancels(widget: Gtk.Widget, on_cancel: Callable[[], None]) -> None:
    keys = Gtk.EventControllerKey()

    def pressed(
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        _state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            on_cancel()
            return True
        return False

    keys.connect("key-pressed", pressed)
    widget.add_controller(keys)


class ConfirmDialog:
    """Shared card, buttons and Esc handling for the app's confirmations.

    Subclasses own the copy and call :meth:`_open`; the class owns the
    lifecycle, so a dialog never stays open after its action ran and never
    runs twice.
    """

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
        self._cancel_button = dialog_button(_("Отмена"), "is-cancel")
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
