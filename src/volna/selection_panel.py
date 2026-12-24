"""The bottom panel's «Выделение» tab: the active tab's selected objects.

The tab is permanent, like «Операции» and «Журнал», and lists the selected
objects from two of them: a single object is read from the listing itself, and
below two the tab says so instead of holding one row. The order is the panel's
own session state — the listing's sort key and direction describe the listing,
while the selection list is read on its own — and the default is name,
ascending. The list virtualises through ``Gtk.ListView``, because ``Ctrl+A`` in
a large directory selects thousands of objects.

Rows come from the model's ``Entry`` records: the selection keeps paths the
listing hides (a collapsed group, «Скрытые файлы» off), and the list shows
them, so it is the same in all three modes and after a mode switch.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gio, Gtk  # noqa: E402

from .core import Counters, Entry, SortKey, counters_of, sort_entries  # noqa: E402
from .glyph import adapt_icon, icon, texture  # noqa: E402
from .size import px  # noqa: E402
from .views.format import (  # noqa: E402
    format_counters,
    format_date,
    format_folder_size,
    format_size,
)
from .views.item import ListingItem  # noqa: E402
from .widgets import dismiss_on_outside_click, hbox, label, vbox  # noqa: E402

# «от двух выделенных»: below this the tab explains what it is for.
LIST_FROM = 2


_KEY_OPTIONS: tuple[tuple[SortKey, str], ...] = (
    (SortKey.NAME, _("Имя")),
    (SortKey.SIZE, _("Размер")),
    (SortKey.MTIME, _("Изменён")),
)
_DIRECTION_OPTIONS: tuple[tuple[bool, str], ...] = (
    (False, _("По возрастанию")),
    (True, _("По убыванию")),
)
_KEY_LABELS = dict(_KEY_OPTIONS)
_DIRECTION_LABELS = dict(_DIRECTION_OPTIONS)


class _SortMenu(Gtk.MenuButton):
    """Key and direction of the list's order, in one menu.

    The caption carries both in words — «Имя · по возрастанию» — so the order
    never depends on a colour or on an arrow glyph; the popover holds the three
    keys and the two directions as radio rows, the same words the «Вид» panel
    uses. One control keeps the bottom header to one field per tab.
    """

    def __init__(self, on_change: Callable[[SortKey, bool], None]) -> None:
        super().__init__()
        self._on_change = on_change
        self._key = SortKey.NAME
        self._reverse = False
        self._key_buttons: dict[SortKey, Gtk.CheckButton] = {}
        self._direction_buttons: dict[bool, Gtk.CheckButton] = {}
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

        key_group: Gtk.CheckButton | None = None
        for key, text in _KEY_OPTIONS:
            button = Gtk.CheckButton(label=text)
            button.add_css_class("volna-check")
            if key_group is None:
                key_group = button
            else:
                button.set_group(key_group)
            button.connect("toggled", self._on_key_toggled, key)
            self._key_buttons[key] = button
            rows.append(button)

        rows.append(self._separator())

        direction_group: Gtk.CheckButton | None = None
        for reverse, text in _DIRECTION_OPTIONS:
            button = Gtk.CheckButton(label=text)
            button.add_css_class("volna-check")
            if direction_group is None:
                direction_group = button
            else:
                button.set_group(direction_group)
            button.connect("toggled", self._on_direction_toggled, reverse)
            self._direction_buttons[reverse] = button
            rows.append(button)

        popover.set_child(rows)
        dismiss_on_outside_click(popover)
        self.set_popover(popover)
        self._sync()

    @property
    def key(self) -> SortKey:
        return self._key

    @property
    def reverse(self) -> bool:
        return self._reverse

    def set_sort(self, key: SortKey, reverse: bool) -> None:
        self._key = key
        self._reverse = reverse
        self._sync()

    @staticmethod
    def _separator() -> Gtk.Box:
        separator = Gtk.Box()
        separator.add_css_class("volna-menu-sep")
        separator.set_size_request(-1, 1)
        return separator

    def _sync(self) -> None:
        direction = _DIRECTION_LABELS[self._reverse].lower()
        caption = f"{_KEY_LABELS[self._key]} · {direction}"
        self._caption.set_text(caption)
        tooltip = _("Сортировка выделенных: %(caption)s") % {"caption": caption}
        self.set_tooltip_text(tooltip)
        self.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])

        self._syncing = True
        for key, button in self._key_buttons.items():
            button.set_active(key is self._key)
        for reverse, button in self._direction_buttons.items():
            button.set_active(reverse is self._reverse)
        self._syncing = False

    def _on_key_toggled(self, button: Gtk.CheckButton, key: SortKey) -> None:
        if self._syncing or not button.get_active() or key is self._key:
            return

        self._key = key
        self._sync()
        self._on_change(self._key, self._reverse)

    def _on_direction_toggled(self, button: Gtk.CheckButton, reverse: bool) -> None:
        if self._syncing or not button.get_active() or reverse is self._reverse:
            return

        self._reverse = reverse
        self._sync()
        self._on_change(self._key, self._reverse)


class _RowMenu:
    """The row menu of the selection list: take one object out of the set.

    A right click acts on the row under the pointer and does not change the
    selection by itself (the same contract as the listing's own menu): the one
    item removes that object from the set, and the listing's outline, the tab
    count and this list follow through the tab's notification.
    """

    def __init__(
        self,
        scroller: Gtk.Widget,
        view: Gtk.Widget,
        on_remove: Callable[[str], None],
    ) -> None:
        self._view = view
        self._on_remove = on_remove
        self._popover: Gtk.Popover | None = None
        self._path = ""

        gesture = Gtk.GestureClick()
        gesture.set_button(3)
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect("pressed", self._on_pressed)
        scroller.add_controller(gesture)

    @property
    def is_open(self) -> bool:
        return self._popover is not None

    @property
    def popover(self) -> Gtk.Popover | None:
        """The open popover, or ``None`` once it is closed."""
        return self._popover

    def close(self) -> None:
        popover = self._popover
        if popover is None:
            return
        self._popover = None
        popover.popdown()
        popover.unparent()

    def _on_pressed(
        self,
        gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        y: float,
    ) -> bool:
        row = self._row_at(x, y)
        if row is None:
            return False

        self._path = row.path
        self._open(x, y)
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        return True

    def _row_at(self, x: float, y: float) -> ListingItem | None:
        """The row under the pointer, found by picking and walking the chain."""
        widget = self._view.pick(int(x), int(y), Gtk.PickFlags.DEFAULT)
        while widget is not None:
            row = getattr(widget, "_volna_row", None)
            if isinstance(row, ListingItem):
                return row
            widget = widget.get_parent()
        return None

    def _open(self, x: float, y: float) -> None:
        self.close()
        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)
        dismiss_on_outside_click(popover)
        popover.set_parent(self._view)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)

        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        menu.add_css_class("volna-menu-box")
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        text = Gtk.Label(label=_("Убрать из выделения"), xalign=0)
        text.add_css_class("volna-menu-label")
        button.set_child(text)
        button.connect("clicked", lambda _button: self._remove())
        menu.append(button)
        popover.set_child(menu)
        popover.connect("closed", self._on_closed)
        self._popover = popover
        popover.popup()

    def _remove(self) -> None:
        path = self._path
        self.close()
        self._on_remove(path)

    def _on_closed(self, popover: Gtk.Popover | None) -> None:
        if popover is None or self._popover is not popover:
            return
        assert popover is not None
        self._popover = None
        popover.unparent()


class SelectionPanel:
    """The «Выделение» tab: a virtualised list of the selected objects."""

    def __init__(self, *, on_remove: Callable[[str], None] | None = None) -> None:
        self._on_remove = on_remove or (lambda _path: None)
        self._entries: tuple[Entry, ...] = ()
        self._folder_size_enabled = False
        self._key = SortKey.NAME
        self._reverse = False

        self._rows = Gio.ListStore.new(ListingItem)
        self._view = Gtk.ListView(
            model=Gtk.NoSelection(model=self._rows), factory=self._factory()
        )
        self._view.add_css_class("volna-sel-list")
        self._view.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Выделенные объекты")]
        )

        self._scroller = Gtk.ScrolledWindow()
        self._scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        # No vexpand: an expanding child propagates up the chain and makes the
        # bottom window take height from the listing (same as «Операции»).
        self._scroller.set_child(self._view)
        self._scroller.add_css_class("volna-sel-scroll")

        self._empty = label(_("Выделите два объекта или больше"), "volna-sel-empty")
        self._empty.set_halign(Gtk.Align.CENTER)
        self._empty.set_valign(Gtk.Align.CENTER)
        self._empty.set_hexpand(True)

        self._content = Gtk.Stack()
        self._content.add_named(self._scroller, "list")
        self._content.add_named(self._empty, "empty")
        self._content.set_visible_child_name("empty")
        self.widget = self._content

        self._sort_menu = _SortMenu(self._on_sort_changed)
        self._controls = hbox(px(6))
        self._controls.add_css_class("volna-sel-controls")
        self._controls.set_valign(Gtk.Align.CENTER)

        # Before the sort menu, always shown: «0 папок · 0 файлов (0 Б)» too.
        self._summary = label("", "volna-sel-summary")
        self._controls.append(self._summary)
        self._controls.append(self._sort_menu)
        self._update_summary()

        self._context_menu = _RowMenu(self._scroller, self._view, self._on_remove)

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
        """The rows in display order; empty while the list is not shown."""
        return tuple(
            item
            for item in (
                self._rows.get_item(position)
                for position in range(self._rows.get_n_items())
            )
            if item is not None
        )

    def update(
        self,
        entries: Sequence[Entry],
        *,
        folder_size_enabled: bool = False,
    ) -> None:
        """Show ``entries`` in the panel's own order, from two of them."""
        self._entries = tuple(entries)
        self._folder_size_enabled = folder_size_enabled
        self._update_summary()
        shown = len(self._entries) >= LIST_FROM
        self._content.set_visible_child_name("list" if shown else "empty")
        self._rebuild()

    def _update_summary(self) -> None:
        """Count folders/files; add measured folder sizes when the layer is on."""
        counters = counters_of(self._entries)
        if not self._folder_size_enabled:
            self._summary.set_text(format_counters(counters))
            return

        total = counters.total_size
        approximate = False
        for entry in self._entries:
            if not entry.is_dir:
                continue
            if entry.folder_size is None or entry.folder_size_approximate:
                approximate = True
            if entry.folder_size is not None:
                total += entry.folder_size

        summary = Counters(counters.folders, counters.files, total)
        self._summary.set_text(format_counters(summary, approximate=approximate))

    def _rebuild(self) -> None:
        if len(self._entries) < LIST_FROM:
            if self._rows.get_n_items():
                self._rows.splice(0, self._rows.get_n_items(), [])
            return

        # A flat list of the selected objects: folders are not hoisted, the
        # chosen key decides where they land. A folder with no measured
        # content size has no display value, so its inode size must not decide
        # its place; a measured folder sorts by that value like a file.
        ordered = [
            replace(entry, size=None, folder_size=None)
            if entry.is_dir and entry.folder_size is None
            else entry
            for entry in self._entries
        ]
        sort_entries(ordered, key=self._key, reverse=self._reverse, folders_first=False)
        items = [_row_item(entry) for entry in ordered]
        self._rows.splice(0, self._rows.get_n_items(), items)

    def _on_sort_changed(self, key: SortKey, reverse: bool) -> None:
        self._key = key
        self._reverse = reverse
        self._rebuild()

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

        # Rows are recycled: keep the parts reachable from the binding and the
        # row's item for the context menu's hit test.
        row._volna_row = None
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

        row._volna_row = entry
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
    if entry.is_dir:
        size_text = (
            "—"
            if entry.folder_size is None
            else format_folder_size(
                entry.folder_size,
                approximate=entry.folder_size_approximate,
            )
        )
    else:
        size_text = format_size(entry.size)

    return ListingItem(
        entry.name,
        entry.path,
        size_text,
        format_date(entry.mtime),
        entry.is_dir,
        entry.is_executable,
        origin=entry.origin,
        mtime=entry.mtime,
    )
