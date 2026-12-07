"""Confirmation for restoring trash items.

The dialog only confirms; the window decides what to restore and runs it. It
uses the same small modal window as the preset dialogs (design/spec 04 §2.2)
and keeps «Отмена» reachable by Esc. The confirm button is disabled when no
target has a usable original path, so the dialog never promises an action it
cannot perform.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from .dialogs import dialog_button, dialog_card, escape_cancels  # noqa: E402


class RestoreDialog:
    """A confirmation with dynamic title, text and confirm label."""

    def __init__(self, parent: Gtk.Window) -> None:
        self._on_confirm: Callable[[], None] | None = None
        self._on_done: Callable[[], None] | None = None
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
        self._confirm_button = dialog_button("Восстановить", "is-primary")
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

    def open(
        self,
        *,
        title: str,
        text: str,
        confirm_label: str,
        enabled: bool,
        on_confirm: Callable[[], None],
        on_done: Callable[[], None] | None = None,
        markup: bool = False,
    ) -> None:
        self._on_confirm = on_confirm
        self._on_done = on_done
        self._title.set_text(title)
        if markup:
            self._text.set_markup(text)
        else:
            self._text.set_text(text)
        self._confirm_button.set_label(confirm_label)
        self._confirm_button.set_sensitive(enabled)
        self._root.set_default_widget(
            self._confirm_button if enabled else self._cancel_button
        )
        self._root.present()
        focus = self._confirm_button if enabled else self._cancel_button
        GLib.idle_add(lambda: focus.grab_focus() and False)

    def close(self) -> None:
        if not self._root.get_visible():
            return

        self._on_confirm = None
        done = self._on_done
        self._on_done = None
        if done is not None:
            done()
        self._root.set_visible(False)

    def cancel(self) -> None:
        self.close()

    def _confirm(self) -> None:
        callback = self._on_confirm
        self._on_confirm = None
        self.close()
        if callback is not None:
            callback()
