"""The column itself: a caption band plus the rows of one chunk.

The outer ``Gtk.ListView`` recycles whole columns; a column recycles its rows.
Keeping those two lifetimes apart is what lets the view build row trees only
for the columns that are actually on screen.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GObject, Gtk  # noqa: E402

from ..size import px  # noqa: E402
from .column_row import ColumnRow  # noqa: E402
from .group_header import count_label, title_label  # noqa: E402
from .item import ListingItem  # noqa: E402


class ColumnGroup(GObject.Object):
    """One column's data: an optional group caption plus the items filling it.

    A section longer than the visible band is split into continuation columns
    (``header=None`` after the first one), so every element is reachable by
    panning right rather than by scrolling the band down. ``count`` keeps the
    section's total in the first caption when the section is split.
    """

    __gtype_name__ = "VolnaColumnGroup"

    def __init__(
        self,
        items: tuple[ListingItem, ...],
        header: str | None = None,
        stats: str = "",
        *,
        count: int | None = None,
        continued: bool = False,
        key: str | None = None,
    ) -> None:
        super().__init__()
        self.items = items
        self.header = header
        self.stats = stats
        self.count = count
        # A continuation keeps the caption band but not its text, so the rows
        # of every column in a section start at the same height.
        self.continued = continued
        # Only the first column of a section carries the group key: the outline
        # reveals a group from there, and a continuation column would point
        # into the middle of it (design/group-outline.md §3).
        self.key = key


class Column(Gtk.Box):
    """One recycled column: caption, row pool and their fill state."""

    def __init__(
        self,
        *,
        make_row: Callable[[], ColumnRow],
        fill_row: Callable[[ColumnRow, ListingItem], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        self.add_css_class("volna-col")
        self._make_row = make_row
        self._fill_row = fill_row

        caption = Gtk.Box(spacing=px(8))
        caption.add_css_class("volna-group-header")
        caption.add_css_class("volna-col-head")
        caption.set_visible(False)
        self.append(caption)

        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        rows.set_hexpand(True)
        self.append(rows)
        # Kept as public attributes because the item context menu and the
        # column tests reach for the parts of a recycled column.
        self.volna_rows: list[ColumnRow] = []
        self.volna_rows_box = rows
        self.volna_caption = caption
        self.volna_caption_group: ColumnGroup | None = None
        self.volna_caption_filled = True
        self.volna_group: ColumnGroup | None = None
        self.volna_filled = False
        self.volna_map_connected = False

    def set_group(self, group: ColumnGroup) -> None:
        """Point the recycled column at ``group`` and redraw its caption."""
        self.volna_group = group
        self.volna_filled = False
        self._set_caption()

    def is_on_screen(self, viewport: Gtk.Widget) -> bool:
        """Whether this column is in the visible band, not just mapped.

        GTK maps a large pool of columns while it works out the horizontal
        extent; building a row tree for each one was the «Столбцы» open cost
        on a 4000-file directory.
        """
        if not self.get_mapped() or self.get_parent() is None:
            return False

        found, bounds = self.compute_bounds(viewport)
        if not found or bounds.get_width() <= 1:
            return False

        return bounds.get_x() + bounds.get_width() > 0 and bounds.get_x() < (
            viewport.get_width()
        )

    def fill(self) -> None:
        """Build/reuse the rows and fill them from the current group."""
        group = self.volna_group
        if group is None:
            return

        self._ensure_rows(group)
        for row, entry in zip(self.volna_rows, group.items, strict=True):
            self._fill_row(row, entry)

        self.volna_filled = True

    def ensure_measure_row(self) -> None:
        """Keep one row so an empty column still has a measurable width."""
        group = self.volna_group
        if self.volna_rows or group is None or not group.items:
            return

        row = self._make_row()
        self.volna_rows.append(row)
        self.volna_rows_box.append(row)
        self._fill_row(row, group.items[0])

    def fill_caption(self) -> None:
        """Fill the caption band of the current group, if it has a header."""
        group = self.volna_caption_group
        if group is None or group.header is None:
            self.volna_caption_filled = True
            return

        # A column caption is narrow: the group summary does not fit there, so
        # it keeps the compact item count (design/grouping.md §12). A split
        # section keeps its total on the first caption.
        count = group.count if group.count is not None else len(group.items)
        # The count stays next to the title (count_at_end=False in header_box).
        title = title_label(group.header)
        band = self.volna_caption
        band.append(title)
        number = count_label(count)
        number.set_halign(Gtk.Align.START)
        band.append(number)
        self.volna_caption_filled = True

    def _set_caption(self) -> None:
        group = self.volna_group
        band = self.volna_caption
        self.volna_caption_group = group
        self.volna_caption_filled = False
        _clear(band)

        if group is None or (group.header is None and not group.continued):
            band.set_visible(False)
            self.volna_caption_filled = True
            return

        band.set_visible(True)
        if group.continued:
            # The band continues across the section, so a continuation column
            # aligns its first row with the first column's.
            band.add_css_class("volna-col-head-continued")
        else:
            band.remove_css_class("volna-col-head-continued")

        if self.get_mapped():
            self.fill_caption()

    def _ensure_rows(self, group: ColumnGroup) -> None:
        rows = self.volna_rows
        rows_box = self.volna_rows_box
        while len(rows) < len(group.items):
            row = self._make_row()
            rows.append(row)
            rows_box.append(row)
            # A new row has no old content to reuse; give it the item it will
            # show so the column gets the right height once it is on screen.
            self._fill_row(row, group.items[len(rows) - 1])

        while len(rows) > len(group.items):
            rows_box.remove(rows.pop())


def _clear(box: Gtk.Widget) -> None:
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following
