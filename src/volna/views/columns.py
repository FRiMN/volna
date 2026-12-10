"""«Столбцы» — a horizontally scrolling list of columns (design/view-modes.md D5).

The model of the outer list holds *columns* (chunks of the listing), so GTK
virtualizes whole columns; a column's rows are plain widgets inside it and never
need their own virtualization. The number of rows is height-driven: whatever
does not fit the visible band continues in the next column to the right.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GLib, Gtk  # noqa: E402

from ..display import ColumnWidths, GroupAction, ViewMode  # noqa: E402
from ..size import px  # noqa: E402
from ..thumbnails import Thumbnailer  # noqa: E402
from .base import ListingView, Section  # noqa: E402
from .column_row import ColumnRow  # noqa: E402
from .column_widget import Column, ColumnGroup  # noqa: E402
from .item import ListingItem  # noqa: E402

# Rows per column until the first row is allocated and can be measured.
# The store must contain a column before the ListView lays out a row, and an
# empty view has nothing to measure; this provisional chunking is replaced by
# the measured, height-driven count on the next capacity check. Six is the
# mockup's perColumn (design/grouping.md D7): it keeps the provisional store
# small and the first frame plausible. It is not an estimate of the viewport.
BOOTSTRAP_ROWS_PER_COLUMN = 6

# The bottom panel's revealer slides for 120 ms. Re-chunking on every
# intermediate allocation rebuilds the ListView's items inside the animation
# and visibly stalls it, so a height change postpones the capacity check until
# allocations have been stable for this long.
_SETTLE_MS = 150

# The first allocation is not an animation: correct the bootstrap quickly.
_FIRST_CHECK_MS = 32

# Gap between two rows inside a column (the column box's spacing).
_ROW_GAP = px(2)

# Frames to wait for a mapped column to receive its bounds before giving up.
# The first idle after a map can run before the layout allocates the column.
_FILL_RETRIES = 3

# A wheel/touchpad notch pans the columns by this much (the mockup's band is a
# horizontally overflowing flex row, so any wheel axis is meant for it).
_WHEEL_STEP = px(100)


class ColumnsView(ListingView):
    """A horizontal, virtualized column list; ``render`` re-chunks the flat list."""

    mode = ViewMode.COLUMNS

    def __init__(
        self,
        *,
        on_activate: Callable[[ListingItem], None],
        on_group_action: Callable[[str, GroupAction], None] | None = None,
        on_column_widths: Callable[[ColumnWidths], None] | None = None,
        on_context: Callable[[ListingItem, float, float, bool], bool] | None = None,
        thumbnails: Thumbnailer | None = None,
    ) -> None:
        # The callback is stored contract-wide but unused here: «Столбцы» keep
        # static captions — collapsing groups is a «Подробности»/«Значки»
        # feature (design/grouping.md §12, owner decision 2026-11-17).
        super().__init__(
            on_activate=on_activate,
            on_group_action=on_group_action,
            on_column_widths=on_column_widths,
            on_context=on_context,
            thumbnails=thumbnails,
        )
        self.store = Gio.ListStore.new(ColumnGroup)
        self._sections: tuple[Section, ...] = ()
        self._rows_per_column = BOOTSTRAP_ROWS_PER_COLUMN
        self._capacity_source = 0
        self._capacity_attempts = 0

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_column)
        factory.connect("bind", self._bind_column)

        self._list = _ColumnsListView(
            on_height=self._on_height_changed,
            model=Gtk.NoSelection(model=self.store),
            factory=factory,
        )
        self._list.set_orientation(Gtk.Orientation.HORIZONTAL)
        self._list.add_css_class("volna-columns-list")
        # A tab can become visible at a size it never laid out while hidden;
        # re-measure when it appears so the height-driven chunking is current.
        self._list.connect("map", self._on_map)

        self._scroller = Gtk.ScrolledWindow(vexpand=True)
        # Horizontal scrolling is the mode's own; vertical stays automatic
        # because POLICY_NEVER would propagate the content's natural height
        # into the window (measured on GTK 4.14) instead of scrolling it.
        self._scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self._scroller.set_child(self._list)
        # The columns have no group captions, but right clicks on their rows
        # still go through the same item routing as the other modes.
        self._install_group_clicks(self._scroller)

        # Both wheel axes pan the columns horizontally: the listing flows
        # left to right, so a plain vertical wheel (or SHIFT/tilt horizontal)
        # must move it along its own axis instead of doing nothing. The capture
        # phase matters: GtkScrolledWindow has its own wheel handling in the
        # bubble phase, and without capturing first it would consume the event.
        self._wheel = Gtk.EventControllerScroll.new(
            Gtk.EventControllerScrollFlags.BOTH_AXES
        )
        self._wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self._wheel.connect("scroll", self._on_scroll)
        self._scroller.add_controller(self._wheel)

    @property
    def widget(self) -> Gtk.Widget:
        return self._scroller

    def render(self, sections: Sequence[Section]) -> None:
        """Split sections into columns that fit the visible band height."""
        self._sections = tuple(sections)
        self._rows_per_column = self._capacity()
        self._capacity_attempts = 0
        self._populate()
        # Rows may have been re-measured (density, full names): check again
        # once the next frame has laid them out.
        self._schedule_capacity_check(immediate=True)

    def _populate(self) -> None:
        groups = self._chunks()
        self.store.splice(0, self.store.get_n_items(), groups)

    def _chunks(self) -> list[ColumnGroup]:
        """Columns in reading order: top-to-bottom, then right.

        Grouped sections become one column per chunk, caption on the first;
        the flat listing keeps caption-less chunks.
        """
        groups: list[ColumnGroup] = []
        for section in self._sections:
            if not section.items:
                continue

            chunks = _split(section.items, self._rows_per_column)
            for index, chunk in enumerate(chunks):
                first = index == 0
                groups.append(
                    ColumnGroup(
                        chunk,
                        section.header if first else None,
                        section.stats if first else "",
                        count=len(section.items) if first else None,
                        continued=not first and section.header is not None,
                    )
                )

        return groups

    def _capacity(self) -> int:
        """Rows that fill the band.

        One row is measured after layout: the theme reserves two lines for the
        name so every row has the same height, and the row is the unit that
        must not fall below the visible band (issue #41). The count is not
        capped: a short column would leave the band's bottom empty, and a panel
        toggle or resize must re-chunk the listing.
        """
        row_height = self._measured_height("volna-col-item")
        if row_height <= 0:
            return BOOTSTRAP_ROWS_PER_COLUMN

        # The vertical adjustment's page size is the band actually visible to
        # the user (it already excludes a horizontal scrollbar); the widget
        # height is the fallback before the first allocation.
        adjustment = self._scroller.get_vadjustment()
        height = int(adjustment.get_page_size()) if adjustment is not None else 0
        if height <= 0:
            height = self._scroller.get_height()
        if height <= 0:
            return BOOTSTRAP_ROWS_PER_COLUMN

        grouped = any(section.header is not None for section in self._sections)
        header_height = (
            self._measured_height("volna-col-head") + _ROW_GAP if grouped else 0
        )
        available = height - header_height - self._column_overhead()
        if available <= 0:
            return 1

        return max(1, available // (row_height + _ROW_GAP))

    def _column_overhead(self) -> int:
        """Height the ListView reserves around a column's rows.

        The ListView measures an item as the column plus its item wrapper:
        the wrapper contributes the GTK theme's padding, the column its own
        from theme.css. Both scale with the desktop font, so the value is
        measured from a laid-out column instead of copied from the stylesheet.
        """
        column = _find_by_class(self._list, "volna-col")
        if column is None:
            return 0

        wrapper = column.get_parent()
        if wrapper is None:
            return 0

        width = column.get_width() or self._scroller.get_width()
        children: list[Gtk.Widget] = []
        child = column.get_first_child()
        while child is not None:
            children.append(child)
            child = child.get_next_sibling()
        if not children:
            return 0

        content = sum(
            child.measure(Gtk.Orientation.VERTICAL, width).minimum for child in children
        ) + _ROW_GAP * (len(children) - 1)
        wrapper_width = wrapper.get_width() or width
        reserved = wrapper.measure(Gtk.Orientation.VERTICAL, wrapper_width).minimum
        return max(0, reserved - content)

    def _measured_height(self, css_class: str) -> int:
        """The minimum height the ``ListView`` reserves for a row of a class.

        The allocated height is not reliable here: a recycled row can still
        report the size of its previous column. ``measure`` asks for the
        minimum the layout will actually need, wrapped at the column's width.
        """
        found = _find_by_class(self._list, css_class)
        if found is None:
            return 0

        # Wrap at the column's width: the row's own width can be a stale pool
        # allocation.
        width = found.get_parent().get_width() or found.get_width()
        if width <= 0:
            width = self._scroller.get_width()

        return found.measure(Gtk.Orientation.VERTICAL, width).minimum

    def _on_height_changed(self, _height: int, first: bool) -> None:
        self._capacity_attempts = 0
        self._schedule_capacity_check(immediate=first)

    def _on_map(self, *_args: object) -> None:
        self._capacity_attempts = 0
        self._schedule_capacity_check(immediate=True)

    def _schedule_capacity_check(self, *, immediate: bool = False) -> None:
        """Run the capacity check after the band's height settles.

        A pending check is replaced: during the panel's slide every frame
        re-schedules it, so no re-chunk runs until the animation ends.
        """
        if self._capacity_source:
            GLib.source_remove(self._capacity_source)

        delay = _FIRST_CHECK_MS if immediate else _SETTLE_MS
        self._capacity_source = GLib.timeout_add(delay, self._refresh_capacity)

    def _refresh_capacity(self) -> bool:
        self._capacity_source = 0
        if not self._list.get_mapped():
            # A detached or not-yet-shown tab measures nothing; the height
            # callback schedules another check once it is on screen.
            return False

        capacity = self._capacity()
        if capacity == self._rows_per_column:
            return False

        # A measurement can oscillate around the scrollbar edge; a handful of
        # corrections is enough, and an endless loop would re-chunk every frame.
        self._capacity_attempts += 1
        if self._capacity_attempts > 4:
            return False

        self._rows_per_column = capacity
        self._rechunk()
        # The rebuilt rows may measure differently (a caption appears, CSS
        # settles): converge on the capacity that actually fits the band.
        self._schedule_capacity_check(immediate=True)
        return False

    def _rechunk(self) -> None:
        """Replace the store after a capacity change.

        A fresh store and model drop the ListView's pooled items and their
        cached height in one step. Splicing the existing store and then
        resetting the model rebuilt every item twice.
        """
        adjustment = self._scroller.get_hadjustment()
        offset = adjustment.get_value() if adjustment is not None else 0.0

        self.store = Gio.ListStore.new(ColumnGroup)
        self.store.splice(0, 0, self._chunks())
        self._list.set_model(Gtk.NoSelection(model=self.store))
        if adjustment is not None:
            GLib.idle_add(self._restore_offset, adjustment, offset)

    @staticmethod
    def _restore_offset(adjustment: Gtk.Adjustment, offset: float) -> bool:
        adjustment.set_value(offset)
        return False

    def reset_scroll(self) -> None:
        adjustment = self._scroller.get_hadjustment()
        if adjustment is not None:
            adjustment.set_value(0.0)

    def _on_scroll(
        self, _controller: Gtk.EventControllerScroll, dx: float, dy: float
    ) -> bool:
        """Pan horizontally for either wheel axis; True consumes the event."""
        adjustment = self._scroller.get_hadjustment()
        if adjustment is None:
            return False

        # Wheel notches arrive as vertical deltas, tilted wheels and SHIFT+wheel
        # as horizontal ones: the larger magnitude is the user's intent.
        delta = dy if abs(dy) >= abs(dx) else dx
        if delta == 0:
            return False

        lower = adjustment.get_lower()
        upper = adjustment.get_upper()
        page = adjustment.get_page_size()
        last = max(lower, upper - page)
        if last <= lower:
            # Everything fits: nothing to pan, let the event bubble up.
            return False

        adjustment.set_value(
            max(lower, min(adjustment.get_value() + delta * _WHEEL_STEP, last))
        )
        return True

    # -- factory -------------------------------------------------------

    def _setup_column(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        item.set_child(
            Column(
                make_row=lambda: ColumnRow(self._on_activate),
                fill_row=self._fill_row,
            )
        )

    def _fill_row(self, row: ColumnRow, entry: ListingItem) -> None:
        row.bind(
            entry,
            self._previews,
            compact=self._settings.compact,
            full_names=self._settings.show_full_names,
        )

    def _bind_column(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        column = item.get_child()
        if not isinstance(column, Column):
            return

        group = item.get_item()
        column.set_group(group)
        if not column.volna_map_connected:
            column.connect("map", self._on_column_map)
            column.volna_map_connected = True

        # The horizontal ListView maps far more columns than it keeps on
        # screen while it works out the scroll extent. Building a row tree for
        # each of them made a 4000-file «Столбцы» directory lay out hundreds of
        # columns; only a column that is on screen at the next idle gets its
        # rows.
        if column.get_mapped():
            self._schedule_column_fill(column)

    def _schedule_column_fill(self, column: Column) -> None:
        token = getattr(column, "volna_fill_token", 0) + 1
        column.volna_fill_token = token
        column.volna_fill_retries = 0
        GLib.idle_add(self._fill_column_if_visible, column, token)

    def _fill_column_if_visible(self, column: Column, token: int) -> bool:
        if getattr(column, "volna_fill_token", None) != token:
            return False

        if column.is_on_screen(self._scroller):
            column.fill()
            return False

        # The idle can run before the first allocation gives the column its
        # bounds. A column with no rows has no natural width at all, so build
        # one row for measure; retry a few frames for a mapped column, and let
        # an off-screen one wait until scrolling maps it again.
        retries = getattr(column, "volna_fill_retries", 0)
        if column.get_mapped() and retries < _FILL_RETRIES:
            column.volna_fill_retries = retries + 1
            column.ensure_measure_row()
            GLib.timeout_add(16, self._retry_column_fill, column, token)

        return False

    def _retry_column_fill(self, column: Column, token: int) -> bool:
        self._fill_column_if_visible(column, token)
        return False

    def _on_column_map(self, column: Column) -> None:
        if not column.volna_caption_filled:
            column.fill_caption()

        if column.volna_group is not None and not column.volna_filled:
            self._schedule_column_fill(column)


def _split(items: Sequence[ListingItem], size: int) -> list[tuple[ListingItem, ...]]:
    return [tuple(items[start : start + size]) for start in range(0, len(items), size)]


def _find_by_class(root: Gtk.Widget, css_class: str) -> Gtk.Widget | None:
    """The first *visible* widget of a class.

    A ``ListView`` pools its row widgets: an unmapped leftover keeps the size it
    had for another column, so measuring it would understate the row height.
    """
    child = root.get_first_child()
    while child is not None:
        if child.get_mapped() and child.has_css_class(css_class):
            return child

        found = _find_by_class(child, css_class)
        if found is not None:
            return found

        child = child.get_next_sibling()

    return None


class _ColumnsListView(Gtk.ListView):
    """A ``ListView`` that reports its allocated height: rows re-chunk on resize.

    GTK 4 has no ``size-allocate`` signal, so the height is read in the vfunc.
    """

    def __init__(
        self, *, on_height: Callable[[int, bool], None], **kwargs: object
    ) -> None:
        super().__init__(**kwargs)
        self._on_height = on_height
        self._height = 0

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        Gtk.ListView.do_size_allocate(self, width, height, baseline)
        if height == self._height:
            return

        first = self._height == 0
        self._height = height
        self._on_height(height, first)
