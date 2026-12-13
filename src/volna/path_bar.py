"""The path field: location label, known-locations dropdown, editing and menu.

The bar shows the active tab's location, offers a chevron list of known paths,
switches to an entry for a typed path (``trash:`` included) and copies the
active path from its context menu. It owns the editing state and both
popovers; what a typed path means, which locations are offered and where a
chosen path leads stay in the window behind :class:`PathHost`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .glyph import icon  # noqa: E402
from .size import px  # noqa: E402
from .widgets import hbox, icon_stub, label, make_clickable, vbox  # noqa: E402


class PathHost(Protocol):
    """What the path field needs from the window that owns it."""

    def known_paths(self) -> Sequence[Path]:
        """The locations the dropdown offers, in order."""
        ...

    def current_path(self) -> Path | None:
        """The active tab's path, used to mark the current row."""
        ...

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
    """The path field's popover shell: a bordered box of menu rows.

    Shared by the left-click navigation dropdown and the right-click context
    menu; each subclass fills the box with its own rows.
    """

    def __init__(self) -> None:
        super().__init__()
        self.add_css_class("volna-menu")
        self.set_has_arrow(False)

        self._items = vbox(px(2))
        self._items.add_css_class("volna-menu-box")
        self.set_child(self._items)

    def _clear(self) -> None:
        child = self._items.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._items.remove(child)
            child = following

    def add(self, item: Gtk.Widget) -> None:
        self._items.append(item)

    @property
    def items(self) -> Gtk.Box:
        return self._items

    def visible(self) -> bool:
        return self.get_visible()


class PathNavMenu(_PathMenu):
    """The path field's left-click dropdown: a list of known locations.

    Owns the chevron trigger; fills the popover on open and navigates the
    active tab when a row is chosen.
    """

    def __init__(
        self,
        *,
        known_paths: Callable[[], Sequence[Path]],
        current_path: Callable[[], Path | None],
        on_select: Callable[[Path], None],
    ) -> None:
        super().__init__()
        self._known_paths = known_paths
        self._current_path = current_path
        self._on_select = on_select

        self._button = Gtk.MenuButton()
        self._button.add_css_class("volna-path-menu")
        self._button.set_valign(Gtk.Align.CENTER)
        self._button.set_tooltip_text("Перейти к пути")
        self._button.set_child(icon("down", px(16), dim=True))
        self._button.set_popover(self)
        self.connect("show", lambda *_args: self.fill())

    @property
    def button(self) -> Gtk.MenuButton:
        return self._button

    def fill(self) -> None:
        self._clear()
        current = self._current_path()
        for path in self._known_paths():
            self.add(self._row(path, path == current))

    def _row(self, path: Path, is_current: bool) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.add_css_class("volna-path-item")
        button.set_tooltip_text(str(path))
        if is_current:
            button.add_css_class("is-current")

        row = hbox(px(8))
        check_slot = Gtk.Box()
        check_slot.set_size_request(px(16), px(16))
        if is_current:
            check_slot.append(icon("check", px(16)))
        row.append(check_slot)
        path_label = label(str(path), "volna-menu-label", ellipsize=True)
        path_label.set_hexpand(True)
        path_label.set_max_width_chars(48)
        row.append(path_label)
        button.set_child(row)
        button.connect(
            "clicked", lambda _button, target=path: self._on_row_clicked(target)
        )
        return button

    def _on_row_clicked(self, path: Path) -> None:
        self.close()
        self._on_select(path)

    def open(self) -> None:
        self._button.set_active(True)

    def close(self) -> None:
        if self._button.get_active():
            self._button.set_active(False)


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
        button.set_tooltip_text("Скопировать текущий путь")

        row = hbox(px(8))
        row.append(label("Копировать путь", "volna-menu-label"))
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
        location.add_css_class("volna-path-btn")
        location.set_hexpand(True)
        location.set_tooltip_text("Перейти к пути")
        location.append(icon("folder", px(16)))
        self.label = label(str(Path.home()), "volna-path-label", ellipsize=True)
        self.label.set_hexpand(True)
        location.append(self.label)
        self.location = location
        self.nav_menu = PathNavMenu(
            known_paths=host.known_paths,
            current_path=host.current_path,
            on_select=host.navigate,
        )
        self.context_menu = PathContextMenu(location, on_copy=host.copy_path)
        context_gesture = Gtk.GestureClick()
        context_gesture.set_button(3)
        context_gesture.connect("pressed", self._on_right_click)
        location.add_controller(context_gesture)
        make_clickable(location, self.open_menu)
        display.append(location)
        display.append(self.nav_menu.button)

        self.edit_button = icon_stub("pencil", tooltip="Изменить путь")
        make_clickable(self.edit_button, self.start_edit)
        display.append(self.edit_button)

        self.entry = Gtk.Entry()
        self.entry.add_css_class("volna-path-entry")
        self.entry.set_hexpand(True)
        self.entry.set_tooltip_text("Введите путь и нажмите Enter")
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
        self.close_menu()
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

    def open_menu(self) -> None:
        self.set_invalid(False)
        self.nav_menu.open()

    def close_menu(self) -> None:
        self.nav_menu.close()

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
            self._host.note("Путь недоступен")
            return
        self._host.navigate(path)
