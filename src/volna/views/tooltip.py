"""An on-demand tooltip for a recycled label.

A tooltip set with ``set_tooltip_text`` in a bind path creates an accessible
tooltip object for every row; a virtualized listing pays that even for rows
that are never hovered. The label instead keeps the current text in a plain
attribute and answers ``query-tooltip`` only when the pointer asks
(R-GTK-FACTORY, the same reason as ``NameLabel``).
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402


def install_tooltip(widget: Gtk.Widget) -> None:
    """Attach the query handler once, from the widget's setup path."""
    widget._volna_tooltip_text = None
    widget.set_has_tooltip(True)
    widget.connect("query-tooltip", _on_query_tooltip)


def set_tooltip(widget: Gtk.Widget, text: str | None) -> None:
    """Set the text without building a tooltip object now."""
    if getattr(widget, "_volna_tooltip_text", None) != text:
        widget._volna_tooltip_text = text


def _on_query_tooltip(
    widget: Gtk.Widget,
    _x: int,
    _y: int,
    _keyboard: bool,
    tooltip: Gtk.Tooltip,
) -> bool:
    text = getattr(widget, "_volna_tooltip_text", None)
    if not text:
        return False
    tooltip.set_text(text)
    return True
