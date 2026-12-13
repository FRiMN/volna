"""The invisible grips around an undecorated window.

Eight handles sit on an overlay above the content: corners and edges. A drag
begin on one of them starts a compositor-side resize; a *stuck* press — the WM
takes the pointer grab for the resize and never reports the button release, so
the gesture receives the next press outside its own allocation — is routed by
window coordinates instead: an edge starts a resize there, the toolbar may
claim the press for its controls, and the rest of the titlebar moves the window.

The grips are presentation and input plumbing only; the window and its toolbar
stay the owners of the surface and the controls.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk  # noqa: E402

from .geometry import edge_at as geometry_edge_at  # noqa: E402
from .size import px  # noqa: E402
from .toolbar import TOOLBAR_HEIGHT  # noqa: E402

_HANDLES = (
    ("nw", Gdk.SurfaceEdge.NORTH_WEST, "nw-resize", Gtk.Align.START, Gtk.Align.START),
    ("n", Gdk.SurfaceEdge.NORTH, "n-resize", Gtk.Align.FILL, Gtk.Align.START),
    ("ne", Gdk.SurfaceEdge.NORTH_EAST, "ne-resize", Gtk.Align.END, Gtk.Align.START),
    ("w", Gdk.SurfaceEdge.WEST, "w-resize", Gtk.Align.START, Gtk.Align.FILL),
    ("e", Gdk.SurfaceEdge.EAST, "e-resize", Gtk.Align.END, Gtk.Align.FILL),
    ("sw", Gdk.SurfaceEdge.SOUTH_WEST, "sw-resize", Gtk.Align.START, Gtk.Align.END),
    ("s", Gdk.SurfaceEdge.SOUTH, "s-resize", Gtk.Align.FILL, Gtk.Align.END),
    ("se", Gdk.SurfaceEdge.SOUTH_EAST, "se-resize", Gtk.Align.END, Gtk.Align.END),
)

_EDGES = {
    "nw": Gdk.SurfaceEdge.NORTH_WEST,
    "n": Gdk.SurfaceEdge.NORTH,
    "ne": Gdk.SurfaceEdge.NORTH_EAST,
    "w": Gdk.SurfaceEdge.WEST,
    "e": Gdk.SurfaceEdge.EAST,
    "sw": Gdk.SurfaceEdge.SOUTH_WEST,
    "s": Gdk.SurfaceEdge.SOUTH,
    "se": Gdk.SurfaceEdge.SOUTH_EAST,
}


class ResizeHandles:
    """Eight overlay grips that begin a window resize on a drag."""

    def __init__(
        self,
        window: Gtk.Window,
        *,
        on_header_press: Callable[[int, int], bool],
    ) -> None:
        self._window = window
        self._on_header_press = on_header_press
        self._handles: list[Gtk.Widget] = []

    def attach(self, overlay: Gtk.Overlay) -> None:
        """Add the eight grips to the window's overlay."""
        for name, edge, cursor_name, halign, valign in _HANDLES:
            handle = Gtk.Box()
            handle.add_css_class("volna-resize")
            handle.add_css_class(f"volna-resize-{name}")
            handle.set_halign(halign)
            handle.set_valign(valign)
            if halign == Gtk.Align.FILL:
                handle.set_hexpand(True)
                handle.set_size_request(-1, px(6))
            elif valign == Gtk.Align.FILL:
                handle.set_vexpand(True)
                handle.set_size_request(px(6), -1)
            else:
                handle.set_size_request(px(12), px(12))
            cursor = Gdk.Cursor.new_from_name(cursor_name, None)
            if cursor is not None:
                handle.set_cursor(cursor)
            gesture = Gtk.GestureDrag()
            gesture.set_button(1)
            gesture.connect("drag-begin", self._on_drag_begin, edge, handle)
            handle.add_controller(gesture)
            overlay.add_overlay(handle)
            self._handles.append(handle)

    def _on_drag_begin(
        self,
        gesture: Gtk.GestureDrag,
        press_x: float,
        press_y: float,
        edge: Gdk.SurfaceEdge,
        handle: Gtk.Widget,
    ) -> None:
        # The WM takes the pointer grab for the whole resize operation and GTK
        # never sees the button release. The gesture on the pressed handle can
        # therefore keep the implicit grab and receive the *next* press at
        # coordinates outside its own allocation; route those events instead
        # of starting a bogus resize.
        allocation = handle.get_allocation()
        inside = 0 <= press_x < allocation.width and 0 <= press_y < allocation.height
        if inside:
            self._begin_resize(edge, gesture, handle, press_x, press_y)
            return

        window_x = allocation.x + int(press_x)
        window_y = allocation.y + int(press_y)
        # Keep the handles: the stuck gesture on the handle keeps receiving
        # presses, and routing them here is what makes the window usable again
        # without waiting for a grab release GTK will never see.
        self._dispatch_stuck_press(window_x, window_y, gesture)

    def _dispatch_stuck_press(self, x: int, y: int, gesture: Gtk.GestureDrag) -> None:
        surface = self._window.get_surface()
        device = gesture.get_current_event_device()
        if surface is None or device is None:
            return
        edge = self._edge_at(x, y)
        if edge is not None:
            surface.begin_resize(
                edge, device, 1, x, y, gesture.get_current_event_time()
            )
            return

        if self._on_header_press(x, y):
            return

        if y >= TOOLBAR_HEIGHT:
            return

        surface.begin_move(device, 1, x, y, gesture.get_current_event_time())

    def _edge_at(self, x: int, y: int) -> Gdk.SurfaceEdge | None:
        name = geometry_edge_at(
            x, y, self._window.get_width(), self._window.get_height()
        )
        if name is None:
            return None
        return _EDGES[name]

    def _begin_resize(
        self,
        edge: Gdk.SurfaceEdge,
        gesture: Gtk.GestureDrag,
        handle: Gtk.Widget,
        press_x: float,
        press_y: float,
    ) -> None:
        surface = self._window.get_surface()
        device = gesture.get_current_event_device()
        if surface is None or device is None:
            return
        allocation = handle.get_allocation()
        surface.begin_resize(
            edge,
            device,
            1,
            allocation.x + int(press_x),
            allocation.y + int(press_y),
            gesture.get_current_event_time(),
        )
