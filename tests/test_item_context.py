"""Right-click routing for listing items in all three view modes.

The group-menu tests cover captions; this module covers the item path that
trash restore uses: the view picks the row widget under the pointer, walks up
to the widget its factory marked with ``volna_item`` and hands the item to the
tab with coordinates relative to the view root.

GTK and ``volna`` are imported inside the test: importing them at module level
would initialise GDK before the session Xvfb fixture sets DISPLAY (see
tests/conftest.py).
"""

from __future__ import annotations

import time

import pytest

pytest.importorskip("gi")


def _pump(seconds: float) -> None:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)


def _marked(root: object) -> object | None:
    stack = [root]
    while stack:
        widget = stack.pop()
        if getattr(widget, "volna_item", None) is not None:
            return widget
        child = widget.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return None


def test_right_click_on_a_row_reaches_the_item_context(gtk_display) -> None:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Graphene", "1.0")

    from gi.repository import Graphene, Gtk

    from volna.display import ViewSettings
    from volna.views.base import Section
    from volna.views.columns import ColumnsView
    from volna.views.details import DetailsView
    from volna.views.icons import IconsView
    from volna.views.item import ListingItem

    for view_class in (DetailsView, IconsView, ColumnsView):
        item = ListingItem(
            "a.txt",
            "/d/a.txt",
            "1 Б",
            "01.01.2026 10:00",
            False,
        )
        seen: list[ListingItem] = []

        def context(
            candidate: ListingItem,
            _x: float,
            _y: float,
            _shift: bool,
            seen: list[ListingItem] = seen,
        ) -> bool:
            seen.append(candidate)
            return True

        view = view_class(on_activate=lambda _item: None, on_context=context)
        view.apply(ViewSettings())
        view.render((Section(items=(item,)),))

        window = Gtk.Window()
        window.set_child(view.widget)
        window.set_default_size(800, 600)
        try:
            window.present()
            _pump(0.3)

            row = _marked(view.widget)
            assert row is not None, f"{view_class.__name__}: no widget carries the item"
            ok, rect = row.compute_bounds(view.widget)
            assert ok
            middle = Graphene.Point().init(
                rect.origin.x + rect.size.width / 2,
                rect.origin.y + rect.size.height / 2,
            )
            ok, point = view.widget.compute_point(view._click_root, middle)
            assert ok

            assert view._handle_group_press(3, point.x, point.y)
            assert seen == [item]
        finally:
            window.destroy()


def test_shift_is_read_from_the_press(gtk_display) -> None:
    from gi.repository import Gdk

    from volna.views.base import _shift_held

    class Gesture:
        def __init__(self, state: Gdk.ModifierType) -> None:
            self.state = state

        def get_current_event_state(self) -> Gdk.ModifierType:
            return self.state

    assert _shift_held(Gesture(Gdk.ModifierType.SHIFT_MASK))
    assert not _shift_held(Gesture(Gdk.ModifierType.CONTROL_MASK))
    assert not _shift_held(None)
