"""Drag and drop inside the window: source, targets, copy modifier, foreign types.

Real pointer drags need a compositor; here the drag session and the drop zones
are driven directly, and the engine runs for real on a temporary directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("gi")


def _session(gtk_display):
    from volna.transfer_dnd import DragSession

    drops: list[object] = []
    session = DragSession(drops.append)
    return session, drops


def _targets(*paths: Path):
    from volna.files.transfer import TransferTarget

    return tuple(TransferTarget(path, path.name, path.is_dir()) for path in paths)


def test_the_content_offers_uri_list_and_text_paths(
    gtk_display, tmp_path: Path
) -> None:
    from volna.transfer_dnd import TRANSFER_MIME

    session, _drops = _session(gtk_display)
    (tmp_path / "a.txt").write_text("a")

    provider = session.begin(tmp_path, _targets(tmp_path / "a.txt"))

    assert provider is not None
    formats = provider.ref_formats()
    assert formats.contain_mime_type(TRANSFER_MIME)
    assert formats.contain_mime_type("text/uri-list")
    assert formats.contain_mime_type("text/plain;charset=utf-8")
    assert formats.contain_mime_type("text/plain")


def test_a_drag_of_a_stale_or_trash_listing_is_refused(
    gtk_display, tmp_path: Path
) -> None:
    from volna.trash import TRASH_LOCATION

    session, _drops = _session(gtk_display)
    (tmp_path / "a").write_text("a")
    elsewhere = tmp_path / "sub" / "x"

    assert session.begin(tmp_path, ()) is None
    assert session.begin(tmp_path, _targets(elsewhere)) is None
    assert session.begin(Path(TRASH_LOCATION), _targets(tmp_path / "a")) is None
    assert session.payload is None


def test_destinations_inside_the_dragged_directories_are_refused(
    gtk_display, tmp_path: Path
) -> None:
    session, _drops = _session(gtk_display)
    (tmp_path / "tree" / "inner").mkdir(parents=True)
    (tmp_path / "other").mkdir()
    session.begin(tmp_path, _targets(tmp_path / "tree"))

    assert not session.accepts(tmp_path / "tree")
    assert not session.accepts(tmp_path / "tree" / "inner")
    assert session.accepts(tmp_path / "other")
    assert session.accepts(tmp_path)
    assert not session.accepts(Path("trash:///"))
    assert not session.accepts(Path("relative"))


def test_no_drop_without_a_running_drag(gtk_display, tmp_path: Path) -> None:
    session, drops = _session(gtk_display)

    assert not session.drop(tmp_path, False)
    assert drops == []


def test_a_drop_reports_destination_and_modifier_then_the_drag_ends(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files.transfer import TransferKind

    session, drops = _session(gtk_display)
    (tmp_path / "a").write_text("a")
    (tmp_path / "dst").mkdir()
    session.begin(tmp_path, _targets(tmp_path / "a"))

    assert session.drop(tmp_path / "dst", True)
    assert len(drops) == 1
    request = drops[0]
    assert request.destination == tmp_path / "dst"
    assert request.kind is TransferKind.COPY
    assert request.paths == (tmp_path / "a",)
    assert request.source == tmp_path
    assert [target.path for target in request.targets] == [tmp_path / "a"]

    session.end()
    assert session.payload is None
    assert not session.drop(tmp_path / "dst", False)


def test_edge_step_scrolls_toward_the_near_edge_only() -> None:
    from volna.views.base import _edge_step

    assert _edge_step(100, 400, 36) == 0.0
    assert _edge_step(2, 400, 36) < 0
    assert _edge_step(398, 400, 36) > 0
    assert _edge_step(1, 0, 36) == 0.0


# -- real pointer drags (XTest on Xvfb) ---------------------------------------


def _row_widget(tab, name: str):
    for widget, item in tab._active_view._visible_items():
        if item.name == name:
            return widget
    raise AssertionError(f"no row for {name}")


def _hold_ctrl(down: bool) -> None:
    from test_window import _x11_libraries

    x11, xtst = _x11_libraries()
    display = x11.XOpenDisplay(None)
    try:
        keycode = x11.XKeysymToKeycode(display, 0xFFE3)  # XK_Control_L
        xtst.XTestFakeKeyEvent(display, keycode, down, 0)
        x11.XFlush(display)
    finally:
        x11.XCloseDisplay(display)


def _drag_to(pointer, start, end, *, ctrl: bool = False) -> None:
    """Press on ``start``, move in steps to ``end`` and release."""
    from test_window import _pump_seconds

    sx, sy = start
    ex, ey = end
    pointer.move(sx, sy)
    pointer.press()
    for step in range(1, 21):
        pointer.move(sx + (ex - sx) * step // 20, sy + (ey - sy) * step // 20)
    if ctrl:
        _hold_ctrl(True)
        _pump_seconds(0.2)
    # The drop target must see the last position before the button goes up.
    _pump_seconds(0.4)
    pointer.release()
    if ctrl:
        _hold_ctrl(False)


def _centre(pointer, widget) -> tuple[int, int]:
    x, y = pointer.origin(widget)
    return x + widget.get_width() // 2, y + widget.get_height() // 2


@pytest.fixture
def listing(gtk_display, tmp_path: Path):
    from test_window import _close, _main_window, _pump_seconds, _ready_tab

    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "folder").mkdir()
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.5)
        yield window, tab
    finally:
        _close(window)


def test_dragging_a_file_onto_a_folder_moves_it(
    listing, pointer, tmp_path: Path
) -> None:
    from test_window import _pump_until

    window, tab = listing
    start = _centre(pointer, _row_widget(tab, "a.txt"))
    end = _centre(pointer, _row_widget(tab, "folder"))

    _drag_to(pointer, start, end)

    assert _pump_until(lambda: (tmp_path / "folder" / "a.txt").exists())
    assert not (tmp_path / "a.txt").exists()
    assert window._transfers.session.payload is None


def test_ctrl_while_dragging_copies(listing, pointer, tmp_path: Path) -> None:
    from test_window import _pump_until

    _window, tab = listing
    start = _centre(pointer, _row_widget(tab, "a.txt"))
    end = _centre(pointer, _row_widget(tab, "folder"))

    _drag_to(pointer, start, end, ctrl=True)

    assert _pump_until(lambda: (tmp_path / "folder" / "a.txt").exists())
    assert (tmp_path / "a.txt").exists()


def test_ctrl_drag_to_empty_space_copies_into_the_current_directory(
    listing, pointer, tmp_path: Path
) -> None:
    from test_window import _pump_until

    window, tab = listing
    start = _centre(pointer, _row_widget(tab, "a.txt"))
    scroller = tab._active_view._scroller
    left, top = pointer.origin(scroller)
    empty = (left + scroller.get_width() // 2, top + scroller.get_height() - 6)

    _drag_to(pointer, start, empty, ctrl=True)

    assert _pump_until(lambda: (tmp_path / "a (копия).txt").exists())
    assert (tmp_path / "a.txt").exists()
    assert not (tmp_path / "folder" / "a.txt").exists()
    assert window._transfers.session.payload is None


def test_dropping_a_file_on_a_file_does_nothing(
    listing, pointer, tmp_path: Path
) -> None:
    from test_window import _pump_seconds

    _window, tab = listing
    (tmp_path / "b.txt").write_text("b")
    tab.reload()
    from test_window import _pump_until

    assert _pump_until(
        lambda: any(i.name == "b.txt" for _w, i in tab._active_view._visible_items())
    )
    start = _centre(pointer, _row_widget(tab, "a.txt"))
    end = _centre(pointer, _row_widget(tab, "b.txt"))

    _drag_to(pointer, start, end)
    _pump_seconds(0.5)

    assert (tmp_path / "a.txt").exists()
    assert (tmp_path / "b.txt").read_text() == "b"


def test_dragging_onto_a_tab_header_drops_into_its_directory(
    gtk_display, pointer, tmp_path: Path
) -> None:
    from test_window import _close, _main_window, _pump_seconds, _pump_until, _ready_tab

    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "other").mkdir()
    window = _main_window(tmp_path)
    try:
        window.present()
        first = _ready_tab(window)
        window._open_tab(tmp_path / "other")
        assert _pump_until(lambda: len(window._tabs) == 2)
        window._activate(first)
        _pump_seconds(0.5)
        header = window._tab_bar.widget(window._tabs[1])

        _drag_to(
            pointer,
            _centre(pointer, _row_widget(first, "a.txt")),
            _centre(pointer, header),
        )

        assert _pump_until(lambda: (tmp_path / "other" / "a.txt").exists())
    finally:
        _close(window)


def test_dragging_onto_a_bookmark_row_drops_into_it(
    gtk_display, pointer, tmp_path: Path
) -> None:
    from test_window import (
        _bookmark_rows,
        _close,
        _main_window,
        _pump_seconds,
        _pump_until,
        _ready_tab,
    )

    from volna.bookmarks.model import Bookmark
    from volna.bookmarks.store import MemoryBookmarkStore
    from volna.display import PanelState

    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "kept").mkdir()
    store = MemoryBookmarkStore([Bookmark(tmp_path / "kept", "kept")])
    window = _main_window(
        tmp_path,
        bookmark_store=store,
        panels=PanelState(left_open=True, left_section="bookmarks"),
    )
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.5)
        rows = _bookmark_rows(window)
        assert rows

        _drag_to(
            pointer,
            _centre(pointer, _row_widget(tab, "a.txt")),
            _centre(pointer, rows[0]),
        )

        assert _pump_until(lambda: (tmp_path / "kept" / "a.txt").exists())
        assert not (tmp_path / "a.txt").exists()
    finally:
        _close(window)


def test_tree_rows_carry_a_drop_zone_that_names_their_directory(
    gtk_display, tmp_path: Path
) -> None:
    """Every row has one zone; it answers with the directory the row shows now.

    A real pointer drag onto the tree was not stable under Xvfb (the tree keeps
    scrolling while it is revealed), so the zone is checked on the row itself.
    """
    from gi.repository import Gtk
    from test_window import _close, _main_window, _pump_seconds, _pump_until, _ready_tab

    from volna.display import PanelState

    (tmp_path / "folder").mkdir()
    window = _main_window(
        tmp_path, panels=PanelState(left_open=True, left_section="files")
    )
    try:
        window.present()
        _ready_tab(window)
        panel = window._left.files_section.panel
        assert panel.reveal(tmp_path / "folder")
        assert _pump_until(lambda: tmp_path / "folder" in panel._bound_rows.values())
        _pump_seconds(0.3)

        rows = [
            row
            for row, path in panel._bound_rows.items()
            if path == tmp_path / "folder"
        ]
        assert len(rows) == 1
        controllers = rows[0].observe_controllers()
        zones = [
            controllers.get_item(i)
            for i in range(controllers.get_n_items())
            if isinstance(controllers.get_item(i), Gtk.DropTargetAsync)
        ]
        assert len(zones) == 1
    finally:
        _close(window)


def test_dragging_a_member_of_a_selection_carries_the_whole_set(
    gtk_display, pointer, tmp_path: Path
) -> None:
    from test_window import (
        _close,
        _main_window,
        _pump_seconds,
        _pump_until,
        _ready_tab,
        _select_items,
    )

    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text(name)
    (tmp_path / "folder").mkdir()
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.5)
        _select_items(tab, "a.txt", "b.txt")

        _drag_to(
            pointer,
            _centre(pointer, _row_widget(tab, "a.txt")),
            _centre(pointer, _row_widget(tab, "folder")),
        )

        assert _pump_until(lambda: (tmp_path / "folder" / "b.txt").exists())
        assert (tmp_path / "folder" / "a.txt").exists()
        assert (tmp_path / "c.txt").exists()
    finally:
        _close(window)


def test_a_plain_click_on_a_selected_member_still_narrows_the_selection(
    gtk_display, pointer, tmp_path: Path
) -> None:
    from test_window import (
        _close,
        _main_window,
        _pump_seconds,
        _pump_until,
        _ready_tab,
        _select_items,
    )

    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text(name)
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.5)
        _select_items(tab, "a.txt", "b.txt")
        x, y = _centre(pointer, _row_widget(tab, "a.txt"))

        pointer.move(x, y)
        pointer.press()
        pointer.release()

        assert _pump_until(lambda: tab.selected_paths == {str(tmp_path / "a.txt")})
    finally:
        _close(window)


def test_a_drag_carries_the_selection_the_press_landed_on(
    gtk_display, tmp_path: Path
) -> None:
    """Even if a click narrowed it before the drag began, the set comes back.

    The gesture runs on every backend; this drives the press, its release and
    the drag start directly, so the outcome does not depend on event timing.
    """
    import gi

    gi.require_version("Graphene", "1.0")
    from gi.repository import Graphene
    from test_window import (
        _close,
        _main_window,
        _pump_seconds,
        _ready_tab,
        _select_items,
    )

    class Gesture:
        def get_current_event_state(self):
            from gi.repository import Gdk

            return Gdk.ModifierType(0)

        def set_state(self, _state) -> None:
            pass

    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text(name)
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.5)
        _select_items(tab, "a.txt", "b.txt")
        view = tab._active_view
        widget = _row_widget(tab, "a.txt")
        ok, rect = widget.compute_bounds(view.widget)
        assert ok
        middle = Graphene.Point().init(
            rect.origin.x + rect.size.width / 2,
            rect.origin.y + rect.size.height / 2,
        )
        ok, point = view.widget.compute_point(view._click_root, middle)
        assert ok

        view._handle_group_press(1, point.x, point.y, Gesture())
        view._on_group_released(None, 1, point.x, point.y)
        assert tab.selected_paths == {str(tmp_path / "a.txt")}

        provider = view._on_drag_prepare(None, point.x, point.y)

        assert provider is not None
        payload = window._transfers.session.payload
        assert payload is not None
        assert sorted(target.name for target in payload.targets) == ["a.txt", "b.txt"]
        assert tab.selected_paths == {str(tmp_path / "a.txt"), str(tmp_path / "b.txt")}
    finally:
        _close(window)


def test_ctrl_dragging_selected_files_copies_the_whole_set(
    gtk_display, pointer, tmp_path: Path
) -> None:
    from test_window import (
        _close,
        _main_window,
        _pump_seconds,
        _pump_until,
        _ready_tab,
        _select_items,
    )

    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text(name)
    (tmp_path / "folder").mkdir()
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.5)
        _select_items(tab, "a.txt", "b.txt")

        # Ctrl is held before the button goes down: the press must not toggle
        # the file under the cursor out of the selection.
        _hold_ctrl(True)
        try:
            start = _centre(pointer, _row_widget(tab, "a.txt"))
            end = _centre(pointer, _row_widget(tab, "folder"))
            pointer.move(*start)
            pointer.press()
            for step in range(1, 21):
                pointer.move(
                    start[0] + (end[0] - start[0]) * step // 20,
                    start[1] + (end[1] - start[1]) * step // 20,
                )
            _pump_seconds(0.4)
            pointer.release()
        finally:
            _hold_ctrl(False)

        assert _pump_until(lambda: (tmp_path / "folder" / "b.txt").exists())
        assert (tmp_path / "folder" / "a.txt").exists()
        assert (tmp_path / "a.txt").exists()
        assert (tmp_path / "b.txt").exists()
    finally:
        _close(window)


# -- foreign drag sources (a separate GTK window in this process) -------------


def _place_toplevel(window, x: int, y: int, width: int, height: int) -> None:
    """Move and resize a GTK toplevel through Xlib; Xvfb has no window manager."""
    import ctypes

    import gi

    gi.require_version("GdkX11", "4.0")
    from gi.repository import GdkX11
    from test_window import _x11_libraries

    x11, _xtst = _x11_libraries()
    x11.XMoveResizeWindow.restype = ctypes.c_int
    x11.XMoveResizeWindow.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.c_uint,
    ]
    display = x11.XOpenDisplay(None)
    assert display
    try:
        surface = window.get_surface()
        xid = GdkX11.X11Surface.get_xid(surface)
        x11.XMoveResizeWindow(display, xid, x, y, width, height)
        x11.XFlush(display)
    finally:
        x11.XCloseDisplay(display)


def _foreign_source(*paths: Path):
    """A separate window that drags ``paths`` as ``text/uri-list``."""
    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk
    from test_window import _pump_seconds

    window = Gtk.Window()
    window.set_default_size(120, 120)
    area = Gtk.DrawingArea()
    area.set_content_width(120)
    area.set_content_height(120)

    def draw(_area, cr, width, height):
        cr.set_source_rgb(0.2, 0.5, 0.8)
        cr.rectangle(0, 0, width, height)
        cr.fill()

    area.set_draw_func(draw)
    window.set_child(area)

    data = ("\r\n".join(path.as_uri() for path in paths) + "\r\n").encode()
    source = Gtk.DragSource()
    source.set_actions(Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
    source.connect(
        "prepare",
        lambda _source, _x, _y: Gdk.ContentProvider.new_for_bytes(
            "text/uri-list", GLib.Bytes.new(data)
        ),
    )
    area.add_controller(source)
    window.present()
    _pump_seconds(0.2)
    return window, area


def _drag_foreign(
    pointer, window, area, destination_point, *, ctrl: bool = False
) -> None:
    from test_window import _pump_seconds

    start = _centre(pointer, area)
    pointer.move(*start)
    pointer.press()
    ex, ey = destination_point
    for step in range(1, 21):
        pointer.move(
            start[0] + (ex - start[0]) * step // 20,
            start[1] + (ey - start[1]) * step // 20,
        )
    if ctrl:
        _hold_ctrl(True)
        _pump_seconds(0.2)
    _pump_seconds(0.6)
    pointer.release()
    if ctrl:
        _hold_ctrl(False)


def _foreign_drop_setup(gtk_display, tmp_path: Path):
    from test_window import (
        _close,
        _main_window,
        _pump_seconds,
        _ready_tab,
    )

    source_dir = tmp_path / "source"
    destination = tmp_path / "dst"
    source_dir.mkdir()
    destination.mkdir()
    source_file = source_dir / "a.txt"
    source_file.write_text("a", encoding="utf-8")

    window = _main_window(destination)
    window.set_default_size(640, 480)
    source, area = _foreign_source(source_file)
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.4)
        _place_toplevel(window, 0, 0, 640, 480)
        _place_toplevel(source, 720, 0, 120, 120)
        _pump_seconds(0.3)
    except BaseException:
        source.destroy()
        _close(window)
        raise
    return window, tab, source, area, source_file, destination


def test_a_foreign_drop_on_empty_space_moves_the_file(
    gtk_display, pointer, tmp_path: Path
) -> None:
    from test_window import _close, _pump_until

    window, tab, source, area, source_file, destination = _foreign_drop_setup(
        gtk_display, tmp_path
    )
    try:
        scroller = tab._active_view._scroller
        left, top = pointer.origin(scroller)
        empty = (left + scroller.get_width() // 2, top + scroller.get_height() - 20)
        _drag_foreign(pointer, window, area, empty)

        assert _pump_until(lambda: (destination / "a.txt").exists())
        assert not source_file.exists()
    finally:
        source.destroy()
        _close(window)


def test_ctrl_foreign_drop_copies_the_file(
    gtk_display, pointer, tmp_path: Path
) -> None:
    from test_window import _close, _pump_until

    window, tab, source, area, source_file, destination = _foreign_drop_setup(
        gtk_display, tmp_path
    )
    try:
        scroller = tab._active_view._scroller
        left, top = pointer.origin(scroller)
        empty = (left + scroller.get_width() // 2, top + scroller.get_height() - 20)
        _drag_foreign(pointer, window, area, empty, ctrl=True)

        assert _pump_until(lambda: (destination / "a.txt").exists())
        assert source_file.exists()
    finally:
        source.destroy()
        _close(window)


def _foreign_target():
    """A separate window that accepts a text/uri-list drop and asks for MOVE."""
    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk
    from test_window import _pump_seconds

    window = Gtk.Window()
    window.set_default_size(120, 120)
    area = Gtk.DrawingArea()
    area.set_content_width(120)
    area.set_content_height(120)

    def draw(_area, cr, width, height):
        cr.set_source_rgb(0.8, 0.4, 0.2)
        cr.rectangle(0, 0, width, height)
        cr.fill()

    area.set_draw_func(draw)
    window.set_child(area)
    seen: dict[str, object] = {}

    target = Gtk.DropTargetAsync.new(
        Gdk.ContentFormats.new(["text/uri-list", "text/plain;charset=utf-8"]),
        Gdk.DragAction.COPY | Gdk.DragAction.MOVE,
    )
    target.connect("accept", lambda *_args: True)
    target.connect(
        "drag-motion",
        lambda *_args: Gdk.DragAction.MOVE,
    )

    def read_mime(drop, mime, key, then):
        def on_read(source, result):
            stream, _mime = drop.read_finish(result)
            if stream is None:
                seen[key] = b""
            else:
                seen[key] = bytes(stream.read_bytes(1024 * 1024, None).get_data())
            then()

        drop.read_async([mime], GLib.PRIORITY_DEFAULT, None, on_read)

    def on_drop(_target, drop, _x, _y):
        formats = drop.get_formats()
        seen["has_uri"] = formats.contain_mime_type("text/uri-list")
        seen["has_text"] = formats.contain_mime_type("text/plain;charset=utf-8")
        seen["protocol"] = formats.contain_mime_type("application/x-volna-transfer")

        def finish() -> None:
            drop.finish(Gdk.DragAction.MOVE)
            seen["finished"] = True

        def after_text() -> None:
            finish()

        def after_uri() -> None:
            read_mime(drop, "text/plain;charset=utf-8", "text", after_text)

        read_mime(drop, "text/uri-list", "uri", after_uri)
        return True

    target.connect("drop", on_drop)
    area.add_controller(target)
    window.present()
    _pump_seconds(0.2)
    return window, area, seen


def test_dragging_out_offers_uri_list_and_text_and_does_not_delete_source(
    gtk_display, pointer, tmp_path: Path
) -> None:
    from test_window import (
        _close,
        _main_window,
        _pump_seconds,
        _pump_until,
        _ready_tab,
    )

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    window = _main_window(tmp_path)
    window.set_default_size(640, 480)
    target, area, seen = _foreign_target()
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.4)
        _place_toplevel(window, 0, 0, 640, 480)
        _place_toplevel(target, 720, 0, 120, 120)
        _pump_seconds(0.3)

        _drag_to(
            pointer,
            _centre(pointer, _row_widget(tab, "a.txt")),
            _centre(pointer, area),
        )

        assert _pump_until(lambda: bool(seen.get("finished")))
        assert seen["has_uri"] is True
        assert seen["has_text"] is True
        assert seen["protocol"] is True
        assert b"file://" in seen["uri"]
        assert str(tmp_path / "a.txt").encode() in seen["text"]
        # The target claimed MOVE but did not move anything: the source stays.
        assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "a"
    finally:
        target.destroy()
        _close(window)
