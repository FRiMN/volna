"""Application settings window.

The toolbar gear opens this window for settings that live outside the per-view
settings in the «Вид» panel: theme, appearance, shortcuts. It is empty on
purpose — the window shell, its trigger and its size are the piece worth wiring
before the controls land, so the surface has a stable place to grow into.

Like the preset dialogs it is its own transient window rather than an overlay
inside the main one, so opening it never repaints the whole main window. But it
is modeless: application settings are meant to sit open while the user browses.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .size import px  # noqa: E402


class SettingsWindow(Gtk.Window):
    """A modeless window for application settings, transient over the main one."""

    def __init__(self, parent: Gtk.Window) -> None:
        super().__init__()
        self.set_transient_for(parent)
        self.set_modal(False)
        self.set_decorated(True)
        self.set_default_size(px(520), px(640))
        self.set_size_request(px(400), px(200))
        self.set_title("Настройки")
        self.add_css_class("volna-settings-window")
        self.set_visible(False)
        # A title-bar close button destroys a plain Gtk.Window (hide-on-close
        # defaults to false); presenting the destroyed object afterwards paints
        # it black. Hide instead, so the modeless window survives a close and
        # opens again on the next click of the gear.
        self.set_hide_on_close(True)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(16))
        content.add_css_class("volna-settings")
        self.set_child(content)

    def open(self) -> None:
        """Show the window and hand it focus."""
        self.set_visible(True)
        self.present()

    def close(self) -> None:
        """Hide the window without destroying it; it is rebuilt lazily."""
        self.set_visible(False)
