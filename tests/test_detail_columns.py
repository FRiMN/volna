"""Resizable «Подробности» columns and the global table layout (issue #27, D30).

The column view's resize gesture lives inside ``Gtk.ColumnView``: the widget
tests below drag a real pointer over the header with XTest, so the check covers
the path a user actually takes, not only ``set_fixed_width``.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.display import (  # noqa: E402
    DATE_MIN_WIDTH,
    DEFAULT_FOLDER_SIZE_DEPTH,
    DEFAULT_INTERFACE_LANGUAGE,
    DEFAULT_LOW_SPACE_THRESHOLD,
    DEFAULT_STARTUP_DIRECTORY,
    SIZE_MAX_WIDTH,
    SIZE_MIN_WIDTH,
    ColumnWidths,
    FolderSizeDepth,
    InterfaceLanguage,
    PanelState,
    PlacesState,
    SettingsDocument,
    StartupDirectory,
    Theme,
    ViewMode,
    ViewSettings,
)
from volna.views.item import ListingItem  # noqa: E402

SIZE_TEXT = "1,2 МиБ"
DATE_TEXT = "23.11.2026 10:12"


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _pump(seconds: float = 0.2) -> None:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def _pump_until(condition: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        _pump(0.02)

    return False


def _items() -> tuple[ListingItem, ...]:
    return tuple(
        ListingItem(
            f"file-{index}.txt",
            f"/tmp/listing/file-{index}.txt",
            SIZE_TEXT,
            DATE_TEXT,
            False,
        )
        for index in range(3)
    )


def _details_view(reported: list[ColumnWidths] | None = None):
    from volna.views.details import DetailsView

    return DetailsView(
        on_activate=lambda _item: None,
        on_column_widths=(reported.append if reported is not None else None),
    )


@contextmanager
def _presented(
    view: object, *, width: int = 800, height: int = 400
) -> Iterator[object]:
    from gi.repository import Gtk

    from volna.views.base import Section

    view.render((Section(items=_items()),))
    window = Gtk.Window()
    window.set_default_size(width, height)
    window.set_child(view.widget)
    window.present()
    try:
        assert _pump_until(lambda: window.get_mapped() and view.widget.get_width() > 0)
        _pump(0.3)
        yield window
    finally:
        window.destroy()


def _column_view(window: object) -> object:
    from gi.repository import Gtk

    return next(
        widget for widget in _walk(window) if isinstance(widget, Gtk.ColumnView)
    )


def _columns(window: object) -> list[object]:
    model = _column_view(window).get_columns()
    return [model.get_item(index) for index in range(model.get_n_items())]


def _column(window: object, title: str) -> object:
    return next(column for column in _columns(window) if column.get_title() == title)


def _cell_bounds(window: object, text: str) -> tuple[float, float, float]:
    """The allocated rectangle of the row cell that shows ``text``."""
    from gi.repository import Gtk

    for widget in _walk(window):
        if type(widget).__name__ != "GtkColumnViewCellWidget":
            continue

        labels = [
            child
            for child in _walk(widget)
            if isinstance(child, Gtk.Label) and child.get_text() == text
        ]
        if not labels:
            continue

        found, rect = widget.compute_bounds(window)
        assert found
        return rect.origin.x, rect.origin.y, rect.size.width

    raise AssertionError(f"no cell with {text!r}")


def _header_middle(window: object, title: str) -> float:
    from gi.repository import Gtk

    label = next(
        widget
        for widget in _walk(window)
        if isinstance(widget, Gtk.Label) and widget.get_text() == title
    )
    found, rect = label.compute_bounds(window)
    assert found
    return rect.origin.y + rect.size.height / 2


def _drag_edge(view: object, pointer: object, text: str, dx: int) -> None:
    """Grab the left edge of the column that shows ``text`` and drag it."""
    widget = view.widget
    x, _y, _width = _cell_bounds(widget, text)
    origin_x, origin_y = pointer.origin(widget)
    pointer.drag(
        origin_x + int(x) - 2,
        origin_y + int(_header_middle(widget, "Размер")),
        dx,
    )
    _pump(0.3)


def test_columns_keep_their_order_and_have_no_native_handles(gtk_display) -> None:
    view = _details_view()

    with _presented(view) as window:
        columns = _columns(window)

        assert [column.get_title() for column in columns] == ["Имя", "Размер", "Дата"]
        assert columns[0].get_expand()
        # The view draws the resize affordance itself; GTK's own handle would
        # belong to the column left of the edge.
        assert not any(column.get_resizable() for column in columns)
        assert not _column_view(window).get_reorderable()


def test_dragging_the_name_size_edge_trades_name_and_size(gtk_display, pointer) -> None:
    reported: list[ColumnWidths] = []
    view = _details_view(reported)

    with _presented(view) as window:
        size = _column(window, "Размер")
        date = _column(window, "Дата")
        assert size.get_fixed_width() == 96

        _name_x, _name_y, name_width = _cell_bounds(view.widget, "file-0.txt")
        _drag_edge(view, pointer, SIZE_TEXT, -40)  # drag «Имя»/«Размер» left

        # The first ~2 px only recognise the gesture and do not move the edge.
        assert size.get_fixed_width() == pytest.approx(134, abs=6)
        assert date.get_fixed_width() == 168
        # «Имя» is the expanding column: the growth of «Размер» came out of it.
        assert _cell_bounds(view.widget, "file-0.txt")[2] == pytest.approx(
            name_width - (size.get_fixed_width() - 96), abs=2
        )
        from gi.repository import Pango

        from volna.views.name_label import NameLabel

        name_label = next(
            widget
            for widget in _walk(window)
            if isinstance(widget, NameLabel) and widget.get_text() == "file-0.txt"
        )
        assert name_label.get_ellipsize() is Pango.EllipsizeMode.MIDDLE

    assert reported[-1].date == 168
    assert reported[-1].size == _column(window, "Размер").get_fixed_width()


def test_dragging_the_size_date_edge_trades_size_and_date(gtk_display, pointer) -> None:
    reported: list[ColumnWidths] = []
    view = _details_view(reported)

    with _presented(view) as window:
        size = _column(window, "Размер")
        date = _column(window, "Дата")
        assert size.get_fixed_width() == 96
        assert date.get_fixed_width() == 168

        _name_x, _name_y, name_width = _cell_bounds(view.widget, "file-0.txt")
        _drag_edge(view, pointer, DATE_TEXT, 40)  # drag «Размер»/«Дата» right

        # «Размер» grows and «Дата» shrinks by the same amount; «Имя» keeps
        # its width, so the pair's outer edges stay put.
        assert size.get_fixed_width() == pytest.approx(134, abs=6)
        assert date.get_fixed_width() == pytest.approx(130, abs=6)
        assert _cell_bounds(view.widget, "file-0.txt")[2] == pytest.approx(
            name_width, abs=2
        )

    assert reported[-1].size == _column(window, "Размер").get_fixed_width()
    assert reported[-1].date == _column(window, "Дата").get_fixed_width()


def test_a_dragged_edge_stops_at_the_column_bounds(gtk_display, pointer) -> None:
    view = _details_view()

    # Wide enough that a long drag stays inside the X screen: the pointer
    # coordinates are clamped to it, and a clamped pointer cannot test a
    # far-away edge.
    with _presented(view, width=1200) as window:
        size = _column(window, "Размер")
        date = _column(window, "Дата")

        # «Дата» hits its floor; «Размер» stops at 96 + (168 - 128) = 136.
        _drag_edge(view, pointer, DATE_TEXT, 200)
        assert date.get_fixed_width() == DATE_MIN_WIDTH
        assert size.get_fixed_width() == 136

        # «Имя»/«Размер»: dragging right shrinks «Размер» to its floor.
        _drag_edge(view, pointer, SIZE_TEXT, 200)
        assert size.get_fixed_width() == SIZE_MIN_WIDTH

        # …and dragging left grows it to its ceiling.
        _drag_edge(view, pointer, SIZE_TEXT, -400)
        assert size.get_fixed_width() == SIZE_MAX_WIDTH


def test_applying_widths_sets_both_columns_without_reporting_them_back(
    gtk_display,
) -> None:
    reported: list[ColumnWidths] = []
    view = _details_view(reported)

    with _presented(view) as window:
        view.apply_column_widths(ColumnWidths(size=120, date=200))
        _pump(0.1)

        assert _column(window, "Размер").get_fixed_width() == 120
        assert _column(window, "Дата").get_fixed_width() == 200

    assert reported == []


class _RecordingStore:
    """A settings store that keeps every save in memory."""

    def __init__(self) -> None:
        self.document = SettingsDocument()
        self.saved: list[tuple[ViewSettings, ColumnWidths, PanelState, Theme]] = []
        self.saved_file_icons: list[bool] = []
        self.saved_folder_icons: list[bool] = []

    def load(self) -> SettingsDocument:
        return self.document

    def save(
        self,
        view: ViewSettings,
        columns: ColumnWidths,
        panels: PanelState,
        theme: Theme,
        file_icons: bool = True,
        folder_icons: bool = True,
        low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
        places: PlacesState | None = None,
        startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY,
        last_directory: str | None = None,
        window=None,
        folder_size_enabled: bool = False,
        folder_size_depth: FolderSizeDepth = DEFAULT_FOLDER_SIZE_DEPTH,
        language: InterfaceLanguage = DEFAULT_INTERFACE_LANGUAGE,
    ) -> bool:
        self.saved.append((view, columns, panels, theme))
        self.saved_file_icons.append(file_icons)
        self.saved_folder_icons.append(folder_icons)
        return True


def test_the_layout_is_shared_by_tabs_and_saved_with_the_last_view(
    gtk_display, tmp_path
) -> None:
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    store = _RecordingStore()
    window = MainWindow(
        snapshot=WindowSnapshot(
            start_path=tmp_path,
            columns=ColumnWidths(size=120, date=200),
        ),
        services=WindowServices(settings_store=store),
    )
    try:
        window._open_tab(tmp_path)
        assert len(window._tabs) == 2

        widths = ColumnWidths(size=150, date=190)
        window._on_column_widths(widths)

        assert window._column_widths == widths
        for tab in window._tabs:
            assert tab.column_widths == widths
            details = tab._views[ViewMode.DETAILS]
            assert details._width_columns["size"].get_fixed_width() == 150
            assert details._width_columns["date"].get_fixed_width() == 190

        # A tab opened later inherits the same shared layout.
        late = window._open_tab(tmp_path)
        assert late.column_widths == widths

        window._on_close_request()
        assert store.saved[-1][1] == widths
    finally:
        window.destroy()


def _has_cell(root: object, text: str) -> bool:
    try:
        _cell_bounds(root, text)
    except AssertionError:
        return False

    return True


def _drag_date_boundary(view: object, pointer: object, dx: int) -> None:
    """Grab the «Размер»/«Дата» edge and drag it by ``dx`` (moves «Дата»)."""
    widget = view.widget
    assert _pump_until(lambda: _has_cell(widget, "1 Б"))
    # Let the window finish its first allocation: bounds read before that are
    # stale and the press would land away from the edge.
    _pump(0.4)

    x, _y, width = _cell_bounds(widget, "1 Б")
    origin_x, origin_y = pointer.origin(widget)
    pointer.drag(
        origin_x + int(x + width) - 2,
        origin_y + int(_header_middle(widget, "Размер")),
        dx,
    )
    _pump(0.3)


def _show_window(
    tmp_path,
    store,
    columns: ColumnWidths | None = None,
    *,
    window_size: tuple[int, int] | None = None,
):
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    window = MainWindow(
        snapshot=WindowSnapshot(
            start_path=tmp_path,
            columns=columns or ColumnWidths(),
        ),
        services=WindowServices(settings_store=store),
    )
    if window_size is not None:
        # The app's minimum window scales with the UI scale; a fractional-scale
        # test needs a window that still fits the Xvfb screen, so the minimum
        # is overridden here (the resize logic does not depend on it).
        window.set_size_request(*window_size)
        window.set_default_size(*window_size)
    window.present()
    return window


def test_a_real_drag_in_the_window_updates_every_tab(
    gtk_display, pointer, tmp_path
) -> None:
    """The composition root end to end: view → tab → window → every tab."""
    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    window = _show_window(tmp_path, _RecordingStore(), window_size=(1100, 600))
    try:
        assert _pump_until(lambda: window.get_mapped())
        window._open_tab(tmp_path)
        assert len(window._tabs) == 2

        # The active tab is the second one: its view is the one on screen.
        view = window._active_tab._views[ViewMode.DETAILS]
        _drag_date_boundary(view, pointer, 40)

        # The «Размер»/«Дата» edge trades the two columns: both change, the
        # name keeps its width.
        assert window._column_widths.size == pytest.approx(134, abs=6)
        assert window._column_widths.date == pytest.approx(130, abs=6)
        for tab in window._tabs:
            details = tab._views[ViewMode.DETAILS]
            assert details._width_columns["size"].get_fixed_width() == (
                window._column_widths.size
            )
            assert details._width_columns["date"].get_fixed_width() == (
                window._column_widths.date
            )
    finally:
        window.destroy()


def test_the_layout_survives_a_restart(gtk_display, pointer, tmp_path) -> None:
    from volna.display import JsonViewSettingsStore, SettingsPaths

    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )

    first = _show_window(tmp_path, JsonViewSettingsStore(paths))
    try:
        assert _pump_until(lambda: first.get_mapped())
        view = first._active_tab._views[ViewMode.DETAILS]
        _drag_date_boundary(view, pointer, 40)
        widths = first._column_widths
        assert widths.size > 96
        assert widths.date < 168

        first._on_close_request()
        document = JsonViewSettingsStore(paths).load()
        assert document.columns == widths
    finally:
        first.destroy()

    # What ``main.py`` does on the next start: the stored document feeds the
    # window, which hands the layout to every tab it opens.
    second = _show_window(tmp_path, JsonViewSettingsStore(paths), document.columns)
    try:
        assert _pump_until(lambda: second.get_mapped())
        details = second._active_tab._views[ViewMode.DETAILS]
        assert details._width_columns["size"].get_fixed_width() == document.columns.size
        assert details._width_columns["date"].get_fixed_width() == document.columns.date
    finally:
        second.destroy()


def _press_at_edge(
    pointer: object, view: object, text: str, *, right: bool
) -> tuple[int, int]:
    """Press on the left or right edge of the column that shows ``text``."""
    widget = view.widget
    x, _y, width = _cell_bounds(widget, text)
    origin_x, origin_y = pointer.origin(widget)
    edge_x = origin_x + int(x + width if right else x) - 2
    edge_y = origin_y + int(_header_middle(widget, "Размер"))
    pointer.move(edge_x, edge_y)
    pointer.press()
    return edge_x, edge_y


def _fractional_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scale: float = 1.5
) -> tuple[object, object]:
    """A real window whose views were built at a fractional UI scale."""
    from volna import size as size_module

    monkeypatch.setattr(size_module, "_scale", scale)
    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    window = _show_window(tmp_path, _RecordingStore(), window_size=(1100, 600))
    assert _pump_until(lambda: window.get_mapped())
    view = window._active_tab._views[ViewMode.DETAILS]
    assert _pump_until(lambda: _has_cell(view.widget, "1 Б"))
    _pump(0.4)
    return window, view


@pytest.mark.parametrize("scale", [1.25, 1.5, 1.75])
def test_a_drag_at_a_fractional_scale_is_one_to_one(
    gtk_display, pointer, monkeypatch, tmp_path, scale: float
) -> None:
    """Every pointer step must move the edge by the same number of pixels (#30)."""
    window, view = _fractional_window(tmp_path, monkeypatch, scale)
    try:
        from volna import size as size_module

        size = view._width_columns["size"]
        assert size.get_fixed_width() == size_module.px(96)

        edge_x, edge_y = _press_at_edge(pointer, view, "1 Б", right=False)
        # The first movement only starts the gesture: it becomes the baseline.
        pointer.move(edge_x - 20, edge_y)
        start = size.get_fixed_width()
        samples = []
        for step in range(1, 6):
            pointer.move(edge_x - 20 - 4 * step, edge_y)
            samples.append(size.get_fixed_width())
        pointer.release()

        assert [b - a for a, b in zip([start, *samples], samples, strict=False)] == [
            4
        ] * 5
    finally:
        window.destroy()


@pytest.mark.parametrize("scale", [1.25, 1.5, 1.75])
def test_a_right_drag_does_not_move_the_left_edge_at_a_fractional_scale(
    gtk_display, pointer, monkeypatch, tmp_path, scale: float
) -> None:
    """The pair trades width; the name (and so the left edge) must stand still."""
    window, view = _fractional_window(tmp_path, monkeypatch, scale)
    try:
        date = view._width_columns["date"]
        edge_x, edge_y = _press_at_edge(pointer, view, "1 Б", right=True)
        pointer.move(edge_x + 20, edge_y)
        start_x = _cell_bounds(view.widget, "1 Б")[0]
        start_date = date.get_fixed_width()
        positions = []
        dates = []
        for step in range(1, 6):
            pointer.move(edge_x + 20 + 4 * step, edge_y)
            positions.append(_cell_bounds(view.widget, "1 Б")[0])
            dates.append(date.get_fixed_width())
        pointer.release()

        assert positions == [start_x] * 5
        assert [a - b for a, b in zip([start_date, *dates], dates, strict=False)] == [
            4
        ] * 5
    finally:
        window.destroy()
