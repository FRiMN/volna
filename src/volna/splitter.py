"""Draggable dividers between the window's panels.

A splitter owns the pointer gesture, the resize cursor, the tooltip and the
hover line; the window owns the sizes and their bounds, so a splitter only
reports drag offsets. That keeps the layout policy in ``window.py`` and the
pointer mechanics in one place (R-POLICY).

The gesture lives on the *parent* pane, not on the grip. A drag gesture reports
offsets in the coordinate space of the widget it is attached to; attached to
the grip, every pixel the grip moves would cancel a pixel of pointer movement,
and the drag would stop as soon as the panel caught up with the pointer. The
parent does not move, so its offsets follow the pointer. The grip remains the
hit target and paints the cursor and the hover line.

The grip is deliberately wider than its 1 px line: a divider thin enough to
grab only by its pixel is a guessing game with the mouse.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk  # noqa: E402

from .size import px  # noqa: E402

# Hit area across the divider; the line is painted by CSS inside it.
THICKNESS = px(5)


class PanelSplitter(Gtk.Box):
    """The divider between two panes, dragged along one axis.

    ``orientation`` is ``HORIZONTAL`` for the divider that separates the left
    and right panes (it moves along x) and ``VERTICAL`` for the one above the
    bottom panel (it moves along y). :meth:`attach` puts the gesture on the
    parent pane, which stays put while the panel resizes.
    """

    def __init__(
        self,
        orientation: Gtk.Orientation,
        *,
        on_begin: Callable[[], None],
        on_update: Callable[[float, float], None],
        on_end: Callable[[], None],
        tooltip: str,
    ) -> None:
        super().__init__(orientation=orientation)
        self.add_css_class("volna-splitter")
        self._on_begin = on_begin
        self._on_update = on_update
        self._on_end = on_end
        self._tooltip = tooltip
        self._dragging = False
        self._resizable = True
        self._parent: Gtk.Widget | None = None

        if orientation == Gtk.Orientation.HORIZONTAL:
            self._axis = "x"
            self.add_css_class("volna-splitter-x")
            self.set_size_request(THICKNESS, -1)
            self.set_hexpand(False)
            self.set_vexpand(True)
            cursor_name = "col-resize"
        else:
            self._axis = "y"
            self.add_css_class("volna-splitter-y")
            self.set_size_request(-1, THICKNESS)
            self.set_hexpand(True)
            self.set_vexpand(False)
            cursor_name = "row-resize"

        self._cursor = Gdk.Cursor.new_from_name(cursor_name, None)
        self.set_cursor(self._cursor)
        self.set_tooltip_text(tooltip)
        self.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])

    def attach(self, parent: Gtk.Widget) -> None:
        """Watch drags on ``parent`` and start when the press lands on the grip."""
        self._parent = parent
        gesture = Gtk.GestureDrag()
        gesture.set_button(1)
        gesture.connect("drag-begin", self._on_drag_begin)
        gesture.connect("drag-update", self._on_drag_update)
        gesture.connect("drag-end", self._on_drag_end)
        gesture.connect("cancel", self._on_drag_cancel)
        parent.add_controller(gesture)

    def set_resizable(self, resizable: bool) -> None:
        """A collapsed panel has nothing to resize: drop the affordance."""
        if resizable == self._resizable:
            return

        self._resizable = resizable
        self.set_cursor(self._cursor if resizable else None)
        self.set_tooltip_text(self._tooltip if resizable else None)
        if resizable:
            self.remove_css_class("is-fixed")
        else:
            self.add_css_class("is-fixed")

    def _on_drag_begin(self, gesture: Gtk.GestureDrag, x: float, y: float) -> None:
        if not self._resizable or self._parent is None or not self._hit(x, y):
            return

        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._dragging = True
        self._on_begin()

    def _hit(self, x: float, y: float) -> bool:
        """Whether the press at ``(x, y)`` (parent space) is on the grip."""
        assert self._parent is not None
        found, rect = self.compute_bounds(self._parent)
        if not found:
            return False

        if self._axis == "x":
            return rect.origin.x <= x <= rect.origin.x + rect.size.width

        return rect.origin.y <= y <= rect.origin.y + rect.size.height

    def _on_drag_update(
        self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float
    ) -> None:
        if self._dragging:
            self._on_update(offset_x, offset_y)

    def _on_drag_end(
        self, _gesture: Gtk.GestureDrag, _offset_x: float, _offset_y: float
    ) -> None:
        self._finish()

    def _on_drag_cancel(self, _gesture: Gtk.Gesture, _sequence: object | None) -> None:
        self._finish()

    def _finish(self) -> None:
        if not self._dragging:
            return

        self._dragging = False
        self._on_end()
