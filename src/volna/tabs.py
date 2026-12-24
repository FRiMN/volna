"""The tab strip: one header button per directory tab.

Each header shows the tab's icon, title and close button, activates its tab on
a click and reports a right click so the window can show the tab menu. The
strip scrolls horizontally: unbounded tabs must not widen the window.

The widget owns the header buttons and their scrolling; the list of tabs, the
content stack and what activation means stay in the window.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from .glyph import adapt_icon, icon, icon_path  # noqa: E402
from .size import px  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .transfer_dnd import DragSession, install_fixed_zone  # noqa: E402
from .widgets import hbox, label, make_clickable  # noqa: E402


class TabButton(Gtk.Box):
    """One tab header: icon, ellipsized title, close button, right-click."""

    def __init__(
        self,
        tab: DirectoryTab,
        *,
        on_activate: Callable[[DirectoryTab], None],
        on_close: Callable[[DirectoryTab], None],
        on_context_menu: Callable[[DirectoryTab, Gtk.Widget, float, float], None],
        dnd: DragSession | None = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        self._tab = tab
        self._on_context_menu = on_context_menu
        self.add_css_class("volna-tab")
        self.set_tooltip_text(tab.location_label)

        self.icon = icon(tab.icon_name, px(16))
        self.append(self.icon)

        self.title = label(tab.title, "volna-tab-label", ellipsize=True)
        self._configure_title(tab.title)
        self.append(self.title)

        self.close = Gtk.Button()
        self.close.add_css_class("volna-tab-close")
        self.close.set_child(icon("close", px(12)))
        self.close.set_valign(Gtk.Align.CENTER)
        self.close.set_tooltip_text(_("Закрыть вкладку"))
        self.close.connect("clicked", lambda _button: on_close(tab))
        self.append(self.close)

        menu = Gtk.GestureClick()
        menu.set_button(3)
        menu.connect("pressed", self._on_right_click)
        self.add_controller(menu)

        make_clickable(self, lambda: on_activate(tab))

        # A drop on the header goes into the tab's current directory; the zone
        # reads it at event time, so a navigated tab needs no rebinding.
        if dnd is not None:
            install_fixed_zone(self, dnd, lambda: tab.path)

    def refresh(self, tab: DirectoryTab) -> None:
        """Repaint the header after the tab's title, icon or path changed."""
        self._configure_title(tab.title)
        self.icon.set_from_file(str(icon_path(tab.icon_name, px(16))))
        self.icon.set_pixel_size(px(16))
        adapt_icon(self.icon, tab.icon_name)
        self.set_tooltip_text(tab.location_label)

    def set_active(self, active: bool) -> None:
        if active:
            self.add_css_class("is-active")
        else:
            self.remove_css_class("is-active")

    def set_closable(self, closable: bool) -> None:
        self.close.set_visible(closable)

    def _configure_title(self, text: str) -> None:
        self.title.set_text(text)
        # width-chars keeps the label from collapsing to its "…" minimum when
        # many tabs compete for space; that minimum is what makes the scrolled
        # tab strip show its horizontal scrollbar instead of squeezing tabs.
        self.title.set_width_chars(min(len(text), 18))
        self.title.set_max_width_chars(18)

    def _on_right_click(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
    ) -> None:
        del n_press
        # Claim the press: the tab is clickable and must not activate.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._on_context_menu(self._tab, self, x, y)


class TabStrip(Gtk.ScrolledWindow):
    """The scrolled row of :class:`TabButton` headers."""

    def __init__(
        self,
        *,
        on_activate: Callable[[DirectoryTab], None],
        on_close: Callable[[DirectoryTab], None],
        on_context_menu: Callable[[DirectoryTab, Gtk.Widget, float, float], None],
        dnd: DragSession | None = None,
    ) -> None:
        super().__init__()
        self.add_css_class("volna-tab-scroll")
        self.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.set_propagate_natural_height(True)
        self.set_hexpand(True)

        self._strip = hbox(0)
        self._strip.add_css_class("volna-tab-strip")
        self._strip.set_hexpand(True)
        self.set_child(self._strip)

        self._buttons: dict[DirectoryTab, TabButton] = {}
        self._on_activate = on_activate
        self._on_close = on_close
        self._on_context_menu = on_context_menu
        self._dnd = dnd

    def add(self, tab: DirectoryTab) -> TabButton:
        button = TabButton(
            tab,
            on_activate=self._on_activate,
            on_close=self._on_close,
            on_context_menu=self._on_context_menu,
            dnd=self._dnd,
        )
        self._buttons[tab] = button
        self._strip.append(button)
        return button

    def remove(self, tab: DirectoryTab) -> None:
        button = self._buttons.pop(tab, None)
        if button is not None:
            self._strip.remove(button)

    def widget(self, tab: DirectoryTab) -> TabButton:
        return self._buttons[tab]

    def title(self, tab: DirectoryTab) -> str:
        return self._buttons[tab].title.get_text()

    def refresh(self, tab: DirectoryTab) -> None:
        button = self._buttons.get(tab)
        if button is not None:
            button.refresh(tab)

    def set_active(self, tab: DirectoryTab) -> None:
        for current, button in self._buttons.items():
            button.set_active(current is tab)

    def set_closable(self, closable: bool) -> None:
        for button in self._buttons.values():
            button.set_closable(closable)

    def scroll_into_view(self, tab: DirectoryTab) -> None:
        if not self.get_visible():
            return
        # The tab is laid out only after this turn: scroll on the next idle so
        # its allocation is known.
        GLib.idle_add(self._scroll, tab, 0)

    def _scroll(self, tab: DirectoryTab, attempts: int) -> bool:
        button = self._buttons.get(tab)
        if button is None or button.get_root() is None or button.get_width() == 0:
            if attempts < 5:
                GLib.idle_add(self._scroll, tab, attempts + 1)
            return False

        ok, bounds = button.compute_bounds(self._strip)
        if not ok:
            return False

        adjustment = self.get_hadjustment()
        if adjustment is None:
            return False
        value = adjustment.get_value()
        page = adjustment.get_page_size()
        left = bounds.get_x()
        right = left + bounds.get_width()
        if left < value:
            adjustment.set_value(left)
        elif right > value + page:
            adjustment.set_value(min(right - page, adjustment.get_upper() - page))
        return False
