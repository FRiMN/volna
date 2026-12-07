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

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")

from gi.repository import Gdk, Gtk  # noqa: E402


def dialog_button(text: str, css: str) -> Gtk.Button:
    button = Gtk.Button(label=text)
    button.add_css_class("volna-preset-dialog-button")
    button.add_css_class(css)
    return button


def dialog_card(parent: Gtk.Window) -> tuple[Gtk.Window, Gtk.Box]:
    """The dialog's own window and the card filling it."""
    window = Gtk.Window()
    window.set_transient_for(parent)
    window.set_modal(True)
    window.set_decorated(False)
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
