"""The bottom panel's «Выделение» tab: the active tab's selected objects.

The tab exists only while more than two objects are selected: one or two are
read from the listing itself, and a permanent tab would take header space for a
list that is almost always empty. The order is the panel's own session state —
the listing's sort key and direction describe the listing, while the selection
list is read on its own — and the default is name, ascending. The list
virtualises through ``Gtk.ListView``, because ``Ctrl+A`` in a large directory
selects thousands of objects.

Rows are the model's ``Entry`` records formatted like listing rows. The panel
does not use the views' ``ListingItem`` cache, so it shows the same list in all
three modes and after a mode switch.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, Gtk  # noqa: E402

from .core import Entry, SortKey, sort_entries  # noqa: E402
from .glyph import adapt_icon, icon, texture  # noqa: E402
from .size import px  # noqa: E402
from .views.format import format_date, format_size  # noqa: E402
from .views.item import ListingItem  # noqa: E402
from .widgets import (  # noqa: E402
    dismiss_on_outside_click,
    hbox,
    icon_button,
    label,
    vbox,
)

# «более 2х выделенных»: the third selected object brings the tab in.
VISIBLE_FROM = 3

_SORT_OPTIONS: tuple[tuple[SortKey, str], ...] = (
    (SortKey.NAME, "Имя"),
    (SortKey.SIZE, "Размер"),
    (SortKey.MTIME, "Изменён"),
)
_SORT_LABELS = dict(_SORT_OPTIONS)


class _SortMenu(Gtk.MenuButton):
    """Which key orders the selected objects; the direction is a separate toggle.

    The caption names the current key, so the order never depends on a colour
    or a glyph; the popover holds the three radio choices, listing the same
    words the «Вид» panel uses.
    """

    def __init__(self, on_change: Callable[[SortKey], None]) -> None:
        super().__init__()
        self._on_change = on_change
        self._key = SortKey.NAME
        self._buttons: dict[SortKey, Gtk.CheckButton] = {}
        self._syncing = False

        self._caption = Gtk.Label()
        self._caption.add_css_class("volna-sel-sort-caption")
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(4))
        content.append(self._caption)
        content.append(icon("down", px(16), dim=True))
        self.set_child(content)
        self.add_css_class("volna-sel-sort")
        self.set_valign(Gtk.Align.CENTER)
        self.set_size_request(-1, px(26))

        popover = Gtk.Popover()
        popover.add_css_class("volna-sel-sort-menu")
        popover.set_has_arrow(False)
        popover.set_halign(Gtk.Align.END)
        popover.set_offset(0, px(4))

        rows = vbox(px(2))
        rows.set_margin_start(px(8))
        rows.set_margin_end(px(8))
        rows.set_margin_top(px(6))
        rows.set_margin_bottom(px(6))
        group: Gtk.CheckButton | None = None
        for key, text in _SORT_OPTIONS:
            button = Gtk.CheckButton(label=text)
            button.add_css_class("volna-check")
            if group is None:
                group = button
            else:
                button.set_group(group)
            button.connect("toggled", self._on_toggled, key)
            self._buttons[key] = button
            rows.append(button)

        popover.set_child(rows)
        dismiss_on_outside_click(popover)
        self.set_popover(popover)
        self._sync()

    @property
    def key(self) -> SortKey:
        return self._key

    def set_key(self, key: SortKey) -> None:
        self._key = key
        self._sync()

    def _sync(self) -> None:
        caption = _SORT_LABELS[self._key]
        self._caption.set_text(caption)
        tooltip = f"Сортировка выделенных: {caption}"
        self.set_tooltip_text(tooltip)
        self.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])

        self._syncing = True
        for key, button in self._buttons.items():
            button.set_active(key is self._key)
        self._syncing = False

    def _on_toggled(self, button: Gtk.CheckButton, key: SortKey) -> None:
        if self._syncing or not button.get_active() or key is self._key:
            return

        self._key = key
        self._sync()
        self._on_change(key)


class SelectionPanel:
    """The «Выделение» tab: a virtualised list of the selected objects."""

    def __init__(self) -> None:
        self._entries: tuple[Entry, ...] = ()
        self._key = SortKey.NAME
        self._reverse = False

        self._rows = Gio.ListStore.new(ListingItem)
        self._view = Gtk.ListView(
            model=Gtk.NoSelection(model=self._rows), factory=self._factory()
        )
        self._view.add_css_class("volna-sel-list")
        self._view.update_property(
            [Gtk.AccessibleProperty.LABEL], ["Выделенные объекты"]
        )

        self._scroller = Gtk.ScrolledWindow()
        self._scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        # No vexpand: an expanding child propagates up the chain and makes the
        # bottom window take height from the listing (same as «Операции»).
        self._scroller.set_child(self._view)
        self._scroller.add_css_class("volna-sel-scroll")
        self.widget = self._scroller

        self._sort_menu = _SortMenu(self._set_key)
        self._direction = icon_button(
            "up",
            "Сортировать по убыванию",
            self._toggle_direction,
            size=px(26),
            icon_size=px(16),
            extra_class="volna-sel-direction",
        )
        self._direction.set_valign(Gtk.Align.CENTER)

        self._controls = hbox(px(6))
        self._controls.add_css_class("volna-sel-controls")
        self._controls.set_valign(Gtk.Align.CENTER)
        self._controls.append(self._sort_menu)
        self._controls.append(self._direction)
        self._sync_direction()

    @property
    def controls(self) -> Gtk.Box:
        """The sort controls: the header's «Выделение» actions."""
        return self._controls

    @property
    def sort_key(self) -> SortKey:
        return self._key

    @property
    def reverse(self) -> bool:
        return self._reverse

    @property
    def rows(self) -> tuple[ListingItem, ...]:
        """The rows in display order; what the user reads top to bottom."""
        return tuple(
            item
            for item in (
                self._rows.get_item(position)
                for position in range(self._rows.get_n_items())
            )
            if item is not None
        )

    def update(self, entries: Sequence[Entry]) -> None:
        """Show ``entries`` in the panel's own order."""
        self._entries = tuple(entries)
        self._rebuild()

    def _rebuild(self) -> None:
        # A flat list of the selected objects: folders are not hoisted, the
        # chosen key decides where they land. A folder shows no size, so the
        # st_size of its inode must not decide its place among the files: it
        # sorts with the valueless rows, last in either direction.
        ordered = [
            replace(entry, size=None) if entry.is_dir else entry
            for entry in self._entries
        ]
        sort_entries(ordered, key=self._key, reverse=self._reverse, folders_first=False)
        items = [_row_item(entry) for entry in ordered]
        self._rows.splice(0, self._rows.get_n_items(), items)

    def _set_key(self, key: SortKey) -> None:
        if key is self._key:
            return

        self._key = key
        self._rebuild()

    def _toggle_direction(self) -> None:
        self._reverse = not self._reverse
        self._sync_direction()
        self._rebuild()

    def _sync_direction(self) -> None:
        glyph = "down" if self._reverse else "up"
        text = (
            "Сортировать по возрастанию" if self._reverse else "Сортировать по убыванию"
        )
        self._direction.set_child(icon(glyph, px(16)))
        self._direction.set_tooltip_text(text)
        self._direction.update_property([Gtk.AccessibleProperty.LABEL], [text])

    # -- rows -------------------------------------------------------------

    def _factory(self) -> Gtk.SignalListItemFactory:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        return factory

    def _setup_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        row = hbox(px(8))
        row.add_css_class("volna-sel-row")
        row.set_size_request(-1, px(24))

        picture = Gtk.Image()
        picture.set_pixel_size(px(16))
        picture.set_valign(Gtk.Align.CENTER)
        row.append(picture)

        name = label("", "volna-sel-name", ellipsize=True)
        name.set_hexpand(True)
        row.append(name)

        size = label("", "volna-sel-size")
        size.set_size_request(px(90), -1)
        size.set_halign(Gtk.Align.END)
        size.set_xalign(1)
        row.append(size)

        date = label("", "volna-sel-date")
        date.set_size_request(px(140), -1)
        date.set_halign(Gtk.Align.END)
        date.set_xalign(1)
        row.append(date)

        # Rows are recycled: keep the parts reachable from the binding.
        row._volna_picture = picture
        row._volna_name = name
        row._volna_size = size
        row._volna_date = date
        item.set_child(row)

    def _bind_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        entry = item.get_item()
        row = item.get_child()
        if not isinstance(entry, ListingItem) or not isinstance(row, Gtk.Box):
            return

        # A recycled row keeps its decoded glyph: re-decoding the SVG on every
        # bind re-measures the row (R-GTK-FACTORY).
        if getattr(row._volna_picture, "_volna_glyph", None) != entry.icon_name:
            row._volna_picture._volna_glyph = entry.icon_name
            row._volna_picture.set_from_paintable(texture(entry.icon_name, px(16)))
            adapt_icon(row._volna_picture, entry.icon_name)

        row._volna_name.set_text(entry.name)
        row._volna_size.set_text(entry.size_text)
        row._volna_date.set_text(entry.date_text)
        row.set_tooltip_text(entry.path)
        row.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [f"{entry.name}, {entry.size_text}, {entry.date_text}"],
        )


def _row_item(entry: Entry) -> ListingItem:
    """One selected object as a row: the same format the listing uses."""
    return ListingItem(
        entry.name,
        entry.path,
        "—" if entry.is_dir else format_size(entry.size),
        format_date(entry.mtime),
        entry.is_dir,
        entry.is_executable,
        origin=entry.origin,
        mtime=entry.mtime,
    )
