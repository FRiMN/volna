"""Left panel section «История»: the active tab's visited directories.

A pure renderer for :func:`volna.history.recent_visits`: the window hands it
the unique directories and the current one, and receives a click as an index in
the tab's history. Navigation policy stays in the history model, so this module
has no rules of its own beyond row markup.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from gi.repository import GLib, Gtk, Pango

from ..glyph import icon
from ..i18n import _
from ..naming import location_label, tab_icon, tab_title
from ..size import px
from .model import RecentVisit


class HistoryPanel:
    """Rows of visited directories with the current one marked.

    ``on_select`` gets the index of the row's latest visit in the tab history:
    the window turns it into a jump, so choosing a directory ahead of the cursor
    returns to it instead of truncating the forward branch like a fresh visit.
    """

    def __init__(self, on_select: Callable[[int], None]) -> None:
        self._on_select = on_select
        self._current_row: Gtk.Button | None = None

        self._rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._rows.add_css_class("volna-history-rows")

        self.widget = Gtk.ScrolledWindow()
        self.widget.add_css_class("volna-history")
        self.widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.widget.set_vexpand(True)
        self.widget.set_child(self._rows)
        # Opening the section reveals the current entry; the rows are rebuilt
        # while the panel is hidden, so the map is when the scroll can work.
        self.widget.connect("map", lambda *_args: self._schedule_reveal())

    def show(self, visits: Sequence[RecentVisit], current: Path | None) -> None:
        """Render ``visits`` newest first, marking ``current`` if it is there."""
        self._clear()
        for visit in visits:
            row = self._row(visit, current=visit.path == current)
            self._rows.append(row)
            if visit.path == current:
                self._current_row = row

        self._schedule_reveal()

    def _clear(self) -> None:
        child = self._rows.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._rows.remove(child)
            child = following
        self._current_row = None

    def _row(self, visit: RecentVisit, *, current: bool) -> Gtk.Button:
        path = visit.path
        row = Gtk.Button()
        row.add_css_class("volna-history-row")
        row.set_halign(Gtk.Align.FILL)
        row.set_tooltip_text(location_label(path))
        if current:
            row.add_css_class("is-current")
        accessible = _("Go to: %(path)s") % {"path": location_label(path)}
        if current:
            accessible += _(" (current directory)")
        row.update_property([Gtk.AccessibleProperty.LABEL], [accessible])

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        content.set_hexpand(True)
        content.append(icon(tab_icon(path), px(16)))
        name = Gtk.Label(label=tab_title(path), xalign=0.0)
        name.add_css_class("volna-history-name")
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_hexpand(True)
        content.append(name)
        row.set_child(content)
        row.connect("clicked", self._on_row_clicked, visit.position)

        return row

    def _on_row_clicked(self, _row: Gtk.Button, index: int) -> None:
        self._on_select(index)

    def _schedule_reveal(self) -> None:
        GLib.idle_add(self._reveal_current, 0)

    def _reveal_current(self, attempts: int) -> bool:
        """Scroll the marked row into view once it is laid out."""
        row = self._current_row
        if (
            row is None
            or not self.widget.get_mapped()
            or row.get_parent() is not self._rows
            or not row.get_mapped()
            or row.get_root() is None
        ):
            return False

        ok, bounds = row.compute_bounds(self._rows)
        if not ok or bounds.get_height() == 0:
            if attempts < 5:
                GLib.idle_add(self._reveal_current, attempts + 1)
            return False

        adjustment = self.widget.get_vadjustment()
        if adjustment is None:
            return False

        top = bounds.get_y()
        bottom = top + bounds.get_height()
        value = adjustment.get_value()
        page = adjustment.get_page_size()
        if top < value:
            adjustment.set_value(top)
        elif bottom > value + page:
            adjustment.set_value(min(bottom - page, adjustment.get_upper() - page))
        return False
