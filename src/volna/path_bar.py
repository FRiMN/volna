"""The path field: location label, editing and copy menu.

The bar shows the active tab's location, switches to an entry for a typed path
(``trash:`` included) and copies the active path from its context menu. It
owns the editing state and the context menu; what a typed path means and where
it leads stay in the window behind :class:`PathHost`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .glyph import icon  # noqa: E402
from .size import px  # noqa: E402
from .widgets import hbox, icon_stub, label, make_clickable, vbox  # noqa: E402


class PathHost(Protocol):
    """What the path field needs from the window that owns it."""

    def current_label(self) -> str | None:
        """What the field shows for the active tab; ``None`` when there is none."""
        ...

    def parse_path(self, text: str) -> Path | None:
        """Turn typed text into a directory; ``None`` when it is not one."""
        ...

    def navigate(self, path: Path) -> None:
        """Open a path in the active tab."""
        ...

    def copy_path(self) -> None:
        """Copy the active path and tell the user; the menu is one row."""
        ...

    def note(self, text: str) -> None:
        """Show a short status-bar note."""
        ...


class _PathMenu(Gtk.Popover):
    """The path field's context menu shell: a bordered box of menu rows."""

    def __init__(self) -> None:
        super().__init__()
        self.add_css_class("volna-menu")
        self.set_has_arrow(False)

        self._items = vbox(px(2))
        self._items.add_css_class("volna-menu-box")
        self.set_child(self._items)

    def add(self, item: Gtk.Widget) -> None:
        self._items.append(item)

    def visible(self) -> bool:
        return self.get_visible()


class PathContextMenu(_PathMenu):
    """The path field's right-click menu: copy the current path.

    Anchored to the location widget; the single row copies the active tab's
    path, not the ellipsized label.
    """

    def __init__(
        self,
        anchor: Gtk.Widget,
        *,
        on_copy: Callable[[], None],
    ) -> None:
        super().__init__()
        self.set_parent(anchor)
        self._on_copy = on_copy

        self.add(self._row())

    def _row(self) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.set_tooltip_text(_("Скопировать текущий путь"))

        row = hbox(px(8))
        row.append(label(_("Копировать путь"), "volna-menu-label"))
        button.set_child(row)
        button.connect("clicked", lambda *_args: self._on_row_clicked())
        return button

    def _on_row_clicked(self) -> None:
        self.popdown()
        self._on_copy()

    def popup_at(self, x: float, y: float) -> None:
        # Point the menu at the press: a popover anchored to a widget floats
        # near that widget, so aim it at the exact cursor rather than the anchor.
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self.set_pointing_to(rect)
        self.popup()


class PathBar(Gtk.Box):
    """The toolbar's path field, in display and edit mode."""

    def __init__(self, host: PathHost) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._host = host
        self.add_css_class("volna-path")
        self.set_hexpand(True)
        self.set_size_request(-1, px(28))
        self.set_valign(Gtk.Align.CENTER)

        display = hbox(0)
        display.set_hexpand(True)

        location = hbox(px(6))
        location.add_css_class("volna-path-location")
        location.set_hexpand(True)
        location.append(icon("folder", px(16)))
        self.label = label(str(Path.home()), "volna-path-label", ellipsize=True)
        self.label.set_hexpand(True)
        location.append(self.label)
        self.location = location
        self.context_menu = PathContextMenu(location, on_copy=host.copy_path)
        context_gesture = Gtk.GestureClick()
        context_gesture.set_button(3)
        context_gesture.connect("pressed", self._on_right_click)
        location.add_controller(context_gesture)
        display.append(location)

        self.edit_button = icon_stub("pencil", tooltip=_("Изменить путь"))
        make_clickable(self.edit_button, self.start_edit)
        display.append(self.edit_button)

        self.entry = Gtk.Entry()
        self.entry.add_css_class("volna-path-entry")
        self.entry.set_hexpand(True)
        self.entry.set_tooltip_text(_("Введите путь и нажмите Enter"))
        self.entry.connect("activate", self._commit)
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.entry.add_controller(key_controller)
        focus_controller = Gtk.EventControllerFocus()
        focus_controller.connect("leave", self._on_focus_leave)
        self.entry.add_controller(focus_controller)

        self.stack = Gtk.Stack()
        self.stack.set_hexpand(True)
        self.stack.add_named(display, "display")
        self.stack.add_named(self.entry, "edit")
        self.append(self.stack)

    @property
    def is_editing(self) -> bool:
        return self.stack.get_visible_child_name() == "edit"

    def show_location(self, text: str) -> None:
        """Show ``text`` in display mode and clear a previous invalid mark."""
        if self.is_editing:
            self.cancel_edit()
        self.set_invalid(False)
        self.label.set_text(text)

    def start_edit(self) -> None:
        label_text = self._host.current_label()
        if label_text is None:
            return

        self.set_invalid(False)
        self.entry.set_text(label_text)
        self.stack.set_visible_child_name("edit")
        if self.get_visible():
            GLib.idle_add(self._focus_entry)

    def cancel_edit(self) -> None:
        self.stack.set_visible_child_name("display")
        label_text = self._host.current_label()
        if label_text is not None:
            self.label.set_text(label_text)

    def set_invalid(self, invalid: bool) -> None:
        if invalid:
            self.add_css_class("is-invalid")
        else:
            self.remove_css_class("is-invalid")

    def _on_right_click(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
    ) -> None:
        del n_press
        # Claim the press: Gtk.WindowHandle would otherwise turn it into the
        # titlebar menu (#20) — the path field is a header control.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

        self.context_menu.popup_at(x, y)

    def _focus_entry(self) -> bool:
        self.entry.grab_focus()
        self.entry.select_region(0, -1)
        return False

    def _on_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        _state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.cancel_edit()
            return True
        return False

    def _on_focus_leave(self, *_args: object) -> None:
        if self.is_editing:
            self.cancel_edit()

    def _commit(self, entry: Gtk.Entry) -> None:
        # Leave edit mode even if parsing raises: an exception must not strand
        # the path field in a half-open state with the pasted text still active.
        try:
            path = self._host.parse_path(entry.get_text())
        finally:
            self.cancel_edit()
        if path is None:
            self.set_invalid(True)
            self._host.note(_("Путь недоступен"))
            return
        self._host.navigate(path)
