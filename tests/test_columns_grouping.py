"""«Столбцы»: a section flows into as many height-bound columns as it needs."""

from __future__ import annotations

import pytest

pytest.importorskip("gi")

# GTK modules are imported inside the tests: importing them at module level
# would initialise GDK before the session Xvfb fixture sets DISPLAY.


def item(name: str):
    from volna.views.item import ListingItem

    return ListingItem(name, f"/d/{name}", "1 Б", "01.01.2026 00:00", False)


def view():
    from volna.views.columns import ColumnsView

    return ColumnsView(on_activate=lambda _item: None)


def section(items, header=None):
    from volna.views.base import Section

    return Section(items=items, header=header)


def _pump(seconds: float = 0.2) -> None:
    """Iterate the main loop for a fixed time: let a re-chunk lay out."""
    import time

    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def _pump_until(condition, timeout: float = 5.0) -> bool:
    """Run the main loop until ``condition`` holds; GTK lays out asynchronously."""
    import time

    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_grouped_sections_become_one_column_each(gtk_display) -> None:
    columns = view()

    columns.render(
        (
            section((item("a"), item("b")), header="Сегодня"),
            section((item("c"),), header="Вчера"),
        )
    )

    assert columns.store.get_n_items() == 2
    first = columns.store.get_item(0)
    second = columns.store.get_item(1)
    assert (first.header, [entry.name for entry in first.items]) == (
        "Сегодня",
        ["a", "b"],
    )
    assert (second.header, [entry.name for entry in second.items]) == (
        "Вчера",
        ["c"],
    )


def test_a_long_group_continues_in_the_next_column(gtk_display) -> None:
    """Before the band is laid out, the mockup's six rows per column apply."""
    columns = view()
    from volna.views.columns import BOOTSTRAP_ROWS_PER_COLUMN

    entries = tuple(item(f"f{index}") for index in range(BOOTSTRAP_ROWS_PER_COLUMN + 3))

    columns.render((section(entries, header="Сегодня"),))

    assert columns.store.get_n_items() == 2
    first, second = _columns(columns)
    assert first.header == "Сегодня"
    assert first.count == BOOTSTRAP_ROWS_PER_COLUMN + 3
    assert len(first.items) == BOOTSTRAP_ROWS_PER_COLUMN
    assert second.header is None
    assert second.count is None
    assert second.continued is True
    assert [entry.name for entry in second.items] == ["f6", "f7", "f8"]


def test_a_short_band_moves_overflow_rows_to_the_right(
    gtk_display, project_theme
) -> None:
    """Rows that no longer fit the visible band continue to the right (D7)."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.views.columns import BOOTSTRAP_ROWS_PER_COLUMN

    columns = view()
    entries = tuple(item(f"f{index:02d}") for index in range(20))
    columns.render((section(entries, header="Сегодня"),))

    window = Gtk.Window()
    window.set_default_size(900, 400)
    window.set_child(columns.widget)
    window.present()

    try:
        assert _pump_until(
            lambda: (
                0 < columns._rows_per_column < BOOTSTRAP_ROWS_PER_COLUMN
                and columns.store.get_n_items() > 1
            )
        ), (columns._rows_per_column, columns.store.get_n_items())
        _pump(0.3)

        chunks = _columns(columns)
        assert [entry.name for chunk in chunks for entry in chunk.items] == [
            entry.name for entry in entries
        ]
        assert all(len(chunk.items) <= columns._rows_per_column for chunk in chunks)
        assert chunks[0].header == "Сегодня"
        assert chunks[0].count == len(entries)
        assert all(chunk.header is None for chunk in chunks[1:])

        # Nothing falls below the band: no vertical scrollbar, the overflow
        # went to the next columns to the right.
        adjustment = columns._scroller.get_vadjustment()
        assert adjustment is not None
        assert adjustment.get_upper() <= adjustment.get_page_size()
    finally:
        window.destroy()


def test_a_tall_band_fills_the_columns(gtk_display, project_theme) -> None:
    """The columns use the band's height instead of stopping at six rows (D7)."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.views.columns import BOOTSTRAP_ROWS_PER_COLUMN

    columns = view()
    entries = tuple(item(f"f{index:02d}") for index in range(40))
    columns.render((section(entries),))

    window = Gtk.Window()
    window.set_default_size(900, 800)
    window.set_child(columns.widget)
    window.present()

    try:
        assert _pump_until(
            lambda: columns._rows_per_column > BOOTSTRAP_ROWS_PER_COLUMN
        ), columns._rows_per_column
        _pump(0.3)

        chunks = _columns(columns)
        assert [entry.name for chunk in chunks for entry in chunk.items] == [
            entry.name for entry in entries
        ]
        assert len(chunks[0].items) == columns._rows_per_column

        # A full column reaches the band's bottom: the remainder is smaller
        # than one row, not rows' worth of free space under the last element.
        adjustment = columns._scroller.get_vadjustment()
        assert adjustment is not None
        assert adjustment.get_upper() <= adjustment.get_page_size()

        mapped = [w for w in _by_class(columns._list, "volna-col") if w.get_mapped()]
        rows = [
            row for row in _by_class(mapped[0], "volna-col-item") if row.get_mapped()
        ]
        found, bounds = rows[-1].compute_bounds(columns._list)
        assert found
        gap = adjustment.get_page_size() - (bounds.get_y() + bounds.get_height())
        row_height = columns._measured_height("volna-col-item")
        assert 0 <= gap < row_height, (gap, row_height)
    finally:
        window.destroy()


def test_a_taller_band_rechunks_the_columns(gtk_display, project_theme) -> None:
    """Hiding a panel makes the band taller; the listing re-chunks (not just one).

    A panel toggle is a height change, and the row count must follow it: a
    stale chunking leaves every column short and the band's bottom empty.
    """
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.views.columns import BOOTSTRAP_ROWS_PER_COLUMN

    columns = view()
    entries = tuple(item(f"f{index:02d}") for index in range(40))
    columns.render((section(entries),))

    band = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    band.append(columns.widget)
    filler = Gtk.Box()
    filler.set_size_request(-1, 300)
    band.append(filler)

    window = Gtk.Window()
    window.set_default_size(900, 700)
    window.set_child(band)
    window.present()

    try:
        assert _pump_until(
            lambda: 0 < columns._rows_per_column < BOOTSTRAP_ROWS_PER_COLUMN
        ), columns._rows_per_column
        short = columns._rows_per_column

        filler.set_visible(False)

        assert _pump_until(
            lambda: columns._rows_per_column > BOOTSTRAP_ROWS_PER_COLUMN
        ), (short, columns._rows_per_column)
        assert len(_columns(columns)[0].items) == columns._rows_per_column
    finally:
        window.destroy()


def test_flat_listing_keeps_headerless_columns(gtk_display) -> None:
    from volna.views.columns import BOOTSTRAP_ROWS_PER_COLUMN

    columns = view()
    entries = tuple(item(f"f{index}") for index in range(BOOTSTRAP_ROWS_PER_COLUMN + 1))

    columns.render((section(entries),))

    assert columns.store.get_n_items() == 2
    assert [len(column.items) for column in _columns(columns)] == [
        BOOTSTRAP_ROWS_PER_COLUMN,
        1,
    ]
    assert all(column.header is None for column in _columns(columns))


def _walk(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root, name: str) -> list:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def test_continuation_columns_keep_the_header_band_and_align_rows(
    gtk_display, project_theme
) -> None:
    """A continued section reads as one header band: rows start at one height."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    columns = view()
    entries = tuple(item(f"f{index:02d}") for index in range(20))
    columns.render((section(entries, header="Сегодня"),))

    window = Gtk.Window()
    window.set_default_size(900, 400)
    window.set_child(columns.widget)
    window.present()

    assert _pump_until(
        lambda: 0 < columns._rows_per_column < 6 and columns.store.get_n_items() > 2
    )

    try:
        # Every visible column of the section, including the continuations,
        # carries the caption band; only the first one has the text.
        bands = [
            band
            for band in _by_class(columns._list, "volna-col-head")
            if band.get_mapped()
        ]
        assert len(bands) >= 3
        captions = [
            band for band in bands if not band.has_css_class("volna-col-head-continued")
        ]
        assert len(captions) == 1

        # The first row of every column starts at the same y: the header band
        # keeps the continuations aligned with the captioned column.
        first_rows = []
        for column_widget in _by_class(columns._list, "volna-col"):
            if not column_widget.get_mapped():
                continue
            rows = [
                widget
                for widget in _by_class(column_widget, "volna-col-item")
                if widget.get_mapped()
            ]
            if rows:
                found, bounds = rows[0].compute_bounds(columns._list)
                assert found
                first_rows.append(round(bounds.get_y()))

        assert len(first_rows) >= 3, first_rows
        assert len(set(first_rows)) == 1, first_rows

        # The count stays next to the title instead of flying to the far edge.
        count = next(
            widget
            for widget in _by_class(columns._list, "volna-group-count")
            if widget.get_mapped()
        )
        caption = count.get_parent()
        found, bounds = count.compute_bounds(caption)
        assert found
        assert bounds.get_x() < caption.get_width() / 2, (
            bounds.get_x(),
            caption.get_width(),
        )
    finally:
        window.destroy()


def test_empty_grouped_listing_renders_nothing(gtk_display) -> None:
    columns = view()

    columns.render((section((), header="Сегодня"),))

    assert columns.store.get_n_items() == 0


def _columns(columns) -> list:
    return [
        columns.store.get_item(index) for index in range(columns.store.get_n_items())
    ]


def test_wrapped_names_keep_one_row_height(gtk_display, project_theme) -> None:
    """A two-line name must not make its row taller than a one-line one.

    The height-driven chunking counts rows, so a column of tall wrapped rows
    ran past the band's bottom edge when the theme reserved only 2.5143em for
    the name (issue #41).
    """
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    columns = view()
    entries = (item("short.txt"), item("h" * 90 + ".mp4"))
    columns.render((section(entries, header="Сегодня"),))

    window = Gtk.Window()
    window.set_default_size(900, 800)
    window.set_child(columns.widget)
    window.present()

    try:
        assert _pump_until(
            lambda: (
                len(
                    [
                        w
                        for w in _by_class(columns._list, "volna-col-item")
                        if w.get_mapped()
                    ]
                )
                >= 2
            )
        )
        _pump(0.3)
        rows = [
            row
            for row in _by_class(columns._list, "volna-col-item")
            if row.get_mapped()
        ]
        heights = {
            round(row.compute_bounds(columns._list)[1].get_height()) for row in rows
        }
        assert len(heights) == 1, heights
    finally:
        window.destroy()


def test_long_names_do_not_overflow_the_band(gtk_display, project_theme) -> None:
    """Long names stay inside the band: no vertical scrollbar, no clipped row."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    columns = view()
    entries = tuple(item("h" * 90 + f"-{index}") for index in range(20))
    columns.render((section(entries, header="Сегодня"),))

    window = Gtk.Window()
    window.set_default_size(900, 400)
    window.set_child(columns.widget)
    window.present()

    try:
        assert _pump_until(
            lambda: columns._rows_per_column > 0 and columns.store.get_n_items() > 1
        )
        _pump(0.3)

        adjustment = columns._scroller.get_vadjustment()
        assert adjustment is not None
        assert adjustment.get_upper() <= adjustment.get_page_size(), (
            adjustment.get_upper(),
            adjustment.get_page_size(),
        )

        rows = [
            row
            for row in _by_class(columns._list, "volna-col-item")
            if row.get_mapped()
        ]
        assert rows
        bottom = max(
            row.compute_bounds(columns._list)[1].get_y()
            + row.compute_bounds(columns._list)[1].get_height()
            for row in rows
        )
        assert bottom <= adjustment.get_page_size(), bottom
    finally:
        window.destroy()


def test_scrolled_columns_show_their_items(gtk_display, project_theme) -> None:
    """Unmapped columns are filled lazily; a visible column must show its group."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    columns = view()
    entries = tuple(item(f"f{index:03d}") for index in range(500))
    columns.render((section(entries, header="Сегодня"),))

    window = Gtk.Window()
    window.set_default_size(900, 800)
    window.set_child(columns.widget)
    window.present()

    try:
        assert _pump_until(lambda: columns.store.get_n_items() > 1)
        _pump(0.4)
        adjustment = columns._scroller.get_hadjustment()
        assert adjustment is not None
        adjustment.set_value(adjustment.get_upper() * 0.5)
        _pump(1.0)

        checked = 0
        bad: list[tuple[object, object]] = []
        for column in _by_class(columns._list, "volna-col"):
            if not column.get_mapped():
                continue

            group = column.volna_group
            rows = [
                row for row in _by_class(column, "volna-col-item") if row.get_mapped()
            ]
            if group is None or len(rows) != len(group.items):
                bad.append((group, len(rows)))
            else:
                for row, entry in zip(rows, group.items, strict=True):
                    if row.volna_item is not entry:
                        bad.append((row.volna_item, entry))
                        break

            band = column.volna_caption
            if group is not None and group.header is not None:
                titles = [
                    label.get_text() for label in _by_class(band, "volna-group-title")
                ]
                if not band.get_visible() or titles != [group.header]:
                    bad.append((titles, group.header))

            checked += 1

        assert checked > 0
        assert bad == [], bad
    finally:
        window.destroy()


def test_scrolling_fills_only_visible_columns(gtk_display, monkeypatch) -> None:
    """A scroll tick rebinds ~19 pooled columns; only mapped ones are filled."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.views import columns as columns_module

    filled = [0]
    original = columns_module.ColumnsView._fill_row

    def counting(self, row, entry, icon_size):
        filled[0] += 1
        original(self, row, entry, icon_size)

    monkeypatch.setattr(columns_module.ColumnsView, "_fill_row", counting)

    columns = view()
    entries = tuple(item(f"f{index:03d}") for index in range(2000))
    columns.render((section(entries),))

    window = Gtk.Window()
    window.set_default_size(900, 400)
    window.set_child(columns.widget)
    window.present()

    try:
        assert _pump_until(lambda: columns._rows_per_column > 0)
        _pump(0.4)
        adjustment = columns._scroller.get_hadjustment()
        assert adjustment is not None

        filled[0] = 0
        adjustment.set_value(adjustment.get_value() + adjustment.get_page_size() / 4)
        _pump(0.3)

        assert filled[0] <= columns._rows_per_column * 2, (
            filled[0],
            columns._rows_per_column,
        )
    finally:
        window.destroy()


def _by_class(root: object, name: str) -> list[object]:
    found: list[object] = []

    def walk(widget: object) -> None:
        child = widget.get_first_child()
        while child is not None:
            if child.has_css_class(name):
                found.append(child)
            walk(child)
            child = child.get_next_sibling()

    walk(root)
    return found


def test_only_on_screen_columns_build_their_rows(gtk_display, project_theme) -> None:
    """A wide model must not build a row tree for every off-screen column.

    Gtk.ListView materialises hundreds of columns to work out the horizontal
    extent; building six rows for each turned a 4000-file directory into more
    than a thousand widgets and seconds of layout. Rows are built for the
    columns in the visible band, and scrolling builds the next ones.
    """
    from gi.repository import Gtk

    entries = tuple(item(f"f{index:04d}") for index in range(600))
    columns = view()
    columns.render((section(entries),))

    window = Gtk.Window()
    window.set_default_size(420, 320)
    window.set_child(columns.widget)
    window.present()
    try:
        assert _pump_until(lambda: bool(_by_class(columns.widget, "volna-col-item")))
        rows = _by_class(columns.widget, "volna-col-item")
        assert 0 < len(rows) < len(entries) // 2, len(rows)

        last = columns.store.get_n_items() - 1
        columns._list.scroll_to(last, Gtk.ListScrollFlags.NONE)
        _pump(0.2)
        adjustment = columns._scroller.get_hadjustment()
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())

        def last_column_is_visible() -> bool:
            return any(
                row.get_mapped() and row.volna_name.get_text().startswith("f059")
                for row in _by_class(columns.widget, "volna-col-item")
            )

        assert _pump_until(last_column_is_visible, timeout=8.0), (
            "scrolling did not fill the column"
        )
        assert len(_by_class(columns.widget, "volna-col-item")) < len(entries) // 2
    finally:
        window.destroy()
