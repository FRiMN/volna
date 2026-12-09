"""The journal tab: rows, search, the level filter and the clear confirmation."""

from __future__ import annotations

import time

import pytest

pytest.importorskip("gi")

from volna.journal import Event, Journal, Level, MemoryJournalStore  # noqa: E402


def _pump(seconds: float = 0.3) -> None:
    # GTK is imported only after ``gtk_display`` has pointed DISPLAY at its
    # private Xvfb: importing it during collection would initialize GTK against
    # the developer's display and hang on a headless session.
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


class _FailingClearStore:
    """Appends normally, refuses to clear."""

    def __init__(self) -> None:
        self.events: list[Event] = []

    def load(self) -> tuple[Event, ...]:
        return ()

    def append(self, event: Event) -> str | None:
        self.events.append(event)
        return None

    def clear(self) -> str | None:
        return "read-only"


def _panel(gtk_display, store: object | None = None):
    from gi.repository import Gtk

    from volna.journal_panel import JournalPanel

    journal = Journal(store or MemoryJournalStore())
    messages: list[str] = []
    parent = Gtk.Window()
    panel = JournalPanel(journal, parent=parent, on_message=messages.append)

    root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    root.append(panel.controls)
    root.append(panel.widget)
    parent.set_child(root)
    parent.set_default_size(900, 320)
    parent.present()
    _pump(0.15)
    return journal, panel, parent, messages


def test_rows_and_counts_follow_the_journal(gtk_display) -> None:
    journal, panel, parent, _messages = _panel(gtk_display)
    try:
        journal.record(Level.INFO, "app", "Волна запущена")
        journal.record(
            Level.ERROR,
            "scan",
            "Не удалось прочитать каталог: /root",
            "Permission denied",
        )
        journal.record(Level.WARNING, "settings", "Не удалось сохранить пресеты")
        _pump()

        assert panel._rows.get_n_items() == 3
        assert panel._filters.model.get_n_items() == 3
        assert panel._count_label.get_text() == "3 события · 1 ошибка"

        error_row = panel._rows.get_item(1)
        assert error_row.level_text == "Ошибка"
        assert error_row.source_text == "Каталог"
        assert "permission denied" in error_row.search_text
    finally:
        parent.destroy()


def test_search_narrows_the_feed_and_reports_the_share(gtk_display) -> None:
    journal, panel, parent, _messages = _panel(gtk_display)
    try:
        journal.record(Level.INFO, "trash", "Восстановлено: 3")
        journal.record(Level.INFO, "launch", "Открыт файл: report.pdf")
        journal.record(Level.ERROR, "scan", "Не удалось прочитать каталог: /root")
        _pump()

        panel._filters.entry.set_text("корзина")
        _pump(0.5)

        assert panel._filters.model.get_n_items() == 1
        assert panel._count_label.get_text() == "1 из 3"
        visible = panel._filters.model.get_item(0)
        assert visible.event.source == "trash"

        panel._filters.entry.set_text("нет такого")
        _pump(0.5)

        assert panel._filters.model.get_n_items() == 0
        assert panel._content.get_visible_child_name() == "empty"
        assert panel._empty_label.get_text() == "Ничего не найдено"
        assert panel._reset_button.get_visible()

        panel._reset_button.emit("clicked")
        _pump(0.2)
        assert panel._filters.model.get_n_items() == 3
        assert panel._content.get_visible_child_name() == "list"
    finally:
        parent.destroy()


def test_the_level_filter_keeps_the_chosen_levels(gtk_display) -> None:
    journal, panel, parent, _messages = _panel(gtk_display)
    try:
        journal.record(Level.INFO, "app", "Волна запущена")
        journal.record(Level.WARNING, "settings", "Не удалось сохранить пресеты")
        journal.record(Level.ERROR, "launch", "Не удалось открыть: report.pdf")
        _pump()

        menu = panel._filters.levels_menu
        menu.set_levels({Level.ERROR})
        _pump(0.1)

        assert panel._filters.model.get_n_items() == 1
        assert panel._filters.model.get_item(0).event.level is Level.ERROR
        assert panel._count_label.get_text() == "1 из 3"
        assert menu._caption.get_text() == "Только ошибки"

        menu.set_levels({Level.WARNING, Level.ERROR})
        _pump(0.1)

        assert panel._filters.model.get_n_items() == 2
        assert menu._caption.get_text() == "Внимание и ошибки"

        # A set the old toggle could not express: everything but warnings.
        menu.set_levels({Level.INFO, Level.ERROR})
        _pump(0.1)

        assert [
            panel._filters.model.get_item(index).event.level
            for index in range(panel._filters.model.get_n_items())
        ] == [Level.INFO, Level.ERROR]
        assert menu._caption.get_text() == "Без внимания"

        menu.set_levels({Level.INFO, Level.WARNING, Level.ERROR})
        _pump(0.1)

        assert panel._filters.model.get_n_items() == 3
        assert menu._caption.get_text() == "Все уровни"
    finally:
        parent.destroy()


def test_the_last_enabled_level_cannot_be_switched_off(gtk_display) -> None:
    journal, panel, parent, _messages = _panel(gtk_display)
    try:
        journal.record(Level.INFO, "app", "Волна запущена")
        journal.record(Level.ERROR, "launch", "Не удалось открыть: report.pdf")
        _pump()

        menu = panel._filters.levels_menu
        menu.set_levels({Level.ERROR})
        _pump(0.1)

        buttons = menu._buttons
        assert not buttons[Level.ERROR].get_sensitive()
        assert buttons[Level.ERROR].get_tooltip_text() == (
            "Хотя бы один уровень должен оставаться включённым"
        )
        assert buttons[Level.INFO].get_sensitive()

        # Even a programmatic toggle must not leave the feed empty.
        buttons[Level.ERROR].set_active(False)
        _pump(0.1)

        assert menu._levels == {Level.ERROR}
        assert panel._filters.model.get_n_items() == 1
    finally:
        parent.destroy()


def test_resetting_the_filter_restores_every_level(gtk_display) -> None:
    journal, panel, parent, _messages = _panel(gtk_display)
    try:
        journal.record(Level.INFO, "app", "Волна запущена")
        journal.record(Level.ERROR, "launch", "Не удалось открыть: report.pdf")
        _pump()

        panel._filters.levels_menu.set_levels({Level.ERROR})
        _pump(0.1)
        assert panel._filters.is_active()

        panel._filters.reset()
        _pump(0.1)

        assert not panel._filters.is_active()
        assert panel._filters.model.get_n_items() == 2
        assert panel._filters.levels_menu._caption.get_text() == "Все уровни"
    finally:
        parent.destroy()


def test_levels_label_names_every_combination(gtk_display) -> None:
    from volna.journal_panel import levels_label

    assert levels_label({Level.INFO, Level.WARNING, Level.ERROR}) == "Все уровни"
    assert levels_label({Level.ERROR}) == "Только ошибки"
    assert levels_label({Level.WARNING}) == "Только внимание"
    assert levels_label({Level.INFO}) == "Только информация"
    assert levels_label({Level.WARNING, Level.ERROR}) == "Внимание и ошибки"
    assert levels_label({Level.INFO, Level.ERROR}) == "Без внимания"
    assert levels_label({Level.INFO, Level.WARNING}) == "Без ошибок"
    assert levels_label(set()) == "Ничего"


def test_clearing_asks_first_and_leaves_a_marker(gtk_display) -> None:
    journal, panel, parent, _messages = _panel(gtk_display)
    try:
        journal.record(Level.INFO, "app", "Волна запущена")
        journal.record(Level.ERROR, "launch", "Не удалось открыть: report.pdf")
        _pump()

        panel._clear.emit("clicked")
        assert panel._dialog.is_open
        assert panel._dialog._text.get_text().startswith("Будет удалено 2 события")

        panel._dialog._cancel.emit("clicked")
        assert not panel._dialog.is_open
        assert len(journal.events()) == 2

        panel._filters.entry.set_text("запущена")
        _pump(0.5)
        assert panel._filters.model.get_n_items() == 1

        panel._clear.emit("clicked")
        panel._dialog._confirm.emit("clicked")
        _pump()

        assert [event.message for event in journal.events()] == ["Журнал очищен"]
        assert panel._rows.get_n_items() == 1
        assert panel._filters.model.get_n_items() == 1
        assert panel._filters.entry.get_text() == ""
        assert panel._clear.get_sensitive()
    finally:
        parent.destroy()


def test_a_refused_clear_keeps_the_events_and_reports_it(gtk_display) -> None:
    journal, panel, parent, messages = _panel(gtk_display, _FailingClearStore())
    try:
        journal.record(Level.ERROR, "launch", "Не удалось открыть: report.pdf")
        _pump()

        panel._clear.emit("clicked")
        panel._dialog._confirm.emit("clicked")
        _pump()

        assert messages == ["Не удалось очистить журнал"]
        assert [event.message for event in journal.events()] == [
            "Не удалось открыть: report.pdf"
        ]
        assert panel._rows.get_n_items() == 1
    finally:
        parent.destroy()


def test_an_empty_journal_explains_itself_and_disables_clear(gtk_display) -> None:
    _journal, panel, parent, _messages = _panel(gtk_display)
    try:
        assert panel._content.get_visible_child_name() == "empty"
        assert panel._empty_label.get_text() == "Событий пока нет."
        assert not panel._reset_button.get_visible()
        assert not panel._clear.get_sensitive()
    finally:
        parent.destroy()


def test_scrolling_up_offers_a_way_back_to_the_tail(gtk_display) -> None:
    store = MemoryJournalStore()
    seed = Journal(store)
    for index in range(40):
        seed.record(Level.INFO, "app", f"Событие {index}")

    journal, panel, parent, _messages = _panel(gtk_display, store)
    try:
        _pump(0.3)

        adjustment = panel._scrolled.get_vadjustment()
        assert adjustment is not None
        adjustment.set_value(0.0)
        _pump(0.1)

        assert not panel._at_bottom()
        assert panel._new_button.get_visible()
        assert panel._new_button.get_label() == "Следовать ↓"

        journal.record(Level.INFO, "app", "Новое событие")
        _pump(0.2)

        assert panel._new_button.get_label() == "Новых: 1 ↓"

        panel._new_button.emit("clicked")
        _pump(0.2)

        assert panel._at_bottom()
        assert not panel._new_button.get_visible()
        assert panel._follow
    finally:
        parent.destroy()


def test_the_context_menu_copies_a_row(gtk_display) -> None:
    from gi.repository import Gdk, Gtk

    journal, panel, parent, _messages = _panel(gtk_display)
    try:
        journal.record(Level.ERROR, "launch", "Не удалось открыть: report.pdf", "boom")
        journal.record(Level.INFO, "trash", "Восстановлено: 2")
        _pump(0.3)

        row = panel._rows.get_item(0)
        gesture = Gtk.GestureClick()
        handled = panel._context_menu._on_right_click(gesture, 1, 20, 10)
        assert handled
        assert panel._context_menu.is_open

        popover = panel._context_menu.popover
        assert popover is not None
        menu = popover.get_child()
        assert isinstance(menu, Gtk.Box)
        button = menu.get_first_child()
        assert isinstance(button, Gtk.Button)
        assert button.get_child().get_text() == "Копировать"

        button.emit("clicked")
        _pump(0.2)

        display = Gdk.Display.get_default()
        assert display is not None
        result: dict[str, str | None] = {}

        def on_read(source: object, res: object) -> None:
            result["text"] = source.read_text_finish(res)

        display.get_clipboard().read_text_async(None, on_read)
        deadline = time.monotonic() + 2.0
        while "text" not in result and time.monotonic() < deadline:
            _pump(0.02)

        assert result.get("text") == row.copy_text()
        assert not panel._context_menu.is_open
    finally:
        parent.destroy()
