"""The «Операции» tab: empty state, row rendering and clearing finished rows."""

from __future__ import annotations

import time

import pytest

pytest.importorskip("gi")

from volna.operations import OperationBook, OperationState  # noqa: E402


def _pump(seconds: float = 0.2) -> None:
    # GTK is imported only after ``gtk_display`` has pointed DISPLAY at its
    # private Xvfb (see conftest.py).
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def _panel(gtk_display):
    from gi.repository import Gtk

    from volna.operations.panel import OperationsPanel

    book = OperationBook()
    panel = OperationsPanel(book)
    parent = Gtk.Window()
    parent.set_child(panel.widget)
    parent.set_default_size(900, 140)
    parent.present()
    _pump()
    return book, panel, parent


def test_the_empty_state_names_what_is_missing(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        assert panel.widget.get_visible_child_name() == "empty"
        assert panel._empty.get_text() == "Операций пока нет."

        operation = book.add("trash", "Удаление a.txt", total=1)
        _pump()

        assert panel.widget.get_visible_child_name() == "list"
        assert len(panel.rows) == 1
        row = panel.rows[0]
        assert row.operation.id == operation.id
        assert row._name.get_text() == "Удаление a.txt"
        assert row._status.get_text() == "В очереди"
        assert row._percent.get_text() == "0 %"
        assert row._rate.get_text() == "—"
    finally:
        parent.destroy()


def test_a_progress_tick_updates_the_same_row(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        operation = book.add("trash", "Удаление 3 объектов", total=3)
        _pump()
        row = panel.rows[0]

        book.start(operation.id)
        book.progress(operation.id, 1)
        _pump()

        assert panel.rows == (row,)
        assert row._percent.get_text() == "33 %"
        assert row._bar.get_fraction() == pytest.approx(1 / 3)
        assert row._status.get_text() == "В работе"
        assert "is-running" in row.widget.get_css_classes()

        book.progress(operation.id, 2)
        _pump()

        assert panel.rows == (row,)
        assert row._percent.get_text() == "67 %"
    finally:
        parent.destroy()


def test_the_terminal_state_colours_the_row_and_its_bar(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        operation = book.add("trash", "Удаление a.txt", total=1)
        book.start(operation.id)
        _pump()

        book.finish(operation.id, OperationState.DONE, status="В корзину")
        _pump()

        row = panel.rows[0]
        assert row._status.get_text() == "В корзину"
        assert row._percent.get_text() == "100 %"
        assert row._bar.get_fraction() == pytest.approx(1.0)
        assert "is-done" in row.widget.get_css_classes()
        assert "is-running" not in row.widget.get_css_classes()
        assert row.widget.get_tooltip_text() == "Удаление a.txt\nВ корзину"
    finally:
        parent.destroy()


def test_a_failure_keeps_the_reason_in_the_tooltip(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        operation = book.add("trash", "Удаление a.txt", total=1)
        book.start(operation.id)
        book.finish(
            operation.id,
            OperationState.FAILED,
            status="Не удалось",
            detail="нет прав доступа",
        )
        _pump()

        row = panel.rows[0]
        assert "is-failed" in row.widget.get_css_classes()
        assert row._status.get_text() == "Не удалось"
        assert row.widget.get_tooltip_text() == (
            "Удаление a.txt\nНе удалось\nнет прав доступа"
        )
    finally:
        parent.destroy()


def test_clearing_finished_rows_leaves_the_running_one(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        done = book.add("trash", "Удаление a.txt", total=1)
        book.start(done.id)
        book.finish(done.id, OperationState.DONE, status="В корзину")
        running = book.add("trash", "Удаление b.txt", total=1)
        book.start(running.id)
        _pump()
        assert len(panel.rows) == 2

        book.clear_finished()
        _pump()

        assert [row.operation.id for row in panel.rows] == [running.id]
        assert panel.widget.get_visible_child_name() == "list"

        book.finish(running.id, OperationState.DONE, status="В корзину")
        book.clear_finished()
        _pump()

        assert panel.rows == ()
        assert panel.widget.get_visible_child_name() == "empty"
    finally:
        parent.destroy()


def test_a_cancellable_row_shows_a_stop_button(gtk_display) -> None:
    stopped: list[bool] = []
    book, panel, parent = _panel(gtk_display)
    try:
        operation = book.add(
            "drive",
            "Подключение: usb",
            total=0,
            cancel=lambda: stopped.append(True),
        )
        book.start(operation.id)
        _pump()

        row = panel.rows[0]
        assert row._cancel.get_visible()

        row._cancel.emit("clicked")

        assert stopped == [True]
        assert not row._cancel.get_sensitive()
    finally:
        parent.destroy()


def test_a_plain_row_has_no_stop_button(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        operation = book.add("trash", "Удаление a.txt", total=1)
        book.start(operation.id)
        _pump()

        assert not panel.rows[0]._cancel.get_visible()
    finally:
        parent.destroy()


def test_a_finished_row_hides_the_stop_button(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        operation = book.add("drive", "Подключение: usb", total=0, cancel=lambda: None)
        book.start(operation.id)
        _pump()
        assert panel.rows[0]._cancel.get_visible()

        book.finish(operation.id, OperationState.CANCELLED, status="Отменено")
        _pump()

        row = panel.rows[0]
        assert not row._cancel.get_visible()
        assert row._status.get_text() == "Отменено"
        assert "is-cancelled" in row.widget.get_css_classes()
    finally:
        parent.destroy()


def test_an_operation_without_a_total_shows_a_dash(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        operation = book.add("drive", "Подключение: usb", total=0)
        book.start(operation.id)
        _pump()

        assert panel.rows[0]._percent.get_text() == "—"
    finally:
        parent.destroy()


def test_a_new_row_goes_above_the_others(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        older = book.add("trash", "Удаление a.txt", total=1)
        newer = book.add("trash", "Удаление b.txt", total=1)
        _pump()

        assert [row.operation.id for row in panel.rows] == [newer.id, older.id]
        first_widget = panel._list.get_first_child()
        assert first_widget is panel.rows[0].widget
    finally:
        parent.destroy()


def test_adding_keeps_a_scrolled_list_in_place(gtk_display) -> None:
    from volna.operations.panel import ROW_HEIGHT
    from volna.size import px

    book, panel, parent = _panel(gtk_display)
    try:
        for index in range(20):
            book.add("trash", f"Удаление {index}.txt", total=1)
        _pump()
        adjustment = panel._scroller.get_vadjustment()
        assert adjustment.get_upper() > adjustment.get_page_size()

        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        _pump()
        scrolled = adjustment.get_value()
        assert scrolled > 0

        book.add("trash", "Удаление новый.txt", total=1)
        _pump()

        assert adjustment.get_value() == pytest.approx(scrolled + px(ROW_HEIGHT))
    finally:
        parent.destroy()


def test_a_list_at_the_top_stays_at_the_top(gtk_display) -> None:
    book, panel, parent = _panel(gtk_display)
    try:
        for index in range(20):
            book.add("trash", f"Удаление {index}.txt", total=1)
        _pump()
        adjustment = panel._scroller.get_vadjustment()
        assert adjustment.get_value() == 0

        book.add("trash", "Удаление новый.txt", total=1)
        _pump()

        assert adjustment.get_value() == 0
    finally:
        parent.destroy()
