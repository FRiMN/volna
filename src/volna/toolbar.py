"""The window toolbar: main menu, navigation, path, settings, window controls.

The toolbar is window chrome and knows nothing about tabs: menu items are
action names, navigation is a callback, and the path field and the View
trigger are widgets the window built. It reports the stuck-press simulation
for the window controls itself, because it knows where they are.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .glyph import icon  # noqa: E402
from .size import px  # noqa: E402
from .widgets import (  # noqa: E402
    hbox,
    icon_button,
    icon_stub,
    label,
    make_clickable,
    nav_button,
    titlebar_free_space,
    vbox,
    vertical_separator,
)

TOOLBAR_HEIGHT = px(40)
WINDOW_BUTTON_WIDTH = px(40)


class ToolbarHost(Protocol):
    """What the toolbar needs from the window that owns it."""

    def go_back(self) -> None: ...

    def go_forward(self) -> None: ...

    def go_up(self) -> None: ...

    def open_settings(self) -> None: ...

    def minimize_window(self) -> None: ...

    def toggle_maximize(self) -> None: ...

    def close_window(self) -> None: ...


class Toolbar(Gtk.Box):
    """The single 40 px header band above the tabs."""

    def __init__(
        self,
        host: ToolbarHost,
        *,
        path: Gtk.Widget,
        view_trigger: Gtk.Widget,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        self._host = host
        self.add_css_class("volna-toolbar")
        # Gaps between the controls are the header's free space (issue #20).
        self.add_css_class("volna-titlebar-free")
        self.set_size_request(-1, TOOLBAR_HEIGHT)

        self.append(self._menu_button())

        self.append(titlebar_free_space(vertical_separator()))

        navigation = hbox(px(2))
        self.back = nav_button("back", _("Назад"), host.go_back)
        self.forward = nav_button("fwd", _("Вперёд"), host.go_forward)
        self.up = nav_button("up", _("В родительскую папку"), host.go_up)
        navigation.append(self.back)
        navigation.append(self.forward)
        navigation.append(self.up)
        self.append(navigation)
        self.append(titlebar_free_space(vertical_separator()))

        self.append(view_trigger)
        self.append(path)

        spacer = titlebar_free_space(Gtk.Box())
        spacer.set_size_request(px(8), -1)
        self.append(spacer)

        self.append(icon_button("gear", _("Настройки"), host.open_settings))
        self.append(titlebar_free_space(vertical_separator()))
        self.append(self._window_controls())

    def set_navigation(self, *, back: bool, forward: bool, up: bool) -> None:
        """Enable the history buttons for the active tab."""
        self.back.set_sensitive(back)
        self.forward.set_sensitive(forward)
        self.up.set_sensitive(up)

    def set_can_close(self, can_close: bool) -> None:
        self.close_menu_item.set_sensitive(can_close)

    def dispatch_stuck(self, x: int, y: int) -> bool:
        """Route a stuck press on the header to the control under it.

        A drag gesture that never released leaves the window without a grab;
        a press on the window controls has to act without waiting for a
        release GTK will never deliver. Returns ``False`` when the press is
        not on a control, so the caller can start a window move instead.
        """
        if y >= TOOLBAR_HEIGHT:
            return False

        controls_left = self.get_width() - 3 * WINDOW_BUTTON_WIDTH
        if x < controls_left:
            return False

        index = min(2, (x - controls_left) // WINDOW_BUTTON_WIDTH)
        actions: tuple[Callable[[], None], ...] = (
            self._host.minimize_window,
            self._host.toggle_maximize,
            self._host.close_window,
        )
        actions[index]()
        return True

    def _menu_button(self) -> Gtk.MenuButton:
        button = Gtk.MenuButton()
        button.add_css_class("volna-icon")
        button.add_css_class("volna-menu-button")
        button.set_size_request(px(32), px(32))
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text(_("Главное меню"))
        button.set_child(icon("menu", px(20)))
        self.menu_button = button
        self.menu_popover = self._main_menu()
        # A tooltip on the trigger would hang over the open menu: drop it while
        # the menu is shown and restore it on close.
        self.menu_popover.connect(
            "show", lambda *_args: self.menu_button.set_tooltip_text(None)
        )
        self.menu_popover.connect(
            "closed",
            lambda *_args: self.menu_button.set_tooltip_text(_("Главное меню")),
        )
        button.set_popover(self.menu_popover)
        return button

    def _main_menu(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)

        items = vbox(px(2))
        items.add_css_class("volna-menu-box")
        items.append(
            self._menu_item(_("Новая вкладка"), "win.new-tab", shortcut="Ctrl+T")
        )
        items.append(self._menu_item(_("Создать файл"), "win.create-file"))
        items.append(self._menu_item(_("Создать папку"), "win.create-folder"))
        items.append(self._menu_item(_("Вставить"), "win.paste"))
        items.append(
            self._menu_item(
                _("Добавить в закладки"), "win.bookmark-add", shortcut="Ctrl+B"
            )
        )
        items.append(self._menu_item(_("Обновить"), "win.reload", shortcut="Ctrl+R"))
        items.append(self._menu_separator())
        self.close_menu_item = self._menu_item(
            _("Закрыть вкладку"), "win.close-tab", shortcut="Ctrl+W"
        )
        items.append(self.close_menu_item)
        items.append(self._menu_separator())
        items.append(self._menu_item(_("О программе"), "win.about"))

        popover.set_child(items)
        return popover

    def _menu_item(
        self, text: str, action: str, *, shortcut: str | None = None
    ) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.set_action_name(action)
        button.connect("clicked", lambda *_args: self.menu_popover.popdown())

        row = hbox(px(8))
        row.append(label(text, "volna-menu-label"))
        if shortcut is not None:
            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            row.append(spacer)
            row.append(label(shortcut, "volna-menu-shortcut"))
        button.set_child(row)
        return button

    def _menu_separator(self) -> Gtk.Box:
        separator = Gtk.Box()
        separator.add_css_class("volna-menu-sep")
        separator.set_size_request(-1, 1)
        return separator

    def _window_controls(self) -> Gtk.Box:
        controls = hbox(0)

        minimize = icon_stub(
            "min",
            size=WINDOW_BUTTON_WIDTH,
            tooltip=_("Свернуть"),
            extra_class="volna-win",
        )
        make_clickable(minimize, self._host.minimize_window)
        controls.append(minimize)

        maximize = icon_stub(
            "max",
            size=WINDOW_BUTTON_WIDTH,
            tooltip=_("Развернуть на весь экран"),
            extra_class="volna-win",
        )
        make_clickable(maximize, self._host.toggle_maximize)
        controls.append(maximize)

        close = icon_stub(
            "close",
            size=WINDOW_BUTTON_WIDTH,
            tooltip=_("Закрыть"),
            extra_class="volna-win",
        )
        close.add_css_class("volna-win-close")
        make_clickable(close, self._host.close_window)
        controls.append(close)

        return controls
