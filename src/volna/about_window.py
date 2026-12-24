"""The «О программе» modal window.

Like the other dialogs it is its own small modal window rather than an
overlay: only its card repaints on open and close, and its look comes from
the same card stylesheet as the confirmations and preset dialogs.
"""

from __future__ import annotations

from pathlib import Path

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .app_info import (  # noqa: E402
    APP_COPYRIGHT,
    APP_DESCRIPTION,
    APP_ID,
    APP_LICENSE,
    APP_NAME,
    APP_WEBSITE,
    APP_WEBSITE_LABEL,
    app_version,
)
from .dialogs import dialog_button, dialog_card, escape_cancels  # noqa: E402
from .glyph import icon  # noqa: E402
from .size import px  # noqa: E402

_APP_ICON = (
    Path(__file__).resolve().parent
    / "icons"
    / "hicolor"
    / "128x128"
    / "apps"
    / f"{APP_ID}.png"
)


class AboutWindow:
    """One modal «О программе» card attached to the main window."""

    def __init__(self, parent: Gtk.Window, *, version: str | None = None) -> None:
        self._version = version or app_version()
        self._root, card = dialog_card(parent)
        card.add_css_class("volna-about")
        card.set_spacing(px(8))

        heading = Gtk.Label(label=_("О программе"))
        heading.set_halign(Gtk.Align.START)
        heading.add_css_class("volna-about-title")
        card.append(heading)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(12))
        app_icon = Gtk.Image.new_from_file(str(_APP_ICON))
        app_icon.add_css_class("volna-about-icon")
        app_icon.set_pixel_size(px(64))
        header.append(app_icon)

        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        names.set_valign(Gtk.Align.CENTER)
        name = Gtk.Label(label=APP_NAME)
        name.set_halign(Gtk.Align.START)
        name.add_css_class("volna-about-name")
        names.append(name)

        version_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        version_row.set_halign(Gtk.Align.START)
        version_label = Gtk.Label(
            label=_("Версия %(version)s") % {"version": self._version}
        )
        version_label.set_halign(Gtk.Align.START)
        version_label.add_css_class("volna-about-version")
        version_row.append(version_label)

        self._copy_button = Gtk.Button()
        self._copy_button.add_css_class("volna-about-copy")
        self._copy_button.set_valign(Gtk.Align.CENTER)
        self._copy_button.set_child(icon("copy", px(16)))
        copy_hint = _("Скопировать версию %(version)s") % {"version": self._version}
        self._copy_button.set_tooltip_text(copy_hint)
        self._copy_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [copy_hint],
        )
        self._copy_button.connect("clicked", lambda _button: self._copy_version())
        version_row.append(self._copy_button)

        names.append(version_row)
        header.append(names)
        card.append(header)

        description = Gtk.Label(label=APP_DESCRIPTION)
        description.set_halign(Gtk.Align.START)
        description.set_wrap(True)
        description.set_xalign(0)
        description.add_css_class("volna-about-description")
        card.append(description)

        link = Gtk.LinkButton(label="")
        link.set_uri(APP_WEBSITE)
        link.set_label(APP_WEBSITE_LABEL)
        link.set_halign(Gtk.Align.START)
        link.add_css_class("volna-about-link")
        card.append(link)

        license_label = Gtk.Label(
            label=_("Лицензия %(license)s · %(copyright)s")
            % {"license": APP_LICENSE, "copyright": APP_COPYRIGHT}
        )
        license_label.set_halign(Gtk.Align.START)
        license_label.add_css_class("volna-about-license")
        card.append(license_label)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        buttons.set_halign(Gtk.Align.END)
        buttons.set_margin_top(px(4))
        self._close_button = dialog_button(_("Закрыть"), "is-primary")
        self._close_button.add_css_class("volna-about-close")
        self._close_button.connect("clicked", lambda _button: self.close())
        buttons.append(self._close_button)
        card.append(buttons)

        escape_cancels(card, self.close)
        escape_cancels(self._root, self.close)
        self._root.set_default_widget(self._close_button)

    @property
    def widget(self) -> Gtk.Widget:
        """The card; tests and the window walk it, never the window node."""
        return self._root.get_child()

    @property
    def is_open(self) -> bool:
        return bool(self._root.get_visible())

    def open(self) -> None:
        """Show the window and hand focus to the close button."""
        self._root.set_default_widget(self._close_button)
        self._root.present()
        GLib.idle_add(self._focus_close)

    def _copy_version(self) -> None:
        display = self._root.get_display() or Gdk.Display.get_default()
        if display is None:
            return
        display.get_clipboard().set(self._version)

    def _focus_close(self) -> bool:
        self._close_button.grab_focus()
        return False

    def close(self) -> None:
        if not self._root.get_visible():
            return
        self._root.set_visible(False)
