"""Application settings window.

The toolbar gear opens this modeless window for settings that live outside the
per-view settings in the «Вид» panel. Its first control is the colour theme:
the choice applies at once, without a separate «Применить», and is persisted
by the window (product/light-theme-switch.md).

Like the preset dialogs it is its own transient window rather than an overlay
inside the main one, so opening it never repaints the whole main window. But it
is modeless: application settings are meant to sit open while the user browses.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .display import Theme  # noqa: E402
from .size import px  # noqa: E402


class SettingsWindow(Gtk.Window):
    """A modeless window for application settings, transient over the main one."""

    def __init__(
        self,
        parent: Gtk.Window,
        *,
        theme: Theme = Theme.DARK,
        on_theme_change: Callable[[Theme], None] | None = None,
    ) -> None:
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

        self._theme = theme
        self._on_theme_change = on_theme_change
        self._theme_buttons: dict[Theme, Gtk.CheckButton] = {}

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(16))
        content.add_css_class("volna-settings")
        content.append(self._theme_section())
        self.set_child(content)

    def _theme_section(self) -> Gtk.Widget:
        """«Тема»: one radio row per theme, the whole window on light surfaces."""
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))

        heading = Gtk.Label(label="Тема")
        heading.set_halign(Gtk.Align.START)
        heading.add_css_class("volna-settings-title")
        section.append(heading)

        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        group: Gtk.CheckButton | None = None
        for theme in Theme:
            button = Gtk.CheckButton(label=theme.label)
            button.add_css_class("volna-radio")
            button.set_hexpand(True)
            if group is None:
                group = button
            else:
                button.set_group(group)
            button.set_active(theme is self._theme)
            button.connect("toggled", self._on_theme_toggled, theme)
            rows.append(button)
            self._theme_buttons[theme] = button

        section.append(rows)

        hint = Gtk.Label(label="Тема применяется сразу и запоминается.")
        hint.set_halign(Gtk.Align.START)
        hint.add_css_class("volna-settings-hint")
        section.append(hint)

        return section

    def _on_theme_toggled(self, button: Gtk.CheckButton, theme: Theme) -> None:
        if not button.get_active() or theme is self._theme:
            return

        self._theme = theme
        if self._on_theme_change is not None:
            self._on_theme_change(theme)

    def sync(self, theme: Theme) -> None:
        """Show ``theme`` in the radio group after an outside change."""
        if theme is self._theme:
            return

        self._theme = theme
        button = self._theme_buttons.get(theme)
        if button is not None:
            button.set_active(True)

    def open(self) -> None:
        """Show the window and hand it focus."""
        self.set_visible(True)
        self.present()

    def close(self) -> None:
        """Hide the window without destroying it; it is rebuilt lazily."""
        self.set_visible(False)
