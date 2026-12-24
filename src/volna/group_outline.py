"""The group outline: the editor header's trigger button and its popover.

A plain GTK surface with no grouping policy of its own: the window feeds it the
active tab's groups (``DirectoryTab.outline_groups()``) on every render and tab
switch, and a row click is handed back through ``on_select`` — which the window
turns into ``tab.reveal_group(key)``. Collapsing, sorting and the scan stay the
tab's business (design/group-outline.md).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Pango  # noqa: E402

from .glyph import icon  # noqa: E402
from .size import px  # noqa: E402
from .views.base import OutlineGroup  # noqa: E402
from .widgets import dismiss_on_outside_click  # noqa: E402

# The popover hangs 4 px below the trigger and starts at its left edge, like
# the View panel (design 02 §8: it appears at once, without a size animation).
_POPOVER_GAP = 4
_MAX_CONTENT_HEIGHT = 320
_POPOVER_WIDTH = 250


class GroupOutline:
    """Trigger button + popover listing the active tab's groups.

    The window builds it once, syncs it with :meth:`set_groups` whenever the
    listing's groups change, and receives the chosen key through ``on_select``.
    """

    def __init__(self, *, on_select: Callable[[str], None]) -> None:
        self._on_select = on_select

        self._rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._rows.add_css_class("volna-outline-body")

        self._popover = self._build_popover()
        self._button = self._build_trigger()
        self._button.set_popover(self._popover)
        dismiss_on_outside_click(self._popover)

    # -- public surface -------------------------------------------------

    def trigger(self) -> Gtk.MenuButton:
        return self._button

    @property
    def popover(self) -> Gtk.Popover:
        return self._popover

    def close(self) -> None:
        """Close the popover; the window calls it on a tab switch."""
        self._button.set_active(False)

    def set_groups(self, groups: Sequence[OutlineGroup]) -> None:
        """Rebuild the rows from ``groups``; hide the trigger when there are none.

        A listing without groups has no outline: the trigger hides and an open
        popover closes, so the header never offers a button that does nothing.
        """
        if not groups:
            self.close()
            self._button.set_visible(False)
            return

        self._button.set_visible(True)
        self._rebuild(groups)

    # -- construction ---------------------------------------------------

    def _build_trigger(self) -> Gtk.MenuButton:
        button = Gtk.MenuButton()
        button.add_css_class("volna-outline-trigger")
        button.add_css_class("volna-menu-button")
        button.set_size_request(px(24), px(24))
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text(_("Оглавление групп"))
        button.update_property([Gtk.AccessibleProperty.LABEL], [_("Оглавление групп")])
        # Icon-only: the glyph carries the meaning, the label lives in the
        # tooltip and the accessible name.
        button.set_child(icon("outline", px(16)))
        return button

    def _build_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        popover.add_css_class("volna-outline-popover")
        popover.set_has_arrow(False)
        popover.set_size_request(px(_POPOVER_WIDTH), -1)
        # Left-align the content with the trigger (GTK centres the popup on its
        # anchor otherwise) and keep the design's 4 px gap below it. Both are
        # part of the popup layout and stay constant, so the popover is
        # presented once, in its final place.
        popover.set_halign(Gtk.Align.START)
        popover.set_offset(0, _POPOVER_GAP)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_max_content_height(px(_MAX_CONTENT_HEIGHT))
        scroller.set_propagate_natural_height(True)
        scroller.set_child(self._rows)
        popover.set_child(scroller)

        return popover

    # -- rows -----------------------------------------------------------

    def _rebuild(self, groups: Sequence[OutlineGroup]) -> None:
        """Replace the rows; an open popover keeps its state across a rebuild."""
        child = self._rows.get_first_child()
        while child is not None:
            sibling = child.get_next_sibling()
            self._rows.remove(child)
            child = sibling

        for group in groups:
            self._rows.append(self._build_row(group))

    def _build_row(self, group: OutlineGroup) -> Gtk.Button:
        row = Gtk.Button()
        row.add_css_class("volna-outline-row")
        if group.collapsed:
            # The marker keeps a collapsed group recognisable in the list, the
            # same way the listing's own header marks it (design/group-outline.md).
            row.add_css_class("volna-outline-collapsed")

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))

        if group.collapsed:
            marker = icon("down", px(12), dim=True)
            marker.add_css_class("volna-outline-chevron")
            content.append(marker)

        title = Gtk.Label(label=group.label, xalign=0)
        title.add_css_class("volna-outline-title")
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_hexpand(True)
        title.set_tooltip_text(group.label)
        content.append(title)

        count = Gtk.Label(label=str(group.count), xalign=1)
        count.add_css_class("volna-outline-count")
        content.append(count)

        row.set_child(content)
        row.connect("clicked", self._on_row_clicked, group.key)
        return row

    def _on_row_clicked(self, _button: Gtk.Button, key: str) -> None:
        self._on_select(key)
        self.close()
