"""Press routing for listing items in all three view modes.

The group-menu tests cover captions; this module covers the item path that
trash restore and the selection use: the view picks the row widget under the
pointer, walks up to the widget its factory marked with ``volna_item`` and
hands the item to the tab with coordinates relative to the view root. The
primary button reports the item and the modifiers; the view does not claim the
press, so double-click activation keeps working.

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


def _marked_for(root: object, path: str) -> object | None:
    stack = [root]
    while stack:
        widget = stack.pop()
        item = getattr(widget, "volna_item", None)
        if item is not None and item.path == path:
            return widget
        child = widget.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return None


def _painted(view: object, path: str, css_class: str = "volna-selected") -> bool:
    widget = _marked_for(view.widget, path)
    assert widget is not None, f"no widget shows {path}"

    return widget.has_css_class(css_class)


def _point(view: object, widget: object) -> object:
    import gi

    gi.require_version("Graphene", "1.0")
    from gi.repository import Graphene

    ok, rect = widget.compute_bounds(view.widget)
    assert ok
    middle = Graphene.Point().init(
        rect.origin.x + rect.size.width / 2, rect.origin.y + rect.size.height / 2
    )
    ok, point = view.widget.compute_point(view._click_root, middle)
    assert ok
    return point


class _Gesture:
    """The parts of a click gesture the routing reads."""

    def __init__(self, ctrl: bool = False, shift: bool = False) -> None:
        from gi.repository import Gdk

        self._state = Gdk.ModifierType(0)
        if ctrl:
            self._state |= Gdk.ModifierType.CONTROL_MASK
        if shift:
            self._state |= Gdk.ModifierType.SHIFT_MASK

    def get_current_event_state(self):
        return self._state

    def set_state(self, _state) -> None:
        pass


def test_a_primary_press_reports_the_item_and_its_modifiers(gtk_display) -> None:
    """The view routes the press; the tab decides what it selects."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.display import ViewSettings
    from volna.views.base import ItemPress, Section
    from volna.views.columns import ColumnsView
    from volna.views.details import DetailsView
    from volna.views.icons import IconsView
    from volna.views.item import ListingItem

    for view_class in (DetailsView, IconsView, ColumnsView):
        item = ListingItem("a.txt", "/d/a.txt", "1 Б", "01.01.2026 10:00", False)
        seen: list[ItemPress] = []
        view = view_class(on_activate=lambda _item: None, on_select=seen.append)
        view.apply(ViewSettings())
        view.render((Section(items=(item,)),))

        window = Gtk.Window()
        window.set_child(view.widget)
        window.set_default_size(800, 600)
        try:
            window.present()
            _pump(0.3)

            marked = _marked(view.widget)
            assert marked is not None, view_class.__name__
            point = _point(view, marked)

            assert not view._handle_group_press(
                1, point.x, point.y, _Gesture(ctrl=True, shift=True)
            ), f"{view_class.__name__}: a primary press must not be claimed"
            assert seen == [ItemPress(item, ctrl=True, shift=True)]
        finally:
            window.destroy()


def test_a_primary_press_on_empty_space_clears_the_selection(gtk_display) -> None:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.display import ViewSettings
    from volna.views.base import Section
    from volna.views.columns import ColumnsView
    from volna.views.details import DetailsView
    from volna.views.icons import IconsView
    from volna.views.item import ListingItem

    for view_class in (DetailsView, IconsView, ColumnsView):
        item = ListingItem("a.txt", "/d/a.txt", "1 Б", "01.01.2026 10:00", False)
        cleared: list[bool] = []
        view = view_class(
            on_activate=lambda _item: None,
            on_clear_selection=lambda cleared=cleared: cleared.append(True),
        )
        view.apply(ViewSettings())
        view.render((Section(items=(item,)),))

        window = Gtk.Window()
        window.set_child(view.widget)
        window.set_default_size(800, 600)
        try:
            window.present()
            _pump(0.3)

            height = view.widget.get_height()
            assert not view._handle_group_press(1, 20, height - 4, _Gesture())
            assert cleared == [True], view_class.__name__
        finally:
            window.destroy()


def test_the_view_paints_only_the_selected_item(gtk_display) -> None:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.display import ViewSettings
    from volna.views.base import Section
    from volna.views.columns import ColumnsView
    from volna.views.details import DetailsView
    from volna.views.icons import IconsView
    from volna.views.item import ListingItem

    first = ListingItem("a.txt", "/d/a.txt", "1 Б", "01.01.2026 10:00", False)
    second = ListingItem("b.txt", "/d/b.txt", "2 Б", "02.01.2026 10:00", False)

    for view_class in (DetailsView, IconsView, ColumnsView):
        view = view_class(on_activate=lambda _item: None)
        view.apply(ViewSettings())
        view.render((Section(items=(first, second)),))

        window = Gtk.Window()
        window.set_child(view.widget)
        window.set_default_size(800, 600)
        try:
            window.present()
            _pump(0.3)

            view.show_selection(frozenset({second.path}), second.path)
            _pump(0.05)

            assert _painted(view, second.path), view_class.__name__
            assert _painted(view, second.path, "volna-current")
            assert not _painted(view, first.path)

            view.show_selection(frozenset(), None)
            _pump(0.05)
            assert not _painted(view, second.path)
            assert not _painted(view, second.path, "volna-current")
        finally:
            window.destroy()


def test_a_rerender_drops_the_state_of_the_previous_listing(gtk_display) -> None:
    """A row rebuilt for another item must not keep the old selection fill."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.display import ViewSettings
    from volna.views.base import Section
    from volna.views.columns import ColumnsView
    from volna.views.details import DetailsView
    from volna.views.icons import IconsView
    from volna.views.item import ListingItem

    first = ListingItem("a.txt", "/d/a.txt", "1 Б", "01.01.2026 10:00", False)
    second = ListingItem("b.txt", "/d/b.txt", "2 Б", "02.01.2026 10:00", False)

    for view_class in (DetailsView, IconsView, ColumnsView):
        view = view_class(on_activate=lambda _item: None)
        view.apply(ViewSettings())
        view.render((Section(items=(first,)),))

        window = Gtk.Window()
        window.set_child(view.widget)
        window.set_default_size(800, 600)
        try:
            window.present()
            _pump(0.3)
            view.show_selection(frozenset({first.path}), first.path)
            _pump(0.05)

            # The same rows now show another item; the tab repaints after the
            # render, and the factory rebinds each recycled widget.
            view.render((Section(items=(second,)),))
            view.show_selection(frozenset(), None)
            _pump(0.3)

            assert not _painted(view, second.path), view_class.__name__
            assert not _painted(view, second.path, "volna-current")
        finally:
            window.destroy()


def test_visible_paths_keep_the_reading_order_and_skip_captions(gtk_display) -> None:
    """Shift+click and Ctrl+A range over items, never over a group caption.

    A collapsed group is not on screen, so its items are not in the order
    either — a range from before it to after it must jump it. «Столбцы» have
    static captions and no collapse, so the case is asserted for the two
    modes that fold (design/grouping.md §12).
    """
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.display import ViewSettings
    from volna.views.base import Section
    from volna.views.details import DetailsView
    from volna.views.icons import IconsView
    from volna.views.item import ListingItem

    def item(name: str) -> ListingItem:
        return ListingItem(name, f"/d/{name}", "1 Б", "01.01.2026 10:00", False)

    first, second, third, fourth = (item(name) for name in "abcd")

    for view_class in (DetailsView, IconsView):
        view = view_class(on_activate=lambda _item: None)
        view.apply(ViewSettings())
        view.render(
            (
                Section(items=(first, second), header="Сегодня", key="today"),
                Section(
                    items=(third,),
                    header="Вчера",
                    key="yesterday",
                    collapsed=True,
                ),
                Section(items=(fourth,), header="Раньше", key="older"),
            )
        )

        window = Gtk.Window()
        window.set_child(view.widget)
        window.set_default_size(800, 600)
        try:
            window.present()
            _pump(0.3)

            assert view.visible_paths() == (first.path, second.path, fourth.path), (
                view_class.__name__
            )
            assert view.paths_between(first.path, fourth.path) == (
                first.path,
                second.path,
                fourth.path,
            ), view_class.__name__
        finally:
            window.destroy()


def _icons_view(items: list, **kwargs):
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.display import ViewSettings
    from volna.views.base import Section
    from volna.views.icons import IconsView

    view = IconsView(on_activate=lambda _item: None, **kwargs)
    view.apply(ViewSettings())
    view.render((Section(items=tuple(items)),))

    window = Gtk.Window()
    window.set_child(view.widget)
    window.set_default_size(800, 600)
    window.present()
    _pump(0.3)
    return view, window


def _drag_over_empty_space(pointer, view, *, covered: bool = True) -> None:
    """Press below the tiles and drag up until the band covers them."""
    origin = pointer.origin(view.widget)
    pointer.move(origin[0] + 10, origin[1] + 480)
    pointer.press()
    if covered:
        pointer.move(origin[0] + 500, origin[1] + 5)
    else:
        pointer.move(origin[0] + 10, origin[1] + 400)
    pointer.release()


def test_a_drag_on_empty_space_band_selects_what_it_covers(
    gtk_display, pointer
) -> None:
    """A rubber band reports the items under the rectangle, live."""
    from volna.views.item import ListingItem

    first = ListingItem("a.txt", "/d/a.txt", "1 Б", "01.01.2026 10:00", False)
    second = ListingItem("b.txt", "/d/b.txt", "2 Б", "02.01.2026 10:00", False)
    reports: list[frozenset[str]] = []
    view, window = _icons_view([first, second], on_band=reports.append)
    try:
        _drag_over_empty_space(pointer, view)

        assert reports, "the band reported nothing"
        assert reports[-1] == frozenset({first.path, second.path})
        assert not view._band.get_visible(), "the band stayed on screen"
    finally:
        window.destroy()


def test_the_band_is_visible_while_the_pointer_moves(gtk_display, pointer) -> None:
    from volna.views.item import ListingItem

    item = ListingItem("a.txt", "/d/a.txt", "1 Б", "01.01.2026 10:00", False)
    reports: list[frozenset[str]] = []
    view, window = _icons_view([item], on_band=reports.append)
    try:
        origin = pointer.origin(view.widget)
        pointer.move(origin[0] + 10, origin[1] + 480)
        pointer.press()
        pointer.move(origin[0] + 500, origin[1] + 5)

        assert view._band.get_visible(), "no rectangle while dragging"
        assert reports and reports[-1] == frozenset({item.path})

        pointer.release()
        assert not view._band.get_visible()
    finally:
        window.destroy()


def test_a_drag_that_starts_on_an_item_does_not_band(gtk_display, pointer) -> None:
    """The item owns the drag: a double click or a column resize must not band."""
    from volna.views.item import ListingItem

    item = ListingItem("a.txt", "/d/a.txt", "1 Б", "01.01.2026 10:00", False)
    reports: list[frozenset[str]] = []
    view, window = _icons_view([item], on_band=reports.append)
    try:
        tile = _marked_for(view.widget, item.path)
        assert tile is not None
        origin = pointer.origin(view.widget)
        ok, rect = tile.compute_bounds(view.widget)
        pointer.move(
            origin[0] + int(rect.origin.x) + 5, origin[1] + int(rect.origin.y) + 5
        )
        pointer.press()
        pointer.move(origin[0] + 600, origin[1] + 300)
        pointer.release()

        assert reports == []
    finally:
        window.destroy()


def test_a_cancelled_band_restores_what_it_replaced(gtk_display) -> None:
    from gi.repository import Gdk

    from volna.views.item import ListingItem

    kept = ListingItem("a.txt", "/d/a.txt", "1 Б", "01.01.2026 10:00", False)
    covered = ListingItem("b.txt", "/d/b.txt", "2 Б", "02.01.2026 10:00", False)
    reports: list[frozenset[str]] = []
    view, window = _icons_view([kept, covered], on_band=reports.append)
    try:
        view.show_selection(frozenset({kept.path}), kept.path)

        class Gesture:
            def get_current_event_state(self):
                return Gdk.ModifierType.CONTROL_MASK

            def set_state(self, _state) -> None:
                pass

        gesture = Gesture()
        view._on_band_begin(gesture, 10.0, 400.0)
        view._on_band_update(gesture, 500.0, -380.0)
        assert reports[-1] == frozenset({kept.path, covered.path})

        view._on_band_cancel(gesture)

        assert reports[-1] == frozenset({kept.path}), (
            "the abandoned drag kept the preview"
        )
        assert not view._band.get_visible()
    finally:
        window.destroy()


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
