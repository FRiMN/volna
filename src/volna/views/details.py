"""«Подробности» — a three-column table over the ordered listing."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gio, GObject, Gtk, Pango  # noqa: E402

from ..display import (  # noqa: E402
    DATE_MAX_WIDTH,
    DATE_MIN_WIDTH,
    DEFAULT_DATE_WIDTH,
    DEFAULT_SIZE_WIDTH,
    SIZE_MAX_WIDTH,
    SIZE_MIN_WIDTH,
    ColumnWidths,
    GroupAction,
    ViewMode,
)
from ..glyph import adapt_icon, show_file_icon, texture  # noqa: E402
from ..size import px, to_base  # noqa: E402
from ..thumbnails import Thumbnailer  # noqa: E402
from ..transfer_dnd import DragSession  # noqa: E402
from .base import ItemPress, ListingView, Section  # noqa: E402
from .group_header import GroupHeader  # noqa: E402
from .item import ListingItem  # noqa: E402
from .name_label import NameLabel  # noqa: E402
from .tooltip import install_tooltip, set_tooltip  # noqa: E402

# One cell of a group strip; every column cell carries it so the 28 px row
# reads as a single full-width band (theme.css, design/grouping.md D9).
_GROUP_CELL = "volna-dt-group"

# The row's outer cells; the selection outline closes on them.
_FIRST_CELL = "volna-dt-first"
_LAST_CELL = "volna-dt-last"

# Half-width of the draggable edge around a column boundary, in device pixels.
# GTK's own handle is 8 px wide (``DRAG_WIDTH`` in gtkcolumnview.c); this view
# keeps the same order of magnitude but reimplements the target column too.
_RESIZE_HANDLE = 5


def _width_bounds(key: str) -> tuple[int, int]:
    """Device-pixel bounds for a numeric column's dragged width."""
    if key == "size":
        return px(SIZE_MIN_WIDTH), px(SIZE_MAX_WIDTH)

    return px(DATE_MIN_WIDTH), px(DATE_MAX_WIDTH)


def _clamp_width(key: str, value: int) -> int:
    minimum, maximum = _width_bounds(key)

    return max(minimum, min(maximum, value))


def _split_widths(size_start: int, date_start: int, offset: int) -> tuple[int, int]:
    """Trade ``offset`` px between «Размер» and «Дата», staying inside bounds.

    «Размер» grows by the offset and «Дата» shrinks by it; the offset is
    clamped so both keep a readable width. The returned pair keeps their sum.
    """
    size_min, size_max = _width_bounds("size")
    date_min, date_max = _width_bounds("date")
    low = max(size_min - size_start, date_start - date_max)
    high = min(size_max - size_start, date_start - date_min)
    delta = max(low, min(high, offset))

    return size_start + delta, date_start - delta


class GroupRow(GObject.Object):
    """A group caption in the row store (design/grouping.md D5).

    Group rows share the heterogeneous model with :class:`ListingItem` rows:
    one ColumnView keeps its sticky column header and shared column widths.
    ``stats`` is the group's folders/files/size summary, the same string the
    editor header shows (design/grouping.md D4); a collapsed group renders its
    caption with the full summary and nothing else (D13).
    """

    __gtype_name__ = "VolnaGroupRow"

    def __init__(
        self,
        key: str,
        label: str,
        stats: str,
        collapsed: bool,
        *,
        others_collapsible: bool = True,
        any_expanded: bool = True,
        any_collapsed: bool = False,
    ) -> None:
        super().__init__()
        self.key = key
        self.label = label
        self.stats = stats
        self.collapsed = collapsed
        # Menu sensitivity is a property of the whole group set (D14); the tab
        # computes it once per render and hands it to every caption row.
        self.others_collapsible = others_collapsible
        self.any_expanded = any_expanded
        self.any_collapsed = any_collapsed


class _NameCell(Gtk.Box):
    """The name column cell: an entry row or a full-width group strip.

    The column view recycles cells between row kinds, so the cell keeps both
    layouts and ``bind`` shows one of them. The hidden branch is cleared too:
    a recycled cell must never expose a stale name (tests, accessibility).
    """

    __gtype_name__ = "VolnaNameCell"

    def __init__(self) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL)
        self.set_hexpand(True)

        self._entry = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        self._entry.set_hexpand(True)

        self.picture = Gtk.Image()
        self.picture.set_pixel_size(px(16))
        self.picture.set_halign(Gtk.Align.CENTER)
        self.picture.set_valign(Gtk.Align.CENTER)
        self.picture.add_css_class("volna-dt-icon")

        self.text = NameLabel()
        self.text.set_xalign(0)
        self.text.set_hexpand(True)
        self.text.set_valign(Gtk.Align.CENTER)
        self.text.add_css_class("volna-dt-name")

        self._entry.append(self.picture)
        self._entry.append(self.text)

        self._header: GroupHeader | None = None
        self._group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        self._group.add_css_class("volna-dt-group-content")
        # The caption spans the name column, so its summary sits at the end of
        # that column like it does across the whole band in «Значки».
        self._group.set_halign(Gtk.Align.FILL)
        self._group.set_hexpand(True)
        self._group.set_valign(Gtk.Align.CENTER)

        self._group.set_visible(False)

        self.append(self._entry)
        self.append(self._group)

    def bind(
        self,
        row: ListingItem | GroupRow,
        *,
        on_group_action: Callable[[str, GroupAction], None],
        on_header: Callable[[str, GroupHeader], None],
    ) -> None:
        """Fill the cell for ``row``, switching between the two layouts."""
        # The view's right-click routing picks a descendant and walks up to the
        # cell; a caption row carries no item, so the walk stops being useful.
        self.volna_item = row if isinstance(row, ListingItem) else None
        if isinstance(row, GroupRow):
            self._show_group(row, on_group_action, on_header)
            return

        self._show_entry(row)

    def _show_group(
        self,
        row: GroupRow,
        on_group_action: Callable[[str, GroupAction], None],
        on_header: Callable[[str, GroupHeader], None],
    ) -> None:
        self.add_css_class(_GROUP_CELL)
        # A fresh header per bind: a recycled one keeps its key and menu state,
        # and rebuilding a small widget is cheaper than key bookkeeping here.
        if self._header is not None:
            self._group.remove(self._header)

        header = GroupHeader(row.key)
        header.set_caption(row.label, row.stats)
        header.set_collapsed(row.collapsed)
        header.set_action(on_group_action)
        header.set_menu_state(
            others_collapsible=row.others_collapsible,
            any_expanded=row.any_expanded,
            any_collapsed=row.any_collapsed,
        )
        on_header(row.key, header)
        self._group.append(header)
        self._header = header
        self._group.set_visible(True)
        self._entry.set_visible(False)

    def _show_entry(self, row: ListingItem) -> None:
        if self.has_css_class(_GROUP_CELL):
            self.remove_css_class(_GROUP_CELL)

        # A recycled cell keeps its decoded glyph: set_from_file parses the SVG
        # again and invalidates the cell's measure, which re-binds the table
        # (R-GTK-FACTORY, R-REBIND). The icon is the only type cue, so its
        # accessible name changes with it. The key holds the type as well: two
        # files of the same type share the themed icon, two types do not.
        if getattr(self.picture, "_volna_icon", None) != row.icon_key:
            self.picture._volna_icon = row.icon_key
            if not show_file_icon(
                self.picture, row.mime, px(16), generic=row.generic_icons
            ):
                self.picture.set_from_paintable(texture(row.icon_name, px(16)))
                adapt_icon(self.picture, row.icon_name)
            self.picture.update_property(
                [Gtk.AccessibleProperty.LABEL], [row.icon_label]
            )

        self.text.set_name(row.name)
        # Recycle safety: the caption widget is rebuilt per group row, so there
        # is no stale caption to clear.
        if not self._entry.get_visible():
            self._entry.set_visible(True)
        if self._group.get_visible():
            self._group.set_visible(False)


class DetailsView(ListingView):
    """A three-column table; ``render`` replaces the visible rows."""

    mode = ViewMode.DETAILS

    def __init__(
        self,
        *,
        on_activate: Callable[[ListingItem], None],
        on_group_action: Callable[[str, GroupAction], None] | None = None,
        on_column_widths: Callable[[ColumnWidths], None] | None = None,
        on_context: Callable[[ListingItem, float, float, bool], bool] | None = None,
        on_empty_context: Callable[[float, float], bool] | None = None,
        on_select: Callable[[ItemPress], None] | None = None,
        on_clear_selection: Callable[[], None] | None = None,
        on_band: Callable[[frozenset[str]], None] | None = None,
        thumbnails: Thumbnailer | None = None,
        dnd: DragSession | None = None,
        on_drag: Callable[[ListingItem, frozenset[str]], Gdk.ContentProvider | None]
        | None = None,
        drop_directory: Callable[[], Path | None] | None = None,
    ) -> None:
        super().__init__(
            on_activate=on_activate,
            on_group_action=on_group_action,
            on_column_widths=on_column_widths,
            on_context=on_context,
            on_empty_context=on_empty_context,
            on_select=on_select,
            on_clear_selection=on_clear_selection,
            on_band=on_band,
            # The table draws 16 px type cues, where a preview is unreadable
            # noise: the tab still hands the generator over, and nothing here
            # asks it for a picture (design/decisions/view/thumbnails.md).
            thumbnails=thumbnails,
            dnd=dnd,
            on_drag=on_drag,
            drop_directory=drop_directory,
        )
        self.store = Gio.ListStore.new(GObject.Object)
        selection = Gtk.NoSelection(model=self.store)
        self._column_view = Gtk.ColumnView(model=selection)
        self._column_view.add_css_class("volna-details-view")
        self._column_view.set_show_column_separators(True)
        self._column_view.set_show_row_separators(False)
        # GTK enables header reordering by default (GtkColumnView:reorderable
        # defaults to TRUE since 4.0). The design keeps the column order fixed,
        # and an active reorder gesture would claim drags aimed at the resize
        # handles.
        self._column_view.set_reorderable(False)
        self._column_view.connect("activate", self._activate_row)

        self._width_columns: dict[str, Gtk.ColumnViewColumn] = {}
        # One resize drag at a time: the boundary being dragged, the widths of
        # the two numeric columns at the press, and the drag's first offset
        # (the gesture starts only after a short movement that must not count).
        self._resize_key = ""
        self._resize_size_start = 0
        self._resize_date_start = 0
        self._resize_base: float | None = None
        self._cursor_handle = False

        self._add_name_column(_("Имя"))
        self._add_numeric_column(
            _("Размер"),
            lambda row: row.size_text,
            base_width=DEFAULT_SIZE_WIDTH,
            key="size",
            tooltip=lambda row: row.size_tooltip,
        )
        self._add_numeric_column(
            _("Дата"),
            lambda row: row.date_text,
            base_width=DEFAULT_DATE_WIDTH,
            key="date",
        )
        self._install_column_resize()

        self._scroller = Gtk.ScrolledWindow(vexpand=True)
        self._scroller.set_child(self._column_view)
        self._overlay = self._install_band(self._scroller)
        # A group strip spans all three columns, but only the name cell hosts the
        # caption widget: the shared capture-phase routing finds the caption
        # under the pointer, so a click anywhere on the strip reaches it
        # (design/grouping.md D14). The scroller sits above the column view,
        # whose own click controllers claim right clicks first.
        self._install_group_clicks(self._scroller)

    @property
    def widget(self) -> Gtk.Widget:
        return self._overlay

    def render(self, sections: Sequence[Section]) -> None:
        self._read_menu_state(sections)
        rows: list[ListingItem | GroupRow] = []
        for section in sections:
            if section.header is not None:
                rows.append(
                    GroupRow(
                        section.key or "",
                        section.header,
                        section.stats,
                        section.collapsed,
                        others_collapsible=self._others_collapsible,
                        any_expanded=self._any_expanded,
                        any_collapsed=self._any_collapsed,
                    )
                )
                if section.collapsed:
                    continue

            rows.extend(section.items)

        self.store.splice(0, self.store.get_n_items(), rows)

    def _position_of_path(self, path: str) -> int | None:
        for position in range(self.store.get_n_items()):
            row = self.store.get_item(position)
            if isinstance(row, ListingItem) and row.path == path:
                return position

        return None

    def _position_of_group(self, key: str) -> int | None:
        # A collapsed group keeps its caption row, so the reveal reaches it too
        # (design/group-outline.md §3).
        for position in range(self.store.get_n_items()):
            row = self.store.get_item(position)
            if isinstance(row, GroupRow) and row.key == key:
                return position

        return None

    def _caption_widget(self, key: str) -> Gtk.Widget | None:
        return self._caption_near_edge(
            lambda widget: isinstance(widget, GroupHeader) and widget.key == key
        )

    def _reading_edge(self) -> float:
        # The sticky column header covers the top of the viewport, so the
        # reading edge of the content sits below it, not at the top.
        return float(self._header_height())

    def visible_paths(self) -> tuple[str, ...]:
        """Rows in table order; a group caption is not an item and has no path."""
        return tuple(
            row.path
            for row in (
                self.store.get_item(position)
                for position in range(self.store.get_n_items())
            )
            if isinstance(row, ListingItem)
        )

    def _clears_selection_at(self, x: float, y: float) -> bool:
        """A press in the column-header band is not a click on empty space."""
        del x
        return y > self._header_height()

    def _scroll_to_position(self, position: int) -> None:
        # The table's column argument comes before the flags in GTK's binding,
        # so ``None`` names "the first visible column".
        self._column_view.scroll_to(position, None, Gtk.ListScrollFlags.NONE)

    def _add_name_column(self, title: str) -> None:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", _setup_name)
        factory.connect("bind", self._bind_name_row)
        column = Gtk.ColumnViewColumn.new(title, factory)
        column.set_expand(True)
        self._column_view.append_column(column)

    def _add_numeric_column(
        self,
        title: str,
        getter: Callable[[ListingItem], str],
        *,
        base_width: int,
        key: str,
        tooltip: Callable[[ListingItem], str | None] | None = None,
    ) -> None:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", _setup_numeric, key == "date")
        factory.connect("bind", self._bind_numeric_row, getter, tooltip)
        column = Gtk.ColumnViewColumn.new(title, factory)
        # Fixed widths from the design table: the automatic measure would clip
        # the date column as soon as the UI font grows.
        column.set_fixed_width(px(base_width))
        self._width_columns[key] = column
        self._column_view.append_column(column)

    def _install_column_resize(self) -> None:
        """Resize by dragging an edge between two adjacent columns.

        The dragged edge follows the pointer and the two columns adjacent to it
        trade width: the left one grows by the offset, the right one shrinks by
        the same amount, so the outer edges of the pair stay put (owner
        decision on #27). «Имя» is the expanding column and has no stored
        width, so «Имя»/«Размер» moves only «Размер»; «Размер»/«Дата» moves
        both.
        """
        drag = Gtk.GestureDrag()
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag.connect("drag-begin", self._on_resize_begin)
        drag.connect("drag-update", self._on_resize_update)
        drag.connect("drag-end", self._on_resize_end)
        self._column_view.add_controller(drag)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_pointer_motion)
        motion.connect("leave", self._on_pointer_left)
        self._column_view.add_controller(motion)

    def _resize_boundaries(self) -> list[tuple[float, str]]:
        """Draggable edges in view coordinates, with the column on their right.

        The column view's first child is the header band; its visible children
        are one title per visible column. Their bounds give the edges without
        depending on ``Gtk.ColumnViewColumn`` having a public allocation API.
        """
        header = self._column_view.get_first_child()
        if header is None or not self._column_view.get_mapped():
            return []

        model = self._column_view.get_columns()
        visible = [
            model.get_item(index)
            for index in range(model.get_n_items())
            if model.get_item(index).get_visible()
        ]
        titles = []
        child = header.get_first_child()
        while child is not None:
            if (
                child.get_visible()
                and child.get_mapped()
                and child.get_width() > 0
                and child.get_root() is not None
            ):
                titles.append(child)
            child = child.get_next_sibling()
        if len(titles) != len(visible):
            return []

        keys = {column: key for key, column in self._width_columns.items()}
        boundaries = []
        for index, title in enumerate(titles[:-1]):
            key = keys.get(visible[index + 1])
            if key is None:
                continue

            found, rect = title.compute_bounds(self._column_view)
            if found:
                boundaries.append((rect.origin.x + rect.size.width, key))

        return boundaries

    def _resize_target(self, x: float, y: float) -> str | None:
        """The edge under the pointer, in the header, as a column key."""
        if y > self._header_height():
            return None

        for edge, key in self._resize_boundaries():
            if abs(x - edge) <= _RESIZE_HANDLE:
                return key

        return None

    def _header_height(self) -> int:
        header = self._column_view.get_first_child()

        return 0 if header is None else header.get_height()

    def _on_resize_begin(self, gesture: Gtk.GestureDrag, x: float, y: float) -> None:
        key = self._resize_target(x, y)
        if key is None:
            return

        self._resize_key = key
        self._resize_size_start = self._width_columns["size"].get_fixed_width()
        self._resize_date_start = self._width_columns["date"].get_fixed_width()
        self._resize_base = None
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _on_resize_update(
        self, _gesture: Gtk.GestureDrag, offset_x: float, _offset_y: float
    ) -> None:
        if not self._resize_key:
            return

        if self._resize_base is None:
            self._resize_base = offset_x

        offset = round(offset_x - self._resize_base)
        size = self._width_columns["size"]
        date = self._width_columns["date"]

        if self._resize_key == "size":
            # «Имя»/«Размер»: the expanding name grows, «Размер» shrinks.
            size.set_fixed_width(_clamp_width("size", self._resize_size_start - offset))
        else:
            # «Размер»/«Дата»: «Размер» grows, «Дата» shrinks.
            new_size, new_date = _split_widths(
                self._resize_size_start, self._resize_date_start, offset
            )
            size.set_fixed_width(new_size)
            date.set_fixed_width(new_date)

        self._on_column_widths(self._column_widths())

    def _on_resize_end(
        self, _gesture: Gtk.GestureDrag, _offset_x: float, _offset_y: float
    ) -> None:
        self._resize_key = ""
        self._resize_base = None

    def _on_pointer_motion(
        self, _controller: Gtk.EventControllerMotion, x: float, y: float
    ) -> None:
        self._show_resize_cursor(self._resize_target(x, y) is not None)

    def _on_pointer_left(self, _controller: Gtk.EventControllerMotion) -> None:
        self._show_resize_cursor(False)

    def _show_resize_cursor(self, shown: bool) -> None:
        if shown == self._cursor_handle:
            return

        self._cursor_handle = shown
        if shown:
            self._column_view.set_cursor_from_name("col-resize")
        else:
            self._column_view.set_cursor(None)

    def apply_column_widths(self, widths: ColumnWidths) -> None:
        """Set both numeric widths from the shared snapshot.

        While a drag is in progress this view owns the exact device pixels: the
        snapshot is rounded to the base grid, and applying it back mid-drag
        would move the edge under the pointer at fractional scales (issue #30).
        The window still stores the snapshot for the other tabs and for saving.
        """
        if self._resize_key:
            return

        self._width_columns["size"].set_fixed_width(px(widths.size))
        self._width_columns["date"].set_fixed_width(px(widths.date))

    def _column_widths(self) -> ColumnWidths:
        """The current widths on the compact grid, as they will be stored."""
        return ColumnWidths(
            size=to_base(self._width_columns["size"].get_fixed_width()),
            date=to_base(self._width_columns["date"].get_fixed_width()),
        )

    def _activate_row(self, _view: Gtk.ColumnView, position: int) -> None:
        row = self.store.get_item(position)
        if not isinstance(row, ListingItem):
            return

        self._on_activate(row)

    def _bind_name_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        cell = item.get_child()
        cell.bind(
            item.get_item(),
            on_group_action=self._on_group_action,
            on_header=self._remember_header,
        )
        self.mark_selection(cell)

    def _bind_numeric_row(
        self,
        _factory: Gtk.SignalListItemFactory,
        item: Gtk.ListItem,
        getter: Callable[[ListingItem], str],
        tooltip: Callable[[ListingItem], str | None] | None,
    ) -> None:
        cell = item.get_child()
        cell.bind(item.get_item(), getter, tooltip)
        self.mark_selection(cell)

    def _remember_header(self, key: str, header: GroupHeader) -> None:
        self._headers[key] = header

    def _group_for_node(self, node: Gtk.Widget) -> GroupHeader | None:
        """A strip's number cell carries only the key: resolve it to the caption."""
        if isinstance(node, _NumericCell) and node.group_key is not None:
            return self._headers.get(node.group_key)
        return super()._group_for_node(node)


def _setup_name(
    _factory: Gtk.SignalListItemFactory,
    item: Gtk.ListItem,
) -> None:
    cell = _NameCell()
    # The row's two outer cells close the current-item outline: every cell
    # draws its top and bottom edge, only the first and the last draw a side.
    cell.add_css_class(_FIRST_CELL)
    item.set_child(cell)


class _NumericCell(Gtk.Label):
    """A size/date cell; on a group strip it is empty but still interactive.

    It keeps the group key so a right click anywhere on the strip finds the
    caption's menu (design/grouping.md D14).
    """

    __gtype_name__ = "VolnaNumericCell"

    def __init__(self) -> None:
        super().__init__(xalign=1)
        self.set_ellipsize(Pango.EllipsizeMode.END)
        self.add_css_class("volna-dt-num")
        self.group_key: str | None = None
        install_tooltip(self)

    def bind(
        self,
        row: ListingItem | GroupRow,
        getter: Callable[[ListingItem], str],
        tooltip: Callable[[ListingItem], str | None] | None = None,
    ) -> None:
        self.volna_item = row if isinstance(row, ListingItem) else None
        if isinstance(row, GroupRow):
            # An empty cell that still joins the strip: same background and
            # height, and a right click target.
            if not self.has_css_class(_GROUP_CELL):
                self.add_css_class(_GROUP_CELL)
            self.group_key = row.key
            set_tooltip(self, None)
            if self.get_text():
                self.set_text("")
            return

        if self.has_css_class(_GROUP_CELL):
            self.remove_css_class(_GROUP_CELL)
        self.group_key = None
        text = getter(row)
        if self.get_text() != text:
            self.set_text(text)
        set_tooltip(self, tooltip(row) if tooltip is not None else None)


def _setup_numeric(
    _factory: Gtk.SignalListItemFactory,
    item: Gtk.ListItem,
    last: bool,
) -> None:
    cell = _NumericCell()
    if last:
        cell.add_css_class(_LAST_CELL)
    item.set_child(cell)
