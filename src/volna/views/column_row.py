"""One row inside a «Столбцы» column.

The row is a plain widget: columns are virtualized as whole items, so the rows
inside a column never need their own list. The double click opens the item the
recycled row currently shows, not the one it was created with.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Pango  # noqa: E402

from ..display import (  # noqa: E402
    DEFAULT_ZOOM,
    column_icon_size,
    column_name_chars,
)
from ..size import px  # noqa: E402
from ..thumbnails import Thumbnailer  # noqa: E402
from .item import ListingItem  # noqa: E402
from .name_label import NameLabel  # noqa: E402
from .preview import show as show_preview  # noqa: E402
from .tooltip import install_tooltip, set_tooltip  # noqa: E402

# Name budget for the column's natural width: 28 chars at the reference
# content size keep the column within the design's 190..300 base px (GTK CSS
# has no max-width, see theme.css). The content zoom scales this budget, which
# is also what makes the column wider or narrower.
_MAX_NAME_CHARS = column_name_chars(DEFAULT_ZOOM)


class ColumnRow(Gtk.Box):
    """A file row: glyph/preview, name, size and date in one column cell."""

    def __init__(self, on_activate: Callable[[ListingItem], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(10))
        self.add_css_class("volna-col-item")
        self.set_hexpand(True)

        picture = Gtk.Image()
        picture.set_halign(Gtk.Align.CENTER)
        picture.set_valign(Gtk.Align.CENTER)
        self.append(picture)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text.set_hexpand(True)

        name = NameLabel()
        name.set_xalign(0)
        name.set_hexpand(True)
        # GTK CSS has no max-width: the char budget is what keeps the column's
        # width inside the design range instead of following the name. The
        # width is *requested* too: an ellipsizing label's minimum width is
        # tiny, and a ListView sizes a column by its minimum, so max-width alone
        # would leave the name with only the CSS minimum. With the request the
        # column gets the budget and the name wraps inside it: two lines in
        # «резать» mode, four in «показывать имена целиком»; anything longer is
        # ellipsized in the middle (design/decisions/view/name-ellipsis.md).
        # ``bind`` rescales the budget with the content zoom.
        name.set_width_chars(_MAX_NAME_CHARS)
        name.set_max_width_chars(_MAX_NAME_CHARS)
        name.set_wrap(True)
        name.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        name.set_justify(Gtk.Justification.LEFT)
        name.add_css_class("volna-col-name")
        text.append(name)

        # hexpand lets the label take the width the column has left (the icon
        # takes its own), so the date/size use the full text width and only
        # ellipsize when even that is not enough.
        size = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        size.set_hexpand(True)
        size.add_css_class("volna-col-meta")
        install_tooltip(size)
        text.append(size)

        date = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        date.set_hexpand(True)
        date.add_css_class("volna-col-meta")
        text.append(date)

        self.append(text)
        # The row is recycled by the column, and the item context menu walks up
        # to the widget that shows the item.
        self.volna_picture = picture
        self.volna_name = name
        self.volna_size = size
        self.volna_date = date
        self.volna_item: ListingItem | None = None
        self._full_names: bool | None = None
        self._zoom: int | None = None
        self._on_activate = on_activate

        # Rows have no GTK-level activate signal inside a column; a double
        # click on the row opens it (design D5: activation by double click).
        click = Gtk.GestureClick()
        click.connect("pressed", self._on_pressed)
        self.add_controller(click)

    def bind(
        self,
        entry: ListingItem,
        thumbnails: Thumbnailer | None,
        *,
        zoom: int,
        full_names: bool,
    ) -> None:
        """Show ``entry``; the caller reuses this row for another item later."""
        # The row shows no other type cue, so the glyph (or the preview standing
        # in for it) carries a name for AT; ``show_preview`` sets it on the
        # visible widget.
        show_preview(
            self.volna_picture,
            entry,
            thumbnails,
            size=px(column_icon_size(zoom)),
        )

        if self._zoom != zoom:
            self._zoom = zoom
            budget = column_name_chars(zoom)
            self.volna_name.set_width_chars(budget)
            self.volna_name.set_max_width_chars(budget)

        self.volna_name.set_name(entry.name)
        if self._full_names != full_names:
            self._full_names = full_names
            self.volna_name.set_lines(4 if full_names else 2)
            if full_names:
                self.volna_name.add_css_class("volna-col-name-full")
            else:
                self.volna_name.remove_css_class("volna-col-name-full")

        if self.volna_size.get_text() != entry.size_text:
            self.volna_size.set_text(entry.size_text)
        set_tooltip(self.volna_size, entry.size_tooltip)
        if self.volna_date.get_text() != entry.date_text:
            self.volna_date.set_text(entry.date_text)
        self.volna_item = entry

    def _on_pressed(
        self, _gesture: Gtk.GestureClick, n_press: int, _x: float, _y: float
    ) -> None:
        if n_press != 2:
            return

        item = self.volna_item
        if item is not None:
            self._on_activate(item)
