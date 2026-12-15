"""The factory callbacks for recycled «Столбцы» columns.

Creating a column, binding a group and filling its rows are one lifecycle:
the outer ``Gtk.ListView`` recycles the column, the column recycles its rows,
and a fill only happens while the column is on screen. Keeping that lifecycle
out of :class:`ColumnsView` leaves the view with the outer list, capacity and
scrolling.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from ..display import ViewSettings  # noqa: E402
from ..thumbnails import Thumbnailer  # noqa: E402
from .column_row import ColumnRow  # noqa: E402
from .column_widget import Column  # noqa: E402
from .item import ListingItem  # noqa: E402

# Frames to wait for a mapped column to receive its bounds before giving up.
# The first idle after a map can run before the layout allocates the column.
_FILL_RETRIES = 3


class ColumnFactory:
    """Build, bind and fill the recycled column widgets of one view."""

    def __init__(
        self,
        *,
        viewport: Gtk.Widget,
        on_activate: Callable[[ListingItem], None],
        settings: Callable[[], ViewSettings],
        previews: Callable[[], Thumbnailer | None],
        on_bound: Callable[[Gtk.Widget], None],
    ) -> None:
        self._viewport = viewport
        self._on_activate = on_activate
        self._settings = settings
        self._previews = previews
        # A recycled row shows another item after every fill, so the view
        # repaints the selection state on it (design/decisions/view/
        # listing-selection.md).
        self._on_bound = on_bound

    def setup(self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        item.set_child(
            Column(
                make_row=lambda: ColumnRow(self._on_activate),
                fill_row=self.fill_row,
            )
        )

    def bind(self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem) -> None:
        column = item.get_child()
        if not isinstance(column, Column):
            return

        column.set_group(item.get_item())
        if not column.volna_map_connected:
            column.connect("map", self._on_map)
            column.volna_map_connected = True

        # The horizontal ListView maps far more columns than it keeps on
        # screen while it works out the scroll extent. Building a row tree for
        # each of them made a 4000-file «Столбцы» directory lay out hundreds of
        # columns; only a column that is on screen at the next idle gets its
        # rows.
        if column.get_mapped():
            self._schedule_fill(column)

    def fill_row(self, row: ColumnRow, entry: ListingItem) -> None:
        settings = self._settings()
        row.bind(
            entry,
            self._previews(),
            zoom=settings.zoom,
            full_names=settings.show_full_names,
        )
        self._on_bound(row)

    def _on_map(self, column: Column) -> None:
        if not column.volna_caption_filled:
            column.fill_caption()

        if column.volna_group is not None and not column.volna_filled:
            self._schedule_fill(column)

    def _schedule_fill(self, column: Column) -> None:
        token = getattr(column, "volna_fill_token", 0) + 1
        column.volna_fill_token = token
        column.volna_fill_retries = 0
        GLib.idle_add(self._fill_if_visible, column, token)

    def _fill_if_visible(self, column: Column, token: int) -> bool:
        if getattr(column, "volna_fill_token", None) != token:
            return False

        if column.is_on_screen(self._viewport):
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
            GLib.timeout_add(16, self._retry_fill, column, token)

        return False

    def _retry_fill(self, column: Column, token: int) -> bool:
        self._fill_if_visible(column, token)
        return False
