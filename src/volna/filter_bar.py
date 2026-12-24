"""The editor toolbar's filter controls: text, case and fzf toggles.

The bar is a dumb widget: it holds the current :class:`FilterQuery`, mirrors
it into its controls and reports every user change to the window. The window
owns the per-tab state and pushes it back with :meth:`FilterBar.set_query`, so
switching tabs restores that tab's query without the bar knowing about tabs
(design/decisions/view/name-filter.md).
"""

from __future__ import annotations

from collections.abc import Callable

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gtk, Pango  # noqa: E402

from .filtering import MAX_NAME_LENGTH, FilterMode, FilterQuery  # noqa: E402
from .size import px  # noqa: E402

_FUZZY_HINT = _("Fuzzy match: query characters in order, like fzf")


class FilterBar(Gtk.Box):
    """The name filter field for the active tab.

    Live filtering is the tab's job; the bar only turns controls into a
    :class:`FilterQuery` and shows the current hit count. ``Ctrl+F`` focus is
    a window action, so the bar exposes :meth:`focus` instead of binding keys.
    """

    def __init__(self, on_change: Callable[[FilterQuery], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        self.add_css_class("volna-filter")
        self.set_valign(Gtk.Align.CENTER)
        self.set_hexpand(True)
        self.set_margin_start(px(8))
        self.set_margin_end(px(8))

        self._on_change = on_change
        self._query = FilterQuery()
        self._syncing = False

        self.entry = Gtk.SearchEntry()
        self.entry.add_css_class("volna-filter-entry")
        self.entry.set_placeholder_text(_("Filter…"))
        # Gtk.SearchEntry does not expose Gtk.Entry's max-length; its Editable
        # delegate does, and that gate also truncates programmatic set_text.
        delegate = self.entry.get_delegate()
        if delegate is not None:
            delegate.set_max_length(MAX_NAME_LENGTH)
        # The design asks for 200 px when there is room; the minimum lets the
        # field yield width to the trash actions in a narrow editor; the clear
        # icon then fits inside that minimum, so typing does not widen the window.
        self.entry.set_size_request(px(100), px(24))
        self.entry.set_hexpand(True)
        self.entry.set_tooltip_text(
            _("Filter by name in the current directory (Ctrl+F)")
        )
        self.entry.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [_("Filter by name in the current directory")],
        )
        self.entry.connect("search-changed", self._on_text_changed)
        self.entry.connect("stop-search", self._on_stop_search)
        self.append(self.entry)

        self._case = Gtk.ToggleButton(label="Aa")
        self._case.add_css_class("volna-filter-case")
        self._case.set_valign(Gtk.Align.CENTER)
        self._case.set_tooltip_text(_("Case sensitive"))
        self._case.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Case sensitive")]
        )
        self._case.connect("toggled", self._on_case_toggled)
        self.append(self._case)

        # The fuzzy switch is the case switch's sibling: a checked toggle
        # means "this behaviour is on", not a value picked from a menu.
        self._fuzzy = Gtk.ToggleButton(label="fzf")
        self._fuzzy.add_css_class("volna-filter-fuzzy")
        self._fuzzy.set_valign(Gtk.Align.CENTER)
        self._fuzzy.set_tooltip_text(_FUZZY_HINT)
        self._fuzzy.update_property([Gtk.AccessibleProperty.LABEL], [_FUZZY_HINT])
        self._fuzzy.connect("toggled", self._on_fuzzy_toggled)
        self.append(self._fuzzy)

        self._count = Gtk.Label()
        self._count.add_css_class("volna-filter-count")
        self._count.set_ellipsize(Pango.EllipsizeMode.END)
        self._count.set_max_width_chars(12)
        self._count.set_size_request(px(0), -1)
        self._count.set_visible(False)
        self.append(self._count)

    @property
    def query(self) -> FilterQuery:
        return self._query

    @property
    def case_button(self) -> Gtk.ToggleButton:
        return self._case

    @property
    def fuzzy_button(self) -> Gtk.ToggleButton:
        return self._fuzzy

    def set_query(self, query: FilterQuery) -> None:
        """Mirror a tab's query into the controls without reporting a change."""
        if query == self._query:
            return

        self._query = query
        self._syncing = True
        try:
            if self.entry.get_text() != query.text:
                self.entry.set_text(query.text)
            self._case.set_active(query.case_sensitive)
            self._fuzzy.set_active(query.mode is FilterMode.FUZZY)
        finally:
            self._syncing = False

        if not query.active:
            self._count.set_visible(False)

    def set_match_count(self, shown: int | None, total: int) -> None:
        """Show «K из N» while a filter is active; ``None`` means still counting."""
        if not self._query.active or total <= 0:
            self._count.set_visible(False)
            return

        text = (
            _("… of %(total)d") % {"total": total}
            if shown is None
            else _("%(shown)d of %(total)d") % {"shown": shown, "total": total}
        )
        if self._count.get_visible() and self._count.get_text() == text:
            return
        self._count.set_text(text)
        self._count.set_visible(True)
        self._count.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [_("Shown: %(text)s") % {"text": text}],
        )

    def focus(self) -> None:
        """Put the caret into the field and select the current query."""
        self.entry.grab_focus()
        self.entry.select_region(0, -1)

    def _on_text_changed(self, _entry: Gtk.SearchEntry) -> None:
        if self._syncing:
            return
        self._apply(self._query.updated(text=self.entry.get_text()))

    def _on_stop_search(self, _entry: Gtk.SearchEntry) -> None:
        # Gtk.SearchEntry emits this for Escape; the delayed search-changed
        # would clear the query a moment later anyway, but the listing should
        # not stay filtered that frame.
        if not self.entry.get_text():
            return
        self.entry.set_text("")
        self._apply(self._query.updated(text=""))

    def _on_case_toggled(self, button: Gtk.ToggleButton) -> None:
        if self._syncing:
            return
        # Gtk.SearchEntry reports text changes after a short delay; read the
        # field here so an fzf/case click cannot drop characters typed in the
        # meantime.
        self._apply(
            self._query.updated(
                text=self.entry.get_text(), case_sensitive=button.get_active()
            )
        )

    def _on_fuzzy_toggled(self, button: Gtk.ToggleButton) -> None:
        if self._syncing:
            return
        mode = FilterMode.FUZZY if button.get_active() else FilterMode.LITERAL
        self._apply(self._query.updated(text=self.entry.get_text(), mode=mode))

    def _apply(self, query: FilterQuery) -> None:
        if query == self._query:
            return

        self._query = query
        if not query.active:
            self._count.set_visible(False)
        self._on_change(query)
