"""The window's rail: one button per left panel section, plus «Корзина».

The rail is presentation only. A click reports the section id to the window;
the window decides whether to open, close or switch the panel. The same split
shows in the tooltips: they name what a click will do in the current state,
and only an open panel marks its section active.

«Корзина» is a place shortcut, not a panel section: it navigates the active
tab and never gets the active mark. The trash controller attaches its
right-click menu and glyph to :attr:`Rail.trash_button`, because the menu is
part of the trash feature, not of the rail.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .display import LEFT_SECTIONS  # noqa: E402
from .size import px  # noqa: E402
from .widgets import icon_button  # noqa: E402

# («glyph», left panel section). Every button owns a page in the left stack.
_ITEMS = (
    ("home", "places"),
    ("folder", "files"),
    ("star", "bookmarks"),
    ("clock", "history"),
    ("drive", "devices"),
    ("network", "network"),
)


class Rail(Gtk.Box):
    """The vertical section rail; callbacks, no panel policy."""

    def __init__(
        self,
        *,
        on_section: Callable[[str], None],
        on_trash: Callable[[], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class("volna-rail")
        self.set_size_request(px(40), -1)
        self.set_vexpand(True)

        self._buttons: dict[str, Gtk.Button] = {}
        for glyph, section in _ITEMS:
            button = icon_button(
                glyph,
                LEFT_SECTIONS[section],
                partial(on_section, section),
                size=px(32),
                icon_size=px(20),
                extra_class="volna-rail-btn",
            )
            self._buttons[section] = button
            self.append(button)

        separator = Gtk.Box()
        separator.add_css_class("volna-rail-sep")
        separator.set_size_request(px(20), 1)
        separator.set_halign(Gtk.Align.CENTER)
        self.append(separator)

        self.trash_button = icon_button(
            "trash",
            _("Открыть корзину"),
            on_trash,
            size=px(32),
            icon_size=px(20),
            extra_class="volna-rail-btn",
        )
        self.append(self.trash_button)
        icon = self.trash_button.get_child()
        assert isinstance(icon, Gtk.Image)
        self.trash_icon = icon

    @property
    def buttons(self) -> dict[str, Gtk.Button]:
        """The section buttons by id; «Корзина» is not here."""
        return self._buttons

    @property
    def places(self) -> Gtk.Button:
        return self._buttons["places"]

    @property
    def files(self) -> Gtk.Button:
        return self._buttons["files"]

    @property
    def bookmarks(self) -> Gtk.Button:
        return self._buttons["bookmarks"]

    @property
    def history(self) -> Gtk.Button:
        return self._buttons["history"]

    @property
    def devices(self) -> Gtk.Button:
        return self._buttons["devices"]

    @property
    def network(self) -> Gtk.Button:
        return self._buttons["network"]

    def set_state(self, section: str, open_: bool) -> None:
        """Name every button after the panel's section and state."""
        for button_section, button in self._buttons.items():
            title = LEFT_SECTIONS[button_section]
            if button_section != section:
                text = _("Открыть панель «%(title)s»") % {"title": title}
            else:
                action = _("Скрыть") if open_ else _("Показать")
                text = _("%(action)s панель «%(title)s»") % {
                    "action": action,
                    "title": title,
                }

            button.set_tooltip_text(text)
            button.update_property([Gtk.AccessibleProperty.LABEL], [text])
            # The section keeps its page in the hidden stack, but a hidden
            # panel has nothing selected: active only while it is open.
            if button_section == section and open_:
                button.add_css_class("is-active")
            else:
                button.remove_css_class("is-active")

    def focus(self, section: str) -> None:
        """Move keyboard focus to a section button (the panel is closing)."""
        self._buttons[section].grab_focus()
