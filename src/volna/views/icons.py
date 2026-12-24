"""«Значки» — a virtualized grid of tiles, optionally split into groups.

The flat listing keeps the :class:`Gtk.GridView` path (design/view-modes.md
D5). Date grouping switches to a vertical :class:`Gtk.ListView` whose model
holds whole rows — a group caption or one band of tiles — so GTK still
virtualizes and a 100k-entry catalog never materialises a widget per entry
(design/grouping.md D6).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")

gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango  # noqa: E402

from ..display import (  # noqa: E402
    ColumnWidths,
    GroupAction,
    ViewMode,
    ViewSettings,
    tile_icon_size,
)
from ..size import px  # noqa: E402
from ..thumbnails import Thumbnailer  # noqa: E402
from ..transfer_dnd import DragSession  # noqa: E402
from .base import ItemPress, ListingView, Section  # noqa: E402
from .group_header import GroupHeader  # noqa: E402
from .item import ListingItem  # noqa: E402
from .name_label import NameLabel  # noqa: E402
from .preview import show as show_preview  # noqa: E402
from .tooltip import install_tooltip, set_tooltip  # noqa: E402

# ``GtkGridView:max-columns`` is both a layout cap and the multiplier of its
# row pool (``30 * cap + 2 * cap + 1``). The flat grid therefore keeps the cap
# at the number of columns its width can show (``_on_grid_width``): 64 columns
# kept ~2050 live tiles and rebound ~130 of them per scroll tick (issue #41).

# Tile width and gap from the mockup's ``repeat(auto-fill, minmax(150px,
# 178px))`` grid (04-components §6.2). Grouped rows are chunked to ``N`` tiles:
# ``N = floor((band_width + gap) / (_TILE_MIN + gap))``, and the tiles get the
# width that fits, clamped to the design range (grouping.md D6).
_TILE_MIN = px(150)
_TILE_MAX = px(178)
# «Показывать имена целиком» (design/decisions/view/name-ellipsis.md): the tile grows
# in width first, to this ceiling, and only then in height (the name gets four
# lines instead of two). The grid stays equal-width, so the packing step uses
# the ceiling too: a full-names band holds fewer, wider tiles.
_TILE_FULL_MAX = px(240)
_GAP = px(6)


class IconsRow(GObject.Object):
    """One row of the grouped listing (a GObject for the typed ``ListStore``)."""

    __gtype_name__ = "VolnaIconsRow"


class HeaderRow(IconsRow):
    """A group caption row: the date title and the group summary (28 px)."""

    __gtype_name__ = "VolnaIconsHeaderRow"

    def __init__(self, key: str, label: str, stats: str, collapsed: bool) -> None:
        super().__init__()
        self.key = key
        self.label = label
        self.stats = stats
        self.collapsed = collapsed
        self.position = 0


class TileRow(IconsRow):
    """One band of at most ``N`` equal-width tiles."""

    __gtype_name__ = "VolnaIconsTileRow"

    def __init__(self, items: tuple[ListingItem, ...]) -> None:
        super().__init__()
        self.items = items
        self.position = 0


class TileBand(Gtk.Widget):
    """One band of fixed-width tiles.

    GTK has only a *minimum* width request, so a band built from a ``Gtk.Box``
    would freeze the ListView's minimum width at the band's current width and
    the window could never shrink (no re-chunk). This widget therefore reports
    a zero minimum width and allocates its tiles by hand: the natural width is
    the design's tile width times the tiles in the row (design/grouping.md D6).

    The tiles are parented by hand, so the band releases them itself: when it
    leaves a rooted tree (:meth:`do_unroot`, the common path) and when GTK
    disposes it (:meth:`_on_destroy`, the backstop for a band that was never
    rooted). GTK releases no children of a custom widget, and a leftover child
    makes it warn on finalization while leaking the tile. The view keeps a band
    while its row stays in the ListView pool and releases it only when the row
    is rebound to another shape or dropped; a released band is not re-used.

    ``count`` is the row's shape (how many tiles the band represents), not the
    number of widgets it currently holds: the ListView pools ~200 rows and
    measures every band on each layout pass, but only the handful it maps is
    ever painted. The view therefore creates only one tile here — enough to
    measure the uniform tile height — and materialises the rest when the row
    is on screen. Measuring a band is then O(1): it measures the template, not
    the row's tiles.
    """

    __gtype_name__ = "VolnaTileBand"

    def __init__(self, *, tile_width: int, count: int) -> None:
        super().__init__()
        self._tiles: list[Gtk.Widget] = []
        self._count = count
        self._tile_width = tile_width
        self.set_halign(Gtk.Align.START)
        self.set_valign(Gtk.Align.START)
        self.connect("destroy", self._on_destroy)

    @property
    def count(self) -> int:
        return self._count

    def append(self, tile: Gtk.Widget) -> None:
        tile.set_parent(self)
        self._tiles.append(tile)
        self.queue_resize()

    def release(self) -> None:
        """Unparent every tile; a released band must not be re-used afterwards."""
        child = self.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            child.unparent()
            child = following

        self._tiles.clear()

    def set_tile_width(self, tile_width: int) -> None:
        if tile_width == self._tile_width:
            return

        self._tile_width = tile_width
        self.queue_resize()

    def do_unroot(self) -> None:
        # The prompt path: the view takes the band out of a rooted tree as soon
        # as the ListView discards its row, and the tiles must go with it then,
        # not at the next Python cycle-GC pass (the destroy handler below holds
        # the band in a reference cycle until then).
        self.release()
        Gtk.Widget.do_unroot(self)

    def _on_destroy(self, *_args: object) -> None:
        # The guaranteed path: GTK emits destroy from gtk_widget_dispose for
        # every widget, including one that was never rooted (unroot only comes
        # to rooted widgets) or is disposed during teardown. Children parented
        # by hand have no container to release them, and GObject's ``dispose``
        # — the usual place for that — cannot be overridden from Python; a band
        # finalized with a leftover child makes GTK warn and leaks the tile.
        self.release()

    def do_measure(self, orientation: int, for_size: int) -> tuple[int, int, int, int]:
        if orientation == Gtk.Orientation.HORIZONTAL:
            natural = self._count * self._tile_width + max(0, self._count - 1) * _GAP
            return 0, natural, -1, -1

        height = 0
        for tile in self._tiles:
            _minimum, natural, _minimum_baseline, _natural_baseline = tile.measure(
                Gtk.Orientation.VERTICAL, self._tile_width
            )
            height = max(height, natural)

        return height, height, -1, -1

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        x = 0
        for tile in self._tiles:
            if not tile.get_visible():
                continue

            # A band that no longer fits (the ListView allocates the previous
            # rows once more between a resize and the idle re-chunk) is clipped
            # by the scroller instead of squeezing the tiles below the design
            # width: a tile narrower than its CSS padding makes GTK measure and
            # allocate the padded children with negative sizes (#9).
            transform = Gsk.Transform.new().translate(Graphene.Point().init(x, 0))
            tile.allocate(self._tile_width, height, -1, transform)
            x += self._tile_width + _GAP


class IconsView(ListingView):
    """A vertically scrolling listing: a flat grid or grouped tile bands."""

    mode = ViewMode.ICONS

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
            thumbnails=thumbnails,
            dnd=dnd,
            on_drag=on_drag,
            drop_directory=drop_directory,
        )

        # Content zoom: the tile icon is the visible size of the grid. The
        # views are re-rendered on a settings change, so the value is read at
        # tile build/fill time (design/decisions/view/content-zoom.md).
        self._tile_icon = px(tile_icon_size(self._settings.zoom))
        # The flat grid keeps its ListingItem objects across a render, so a
        # splice with the same items does not bind the tiles again. Settings
        # read at fill time need an explicit unbind/rebind instead.
        self._flat_rebind = False

        self._grid_store = Gio.ListStore.new(ListingItem)
        grid_factory = Gtk.SignalListItemFactory()
        grid_factory.connect("setup", self._setup_flat_tile)
        grid_factory.connect("bind", self._bind_flat_tile)

        self._grid = _IconsGridView(
            on_width=self._on_grid_width,
            model=Gtk.NoSelection(model=self._grid_store),
            factory=grid_factory,
        )
        self._grid.add_css_class("volna-icons-grid")
        self._grid.connect("activate", self._activate_tile)

        self._rows = Gio.ListStore.new(IconsRow)
        rows_factory = Gtk.SignalListItemFactory()
        rows_factory.connect("setup", _setup_row)
        rows_factory.connect("bind", self._bind_row)

        self._list = _IconsListView(
            on_width=self._on_width_changed,
            model=Gtk.NoSelection(model=self._rows),
            factory=rows_factory,
        )
        self._list.add_css_class("volna-icons-list")
        self._list.set_show_separators(False)

        self._scroller = Gtk.ScrolledWindow(vexpand=True)
        self._scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroller.set_child(self._grid)
        self._overlay = self._install_band(self._scroller)
        # A ListView claims right clicks before they reach a row widget, so the
        # caption clicks are routed from above it (design/grouping.md D14).
        self._install_group_clicks(self._scroller)

        # ``store`` is the model of the visible presentation: tiles when flat,
        # rows (captions + tile bands) when grouped. Tests and the tab read it.
        self.store = self._grid_store
        self._sections: tuple[Section, ...] = ()
        self._grouped = False
        self._columns = _columns_for(0)
        self._tile_width = _TILE_MIN
        self._width = 0
        self._rechunk_scheduled = False
        self._reflow_held = False
        self._fill_scheduled = False
        self._fresh_layout = False

    @property
    def widget(self) -> Gtk.Widget:
        return self._overlay

    def _setup_flat_tile(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        item.set_child(_make_tile(self._tile_icon))

    def apply(self, settings: ViewSettings) -> None:
        """Adopt the content zoom; the tab re-renders the tiles afterwards."""
        previous = self._settings
        super().apply(settings)
        self._tile_icon = px(tile_icon_size(settings.zoom))
        if (
            previous.show_thumbnails != settings.show_thumbnails
            or previous.zoom != settings.zoom
        ):
            self._flat_rebind = True

    def hold_reflow(self) -> None:
        self._reflow_held = True

    def release_reflow(self) -> None:
        if not self._reflow_held:
            return

        self._reflow_held = False
        self._schedule_rechunk()

    @property
    def _show_full_names(self) -> bool:
        return self._settings.show_full_names

    def render(self, sections: Sequence[Section]) -> None:
        self._sections = tuple(sections)
        self._read_menu_state(sections)

        # «Показывать имена целиком» needs the width-driven bands: the flat
        # ``GtkGridView`` stretches its tiles to whatever the band gives, and a
        # 240 px ceiling cannot be expressed there (design/decisions/view/name-ellipsis.md).
        if self._show_full_names or any(
            section.header is not None for section in sections
        ):
            self._render_bands()
            return

        self._render_flat()

    def visible_paths(self) -> tuple[str, ...]:
        """Tiles in reading order: bands top to bottom, tiles left to right."""
        if self._grouped:
            return tuple(
                item.path
                for row in (
                    self._rows.get_item(position)
                    for position in range(self._rows.get_n_items())
                )
                if isinstance(row, TileRow)
                for item in row.items
            )

        return tuple(
            item.path
            for item in (
                self._grid_store.get_item(position)
                for position in range(self._grid_store.get_n_items())
            )
            if item is not None
        )

    def _position_of_path(self, path: str) -> int | None:
        if self._grouped:
            for position in range(self._rows.get_n_items()):
                row = self._rows.get_item(position)
                if isinstance(row, TileRow) and any(
                    item.path == path for item in row.items
                ):
                    return position

            return None

        for position in range(self._grid_store.get_n_items()):
            item = self._grid_store.get_item(position)
            if item is not None and item.path == path:
                return position

        return None

    def _position_of_group(self, key: str) -> int | None:
        # The flat grid has no captions at all, so the reveal is a no-op there
        # (design/group-outline.md §3).
        if not self._grouped:
            return None

        for position in range(self._rows.get_n_items()):
            row = self._rows.get_item(position)
            if isinstance(row, HeaderRow) and row.key == key:
                return position

        return None

    def _caption_widget(self, key: str) -> Gtk.Widget | None:
        return self._caption_near_edge(
            lambda widget: isinstance(widget, GroupHeader) and widget.key == key
        )

    def _scroll_to_position(self, position: int) -> None:
        if self._grouped:
            self._list.scroll_to(position, Gtk.ListScrollFlags.NONE)
        else:
            self._grid.scroll_to(position, Gtk.ListScrollFlags.NONE)

    # -- flat -----------------------------------------------------------------

    def _render_flat(self) -> None:
        """One unnamed section: the unchanged ``GtkGridView`` of tiles."""
        self._grouped = False
        self._fresh_layout = False
        self.store = self._grid_store
        # The grouped rows would keep every item alive while unused.
        self._rows.splice(0, self._rows.get_n_items(), [])

        items = [item for section in self._sections for item in section.items]
        self._show_widget(self._grid)
        if self._flat_rebind:
            self._flat_rebind = False
            self._grid_store.splice(0, self._grid_store.get_n_items(), [])
        self._grid_store.splice(0, self._grid_store.get_n_items(), items)

    def _activate_tile(self, _grid: Gtk.GridView, position: int) -> None:
        item = self._grid_store.get_item(position)
        if item is not None:
            self._on_activate(item)

    def _bind_flat_tile(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        tile = item.get_child()
        tile.volna_item = item.get_item()
        _fill_tile(
            tile,
            item.get_item(),
            full_names=self._show_full_names,
            thumbnails=self._previews,
            icon_size=self._tile_icon,
        )
        self.mark_selection(tile)

    # -- bands ----------------------------------------------------------------

    def _render_bands(self) -> None:
        """Sections as width-driven rows: optional captions plus tile bands.

        Used for grouped listings and, with full names on, for the flat one as
        well: a caption row appears only when the section carries a header.
        """
        self._grouped = True
        # Without an allocated width the first band layout is still unknown:
        # keeping a reading position there would scroll the first caption away.
        # A re-render in a sized window knows its width, so later re-chunks keep
        # the anchor instead of being treated as the first layout forever.
        self._fresh_layout = self._band_width() <= 0
        self.store = self._rows
        # The flat tiles would keep every item alive while unused.
        self._grid_store.splice(0, self._grid_store.get_n_items(), [])

        band_width = self._band_width()
        self._columns = _columns_for(band_width, full_names=self._show_full_names)
        self._tile_width = _tile_width_for(
            band_width, self._columns, full_names=self._show_full_names
        )
        self._show_widget(self._list)
        self._rows.splice(0, self._rows.get_n_items(), self._build_rows())

    def _band_width(self) -> int:
        """The width available to the rows: the latest reported width first.

        The list is not allocated yet on the first grouped render, while the
        scroller usually is (the flat grid was on screen) — using it avoids
        chunking the whole listing into single-tile bands first. During a resize
        the allocation vfunc has already reported the new width, while
        ``get_width()`` can still be the previous one; preferring the reported
        value keeps a re-chunk from laying out the old column count once more.
        """
        return self._width or self._list.get_width() or self._scroller.get_width()

    def _build_rows(self) -> list[IconsRow]:
        rows: list[IconsRow] = []
        for section in self._sections:
            if not section.items:
                continue

            if section.header is not None:
                rows.append(
                    HeaderRow(
                        section.key or "",
                        section.header,
                        section.stats,
                        section.collapsed,
                    )
                )
                if section.collapsed:
                    # A collapsed group is its caption row only
                    # (design/grouping.md D13); the count still says what is
                    # inside.
                    continue

            for start in range(0, len(section.items), self._columns):
                band = section.items[start : start + self._columns]
                rows.append(TileRow(band))

        for position, row in enumerate(rows):
            row.position = position

        return rows

    def _show_widget(self, widget: Gtk.Widget) -> None:
        if self._scroller.get_child() is not widget:
            self._scroller.set_child(widget)

    def _bind_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        row = item.get_item()
        box = item.get_child()
        # The widget keeps its row: the anchor of the reading position is read
        # back from the materialised children on a re-chunk (see _top_row).
        box.icon_row = row

        if isinstance(row, HeaderRow):
            self._bind_header(box, row)
            return

        # The ListView recycles the row widget, so keep its band and tiles: a
        # fresh band, seven tiles and seven gestures per bind were the cost of a
        # scroll tick on a 6000-file catalog (issue #41). A band is rebuilt only
        # when the row itself changes shape or the number of tiles changes.
        #
        # A bind is not a map: the ListView pools ~200 rows and binds all of
        # them after a re-chunk, while a handful is on screen. The band is
        # created with one template tile so it can measure the uniform tile
        # height; the remaining tiles appear when the row is filled for the
        # screen. Creating seven widgets per pooled row made one re-chunk cost
        # ~1400 tiles, all measured on every layout pass.
        band = box.get_first_child()
        created = not isinstance(band, TileBand) or band.count != len(row.items)
        if created:
            _clear(box)
            band = TileBand(tile_width=self._tile_width, count=len(row.items))
            box.append(band)
            if row.items:
                band.append(self._new_tile())

        band.set_tile_width(self._tile_width)
        if not getattr(box, "volna_map_connected", False):
            box.connect("map", self._on_row_map)
            box.volna_map_connected = True

        # The ListView binds ~24 pooled rows per scroll tick, but only the
        # visible ones need their text and icons refreshed; an unmapped row
        # keeps the previous content (same row height) until it maps. Filling
        # every bound row was the remaining scroll cost (issue #41). A row
        # rebound while already mapped (a scroll tick reuses visible rows in
        # place) does not emit map again, so schedule the fill directly.
        box.volna_filled = False
        if box.get_mapped():
            self._schedule_fill()

    def _on_row_map(self, box: Gtk.Widget) -> None:
        if isinstance(getattr(box, "icon_row", None), TileRow):
            self._schedule_fill()

    def _schedule_fill(self) -> None:
        """Fill the rows that survive the layout, not every row that mapped.

        A model splice maps the whole ListView pool (~200 rows) before layout;
        only the handful the layout keeps mapped is on screen. Creating tiles
        and content at map time therefore paid for all 200 rows on every
        re-chunk. The idle runs after the layout, when the pool has
        unmapped the off-screen rows, and fills just the visible ones.
        """
        if self._fill_scheduled:
            return

        self._fill_scheduled = True
        GLib.idle_add(self._fill_visible)

    def _fill_visible(self) -> bool:
        self._fill_scheduled = False
        child = self._list.get_first_child()
        while child is not None:
            # The list parents a GtkListItemWidget; the row box it wraps is
            # where the factory keeps the band and ``icon_row``.
            box = child.get_first_child()
            row = getattr(box, "icon_row", None)
            if (
                isinstance(row, TileRow)
                and child.get_mapped()
                and not getattr(box, "volna_filled", False)
            ):
                self._fill_row(box, row)

            child = child.get_next_sibling()

        return False

    def _fill_row(self, box: Gtk.Widget, row: TileRow) -> None:
        if getattr(box, "volna_filled", False):
            return

        band = box.get_first_child()
        if not isinstance(band, TileBand):
            return

        # The band carries one template tile until its row is actually on
        # screen; materialise the rest now.
        while len(band._tiles) < len(row.items):
            band.append(self._new_tile())

        for tile, entry in zip(band._tiles, row.items, strict=True):
            tile.volna_item = entry
            _fill_tile(
                tile,
                entry,
                full_names=self._show_full_names,
                thumbnails=self._previews,
                icon_size=self._tile_icon,
            )
            self.mark_selection(tile)

        box.volna_filled = True

    def _bind_header(self, box: Gtk.Box, row: HeaderRow) -> None:
        """Reuse the caption unless the recycled widget carries another group."""
        header = box.get_first_child()
        if not isinstance(header, GroupHeader) or header.key != row.key:
            # The key is the caption's identity (it routes the group menu), so a
            # widget recycled for another group is rebuilt rather than relabelled.
            _clear(box)
            header = GroupHeader(row.key)
            header.add_css_class("volna-icons-head")
            header.set_action(self._on_group_action)
            box.append(header)

        header.set_caption(row.label, row.stats)
        header.set_collapsed(row.collapsed)
        header.set_menu_state(
            others_collapsible=self._others_collapsible,
            any_expanded=self._any_expanded,
            any_collapsed=self._any_collapsed,
        )
        self._headers[row.key] = header

    def _new_tile(self) -> Gtk.Widget:
        """A tile with one double-click handler that follows its current item."""
        tile = _make_tile(self._tile_icon)
        # A row holds several tiles, so the row-level ``activate`` cannot say
        # which one was opened: each tile gets its own handler. A reused tile
        # must open the item it shows now, not the one it was created with, so
        # the handler reads ``volna_item`` instead of closing over an entry.
        click = Gtk.GestureClick()
        click.connect("pressed", self._on_tile_pressed)
        tile.add_controller(click)
        return tile

    def _on_tile_pressed(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        _x: float,
        _y: float,
    ) -> None:
        if n_press != 2:
            return

        item = getattr(gesture.get_widget(), "volna_item", None)
        if item is not None:
            self._on_activate(item)

    # -- width-driven re-chunking ---------------------------------------------

    def _on_grid_width(self, width: int) -> None:
        """Keep the flat grid's column cap at what its width can show.

        ``GtkGridView:max-columns`` sizes the row pool as ``32 * cap + 1``, so a
        fixed 64-column ceiling kept ~2050 live tiles and rebound ~130 per
        scroll tick (issue #41). The cap does not change the layout as long as
        it is not below the actual column count, and :func:`_columns_for` never
        is: it packs by the design minimum, not by the wider measured tile.
        """
        if width <= 0:
            return

        columns = _columns_for(width)
        if columns != self._grid.get_max_columns():
            self._grid.set_max_columns(columns)

    def _on_width_changed(self, width: int) -> None:
        self._width = width
        # The panel reveal resizes the editor over a few frames; laying out
        # every intermediate column count misses the animation's deadline.
        # The final width is re-chunked by release_reflow().
        if self._reflow_held or not self._grouped or width <= 0:
            return

        if _columns_for(width, full_names=self._show_full_names) == self._columns:
            return

        self._schedule_rechunk()

    def _schedule_rechunk(self) -> None:
        if self._rechunk_scheduled:
            return

        self._rechunk_scheduled = True
        GLib.idle_add(self._rechunk)

    def _rechunk(self) -> bool:
        self._rechunk_scheduled = False
        if not self._grouped:
            return False

        columns = _columns_for(self._band_width(), full_names=self._show_full_names)
        if columns == self._columns:
            return False

        # The first layout only learns the widget width; there is no reading
        # position to keep yet, and anchoring would scroll the first caption off.
        # At the very top there is nothing to keep either: a re-chunk must leave
        # the first caption visible instead of pinning the first tile row.
        anchor = None
        if not self._fresh_layout and self._scroll_offset() > 0:
            anchor = self._first_visible_item()

        self._fresh_layout = False
        self._columns = columns
        self._tile_width = _tile_width_for(
            self._band_width(), columns, full_names=self._show_full_names
        )
        self._rows.splice(0, self._rows.get_n_items(), self._build_rows())

        if anchor is not None:
            # After the splice GTK lays the new rows out on the next frame;
            # scrolling in an idle keeps the anchor in view (approximation:
            # ``scroll_to`` brings the row into view, it does not pin it to the
            # top, because this GTK build has no ALIGN_TOP scroll flag).
            GLib.idle_add(self._scroll_to_item, anchor)

        return False

    def _scroll_offset(self) -> float:
        adjustment = self._scroller.get_vadjustment()
        if adjustment is None:
            return 0.0

        return adjustment.get_value()

    def _scroll_to_item(self, item: ListingItem) -> bool:
        position = self._row_position(item)
        if position is None:
            return False

        self._list.scroll_to(position, Gtk.ListScrollFlags.NONE)
        return False

    def _row_position(self, item: ListingItem) -> int | None:
        for position in range(self._rows.get_n_items()):
            row = self._rows.get_item(position)
            if isinstance(row, TileRow) and any(
                candidate is item for candidate in row.items
            ):
                return position

        return None

    def _first_visible_item(self) -> ListingItem | None:
        """The first item the user is reading: top row's first tile."""
        row = self._top_row()
        if row is None:
            return self._first_item_by_offset()

        if isinstance(row, TileRow):
            return row.items[0] if row.items else None

        following = row.position + 1
        if following >= self._rows.get_n_items():
            return None

        next_row = self._rows.get_item(following)
        if isinstance(next_row, TileRow) and next_row.items:
            return next_row.items[0]

        return None

    def _top_row(self) -> HeaderRow | TileRow | None:
        """The materialised row overlapping the top edge of the viewport."""
        if not self._list.get_mapped():
            return None

        height = self._list.get_height()
        if height <= 0:
            return None

        best: tuple[float, HeaderRow | TileRow] | None = None
        child = self._list.get_first_child()
        while child is not None:
            # Pool widgets that are not on screen stay unmapped and keep stale
            # bounds; only a mapped child still parented to the list is a
            # reading position. Check that before compute_bounds: a disposed
            # pool widget makes GTK assert in gtk_widget_compute_point.
            if (
                not child.get_mapped()
                or child.get_parent() is not self._list
                or child.get_root() is None
            ):
                child = child.get_next_sibling()
                continue

            place = child.compute_bounds(self._list)
            row = getattr(child.get_first_child(), "icon_row", None)
            if place[0] and row is not None:
                top = place[1].get_y()
                bottom = top + place[1].get_height()
                if bottom > 0 and top < height and (best is None or top < best[0]):
                    best = (top, row)

            child = child.get_next_sibling()

        return None if best is None else best[1]

    def _first_item_by_offset(self) -> ListingItem | None:
        """Fallback anchor before layout: the row under the scroll offset."""
        adjustment = self._scroller.get_vadjustment()
        if adjustment is None or adjustment.get_upper() <= 0:
            return None

        row_count = self._rows.get_n_items()
        if row_count == 0:
            return None

        share = adjustment.get_value() / adjustment.get_upper()
        position = min(row_count - 1, max(0, int(share * row_count)))

        for index in range(position, row_count):
            row = self._rows.get_item(index)
            if isinstance(row, TileRow) and row.items:
                return row.items[0]

        return None


class _IconsGridView(Gtk.GridView):
    """A ``GridView`` that reports its allocated width: the flat cap follows it.

    GTK 4 has no ``size-allocate`` signal, so the width is read in the vfunc
    (the same pattern as :class:`_IconsListView`). The cap is applied before
    the layout reads it: the same width is then a no-op, so there is no second
    allocation.
    """

    def __init__(self, *, on_width: Callable[[int], None], **kwargs: object) -> None:
        super().__init__(**kwargs)
        self._on_width = on_width
        self._width = 0

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        # Set the cap before the layout reads it: a cap applied afterwards only
        # queues another allocation, and GTK can keep the previous column count.
        if width != self._width:
            self._width = width
            self._on_width(width)

        Gtk.GridView.do_size_allocate(self, width, height, baseline)


class _IconsListView(Gtk.ListView):
    """A ``ListView`` that reports its allocated width: rows re-chunk on resize.

    GTK 4 has no ``size-allocate`` signal, so the width is read in the vfunc.
    """

    def __init__(self, *, on_width: Callable[[int], None], **kwargs: object) -> None:
        super().__init__(**kwargs)
        self._on_width = on_width
        self._width = 0

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        Gtk.ListView.do_size_allocate(self, width, height, baseline)
        if width == self._width:
            return

        self._width = width
        self._on_width(width)


def _columns_for(width: int, *, full_names: bool = False) -> int:
    """Tiles that fit into a band of ``width`` pixels (D6).

    In «показывать имена целиком» mode the packing step is the 240 px ceiling,
    so the tiles are laid out wider before the name is allowed more lines
    (design/decisions/view/name-ellipsis.md).
    """
    if width <= 0:
        return 1

    step = _TILE_FULL_MAX if full_names else _TILE_MIN
    return max(1, (width + _GAP) // (step + _GAP))


def _tile_width_for(width: int, columns: int, *, full_names: bool = False) -> int:
    """Tile width that fills the band within the design's width range.

    The range is 150..178 px normally and 150..240 px with full names: the tile
    grows in width first, and only names that still do not fit get more lines.
    """
    if width <= 0 or columns <= 0:
        return _TILE_MIN

    max_width = _TILE_FULL_MAX if full_names else _TILE_MAX
    available = width - (columns - 1) * _GAP
    return max(_TILE_MIN, min(max_width, available // columns))


def _setup_row(_factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
    row.set_valign(Gtk.Align.START)
    row.set_halign(Gtk.Align.FILL)
    # The bands relax the tiles' CSS min-width: a row's minimum width would
    # otherwise become the ListView's minimum and freeze the window's width
    # (design/grouping.md D6: rows re-chunk as the band gets narrower). The
    # matching `min-width: 0` rule lives in theme.css (D9).
    row.add_css_class("volna-icons-band")
    item.set_child(row)


def _clear(box: Gtk.Box) -> None:
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following


def _make_tile(icon_size: int) -> Gtk.Box:
    tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
    tile.add_css_class("volna-icons-tile")
    tile.set_halign(Gtk.Align.FILL)

    picture = Gtk.Image()
    picture.set_pixel_size(icon_size)
    picture.set_halign(Gtk.Align.CENTER)
    tile.append(picture)

    name = NameLabel()
    name.set_wrap(True)
    name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    # «Резать» mode: two lines with an ellipsis. ``_fill_tile`` raises the cap
    # to four lines while «показывать имена целиком» is on (D29).
    name.set_lines(2)
    name.set_justify(Gtk.Justification.CENTER)
    name.set_xalign(0.5)
    name.add_css_class("volna-icons-name")
    tile.append(name)

    size = Gtk.Label(xalign=0.5, ellipsize=Pango.EllipsizeMode.END)
    size.add_css_class("volna-icons-meta")
    install_tooltip(size)
    tile.append(size)

    date = Gtk.Label(xalign=0.5, ellipsize=Pango.EllipsizeMode.END)
    date.add_css_class("volna-icons-meta")
    tile.append(date)

    return tile


def _fill_tile(
    tile: Gtk.Widget,
    entry: ListingItem,
    *,
    full_names: bool,
    icon_size: int,
    thumbnails: Thumbnailer | None = None,
) -> None:
    picture, name, size, date = _children(tile)
    show_preview(picture, entry, thumbnails, size=icon_size)
    name.set_lines(4 if full_names else 2)
    name.set_name(entry.name)
    size.set_text(entry.size_text)
    set_tooltip(size, entry.size_tooltip)
    date.set_text(entry.date_text)


def _children(tile: Gtk.Widget) -> tuple[Gtk.Image, Gtk.Label, Gtk.Label, Gtk.Label]:
    picture = tile.get_first_child()
    name = picture.get_next_sibling()
    size = name.get_next_sibling()
    date = size.get_next_sibling()
    return picture, name, size, date
