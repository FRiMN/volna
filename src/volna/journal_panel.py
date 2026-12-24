"""The bottom panel's «Журнал» tab: the event feed, search and clearing.

The panel is a renderer for :class:`volna.journal.Journal`: rows are built from
the event feed, the search and the level filter narrow the same list, and the
clear action asks first, because a journal cleared by accident is evidence
lost. The journal's persistence and retention live in :mod:`volna.journal`;
this module owns only presentation and the clear confirmation.

A list, not a wall of labels: the journal keeps history from previous sessions
and may hold thousands of rows, so ``Gtk.ListView`` virtualises the rendering.
"""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Set as AbstractSet

import gi

from .i18n import _, language, ngettext

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from .dialogs import dialog_button, dialog_card, escape_cancels  # noqa: E402
from .glyph import icon  # noqa: E402
from .journal import Event, Journal, Level, source_label  # noqa: E402
from .size import px  # noqa: E402
from .widgets import dismiss_on_outside_click, hbox, icon_button, label, vbox  # noqa: E402

_LEVEL_TEXT = {
    Level.INFO: "",
    Level.WARNING: _("Внимание"),
    Level.ERROR: _("Ошибка"),
}

# The filter's checkboxes, in severity order; the labels are the words the rows
# already use, so a checkbox and an event read the same.
_LEVEL_OPTIONS: tuple[tuple[Level, str], ...] = (
    (Level.INFO, _("Информация")),
    (Level.WARNING, _("Внимание")),
    (Level.ERROR, _("Ошибки")),
)
_ALL_LEVELS = frozenset(level for level, _text in _LEVEL_OPTIONS)
_LAST_LEVEL_TOOLTIP = _("Хотя бы один уровень должен оставаться включённым")


def levels_label(levels: AbstractSet[Level]) -> str:
    """The filter's caption: which levels the feed currently shows."""
    chosen = frozenset(levels)
    if chosen == _ALL_LEVELS:
        return _("Все уровни")

    if chosen == {Level.ERROR}:
        return _("Только ошибки")
    if chosen == {Level.WARNING}:
        return _("Только внимание")
    if chosen == {Level.INFO}:
        return _("Только информация")
    if chosen == {Level.WARNING, Level.ERROR}:
        return _("Внимание и ошибки")
    if chosen == {Level.INFO, Level.ERROR}:
        return _("Без внимания")
    if chosen == {Level.INFO, Level.WARNING}:
        return _("Без ошибок")

    return _("Ничего")


class _LevelsMenu(Gtk.MenuButton):
    """Which levels the journal feed shows.

    The old «Ошибки» toggle could only say "errors only"; a failed preview is
    usually read as «Внимание и ошибки», and a start-up problem may need
    «Информация» as well. Three checkboxes express every combination, and the
    button carries the current choice as text, so the filter's state never
    depends on a colour. The last enabled level cannot be switched off: an
    empty feed with no visible cause is worse than a control that refuses one
    step.
    """

    def __init__(self, on_change: Callable[[frozenset[Level]], None]) -> None:
        super().__init__()
        self._on_change = on_change
        self._levels: set[Level] = set(_ALL_LEVELS)
        self._buttons: dict[Level, Gtk.CheckButton] = {}
        self._syncing = False
        self._filtered: bool | None = None

        self._caption = Gtk.Label()
        self._caption.add_css_class("volna-journal-levels-caption")
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(4))
        content.append(self._caption)
        content.append(icon("down", px(16), dim=True))
        self.set_child(content)
        self.add_css_class("volna-journal-levels")
        self.set_valign(Gtk.Align.CENTER)
        self.set_size_request(-1, px(26))

        popover = Gtk.Popover()
        popover.add_css_class("volna-journal-levels-menu")
        popover.set_has_arrow(False)
        popover.set_halign(Gtk.Align.END)
        popover.set_offset(0, px(4))

        rows = vbox(px(2))
        rows.set_margin_start(px(8))
        rows.set_margin_end(px(8))
        rows.set_margin_top(px(6))
        rows.set_margin_bottom(px(6))
        for level, text in _LEVEL_OPTIONS:
            button = Gtk.CheckButton(label=text)
            button.add_css_class("volna-check")
            button.set_active(level in self._levels)
            button.connect("toggled", self._on_level_toggled, level)
            self._buttons[level] = button
            rows.append(button)

        popover.set_child(rows)
        dismiss_on_outside_click(popover)
        self.set_popover(popover)

        self._sync()

    def set_levels(self, levels: AbstractSet[Level]) -> None:
        """Choose the levels programmatically (reset, tests); tells the filter."""
        chosen = frozenset(levels) & _ALL_LEVELS
        if not chosen:
            chosen = frozenset({Level.ERROR})

        self._syncing = True
        try:
            for level, button in self._buttons.items():
                button.set_active(level in chosen)
        finally:
            self._syncing = False

        self._apply(chosen)

    def _on_level_toggled(self, _button: Gtk.CheckButton, level: Level) -> None:
        if self._syncing:
            return

        chosen = frozenset(
            value for value, button in self._buttons.items() if button.get_active()
        )
        if not chosen:
            # The last enabled checkbox is insensitive, so this is only a
            # programmatic path; restore it rather than show an empty feed.
            self._syncing = True
            self._buttons[level].set_active(True)
            self._syncing = False
            return

        self._apply(chosen)

    def _apply(self, levels: frozenset[Level]) -> None:
        if levels == self._levels:
            return

        self._levels = set(levels)
        self._sync()
        self._on_change(levels)

    def _sync(self) -> None:
        caption = levels_label(self._levels)
        self._caption.set_text(caption)
        self.set_tooltip_text(_("Уровни: %(caption)s") % {"caption": caption})
        self.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [_("Уровни событий: %(caption)s") % {"caption": caption}],
        )

        for level, button in self._buttons.items():
            last = self._levels == {level}
            button.set_sensitive(not last)
            button.set_tooltip_text(_LAST_LEVEL_TOOLTIP if last else None)

        filtered = self._levels != _ALL_LEVELS
        if filtered != self._filtered:
            self._filtered = filtered
            if filtered:
                self.add_css_class("volna-journal-levels-on")
            else:
                self.remove_css_class("volna-journal-levels-on")


def _events_text(count: int) -> str:
    return ngettext("%(count)d событие", "%(count)d события", count) % {"count": count}


def _errors_text(count: int) -> str:
    return ngettext("%(count)d ошибка", "%(count)d ошибки", count) % {"count": count}


class JournalRow(GObject.Object):
    """One row of the feed: the event plus its rendered searchable text."""

    __gtype_name__ = "VolnaJournalRow"

    def __init__(self, event: Event) -> None:
        super().__init__()
        self.event = event
        time_format = "%d.%m %H:%M:%S" if language() == "ru" else "%m-%d %H:%M:%S"
        self.time_text = event.time.astimezone().strftime(time_format)
        self.source_text = source_label(event.source)
        self.level_text = _LEVEL_TEXT[event.level]
        self.accessible = (
            f"{self.level_text}, {self.source_text}: {event.message}"
            if self.level_text
            else f"{self.source_text}: {event.message}"
        )
        self.search_text = " ".join(
            part.casefold()
            for part in (
                self.level_text,
                self.source_text,
                event.message,
                event.detail,
            )
            if part
        )

    def copy_text(self) -> str:
        text = f"[{self.time_text}] {self.source_text} — {self.event.message}"
        if self.event.detail:
            text += f"\n{self.event.detail}"
        return text


class _JournalFilter:
    """The search field, the level menu and the filtered view of the rows.

    The widgets are the inputs of this filter, so they live with the predicate
    and the model. The panel places the controls and reacts to a change through
    ``on_changed``: counters, empty state and scroll belong to the feed view,
    not to the predicate.
    """

    def __init__(
        self,
        rows: Gio.ListStore,
        on_changed: Callable[[], None],
    ) -> None:
        self._query = ""
        self._levels: set[Level] = set(_ALL_LEVELS)
        self._on_changed = on_changed
        self._filter = Gtk.CustomFilter.new(self.matches, None)
        self.model = Gtk.FilterListModel(model=rows, filter=self._filter)

        self.entry = Gtk.SearchEntry()
        self.entry.add_css_class("volna-journal-search")
        self.entry.set_placeholder_text(_("Поиск по журналу"))
        self.entry.set_size_request(px(200), px(26))
        self.entry.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Поиск по журналу")]
        )
        self.entry.connect("search-changed", self._on_search_changed)
        self.entry.connect("stop-search", self._on_search_stopped)

        self.levels_menu = _LevelsMenu(self._on_levels_changed)

    def reset(self) -> None:
        """Clear both inputs at once, without waiting for the delayed signal."""
        changed = self.is_active()
        self._query = ""
        self.entry.set_text("")
        self.levels_menu.set_levels(_ALL_LEVELS)
        if changed:
            self._changed()

    def is_active(self) -> bool:
        return bool(self._query) or self._levels != set(_ALL_LEVELS)

    def matches(self, item: GObject.Object, _data: object = None) -> bool:
        if not isinstance(item, JournalRow):
            return False
        if item.event.level not in self._levels:
            return False
        return not self._query or self._query in item.search_text

    def _on_search_changed(self, _entry: Gtk.SearchEntry) -> None:
        query = self.entry.get_text().strip().casefold()
        if query == self._query:
            return
        self._query = query
        self._changed()

    def _on_search_stopped(self, _entry: Gtk.SearchEntry) -> None:
        self.entry.set_text("")

    def _on_levels_changed(self, levels: frozenset[Level]) -> None:
        if set(levels) == self._levels:
            return
        self._levels = set(levels)
        self._changed()

    def _changed(self) -> None:
        self._filter.changed(Gtk.FilterChange.DIFFERENT)
        self._on_changed()


class _ClearDialog:
    """The confirmation card for clearing the whole journal."""

    def __init__(self, parent: Gtk.Window) -> None:
        self._root, card = dialog_card(parent)
        self._on_confirm: Callable[[], None] | None = None

        title = Gtk.Label(label=_("Очистить журнал?"))
        title.set_halign(Gtk.Align.START)
        title.set_wrap(True)
        title.add_css_class("volna-preset-dialog-title")
        card.append(title)

        self._text = Gtk.Label()
        self._text.set_halign(Gtk.Align.START)
        self._text.set_xalign(0)
        self._text.set_wrap(True)
        self._text.set_max_width_chars(38)
        self._text.add_css_class("volna-preset-dialog-text")
        card.append(self._text)

        buttons = hbox(px(8))
        buttons.set_halign(Gtk.Align.END)
        self._cancel = dialog_button(_("Отмена"), "is-cancel")
        self._cancel.connect("clicked", lambda _button: self.close())
        self._confirm = dialog_button(_("Очистить"), "is-danger")
        self._confirm.connect("clicked", lambda _button: self._confirm_clicked())
        buttons.append(self._cancel)
        buttons.append(self._confirm)
        card.append(buttons)

        escape_cancels(card, self.close)
        escape_cancels(self._root, self.close)

    @property
    def is_open(self) -> bool:
        return self._root.get_visible()

    def open(self, count: int, on_confirm: Callable[[], None]) -> None:
        self._on_confirm = on_confirm
        self._text.set_text(
            _("Будет удалено %(events)s. Это действие нельзя отменить.")
            % {"events": _events_text(count)}
        )
        # «Отмена» is the safe default and holds the focus.
        self._root.set_default_widget(self._cancel)
        self._root.present()
        GLib.idle_add(lambda: self._cancel.grab_focus() and False)

    def close(self) -> None:
        if not self._root.get_visible():
            return
        self._on_confirm = None
        self._root.set_visible(False)

    def _confirm_clicked(self) -> None:
        callback = self._on_confirm
        self.close()
        if callback is not None:
            callback()


class _JournalContextMenu:
    """The journal row's right-click menu: hit-test, popover and one action.

    The ListView claims right clicks in its own capture phase, so the gesture
    lives on the scroller above it. The row under the pointer is found by
    picking the view and walking up to the bound row widget; one popover is
    open at a time, and closing it unparents the popover.
    """

    def __init__(
        self,
        scroller: Gtk.ScrolledWindow,
        view: Gtk.ListView,
        selection: Gtk.SingleSelection,
        on_copy: Callable[[JournalRow], None],
    ) -> None:
        self._view = view
        self._selection = selection
        self._on_copy = on_copy
        self._popover: Gtk.Popover | None = None

        gesture = Gtk.GestureClick()
        gesture.set_button(3)
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect("pressed", self._on_right_click)
        scroller.add_controller(gesture)

    @property
    def is_open(self) -> bool:
        return self._popover is not None

    @property
    def popover(self) -> Gtk.Popover | None:
        """The open popover, or ``None`` once it is closed."""
        return self._popover

    def close(self) -> None:
        popover = self._popover
        if popover is None:
            return
        self._popover = None
        popover.popdown()
        popover.unparent()

    def _row_at(self, x: float, y: float) -> tuple[JournalRow, int] | None:
        """The row under the pointer, found by picking and walking the chain."""
        widget = self._view.pick(int(x), int(y), Gtk.PickFlags.DEFAULT)
        while widget is not None:
            journal_row = getattr(widget, "_volna_row", None)
            if isinstance(journal_row, JournalRow):
                position = getattr(widget, "_volna_position", -1)
                return journal_row, position
            widget = widget.get_parent()
        return None

    def _on_right_click(
        self,
        gesture: Gtk.GestureClick,
        _n_press: int,
        x: float,
        y: float,
    ) -> bool:
        found = self._row_at(x, y)
        if found is None:
            return False

        journal_row, position = found
        if position >= 0:
            self._selection.set_selected(position)
        self._open(journal_row, x, y)
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        return True

    def _open(self, journal_row: JournalRow, x: float, y: float) -> None:
        self.close()
        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)
        dismiss_on_outside_click(popover)
        popover.set_parent(self._view)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)

        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        menu.add_css_class("volna-menu-box")
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        text = Gtk.Label(label=_("Копировать"), xalign=0)
        text.add_css_class("volna-menu-label")
        button.set_child(text)
        button.connect("clicked", lambda _button: self._copy_from_menu(journal_row))
        menu.append(button)
        popover.set_child(menu)
        popover.connect("closed", self._on_closed)
        self._popover = popover
        popover.popup()

    def _copy_from_menu(self, journal_row: JournalRow) -> None:
        self.close()
        self._on_copy(journal_row)

    def _on_closed(self, popover: Gtk.Popover | None) -> None:
        if popover is None or self._popover is not popover:
            return
        assert popover is not None
        self._popover = None
        popover.unparent()


class JournalPanel:
    """The event feed, its search/filter controls and the clear action.

    ``parent`` is the main window the confirmation hangs from; ``on_message``
    shows a status-bar note when the journal itself cannot do what was asked.
    """

    def __init__(
        self,
        journal: Journal,
        *,
        parent: Gtk.Window,
        on_message: Callable[[str], None],
    ) -> None:
        self._journal = journal
        self._parent = parent
        self._on_message = on_message
        self._sync_scheduled = False
        self._scroll_scheduled = False
        self._unseen = 0
        self._follow = True

        self._rows = Gio.ListStore.new(JournalRow)
        self._filters = _JournalFilter(self._rows, self._apply_filter)
        self._selection = Gtk.SingleSelection(model=self._filters.model)
        self._selection.set_autoselect(False)
        self._selection.set_can_unselect(True)

        self._view = Gtk.ListView(model=self._selection, factory=self._factory())
        self._view.add_css_class("volna-journal-list")
        self._view.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Журнал событий и ошибок")]
        )
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self._view.add_controller(keys)

        self._scrolled = Gtk.ScrolledWindow()
        self._scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scrolled.set_child(self._view)
        adjustment = self._scrolled.get_vadjustment()
        if adjustment is not None:
            adjustment.connect("value-changed", self._on_scrolled)

        self._context_menu = _JournalContextMenu(
            self._scrolled, self._view, self._selection, self._copy
        )

        self._new_button = Gtk.Button()
        self._new_button.add_css_class("volna-journal-new")
        self._new_button.set_halign(Gtk.Align.END)
        self._new_button.set_valign(Gtk.Align.END)
        self._new_button.set_margin_end(px(12))
        self._new_button.set_margin_bottom(px(8))
        self._new_button.set_tooltip_text(
            _("Возобновить следование за новыми сообщениями")
        )
        self._new_button.connect("clicked", lambda _button: self._jump_to_end())
        self._new_button.set_visible(False)

        overlay = Gtk.Overlay()
        overlay.add_css_class("volna-journal")
        overlay.set_child(self._scrolled)
        overlay.add_overlay(self._new_button)

        self._empty_label = label(_("Событий пока нет."), "volna-journal-empty")
        self._empty_label.set_halign(Gtk.Align.CENTER)
        self._reset_button = Gtk.Button(label=_("Сбросить фильтр"))
        self._reset_button.add_css_class("volna-journal-reset")
        self._reset_button.connect("clicked", lambda _button: self._filters.reset())
        # A stack page fills the stack's allocation; an expanding descendant
        # would propagate up and make the whole bottom panel grow.
        empty = Gtk.CenterBox()
        empty_inner = vbox(px(6))
        empty_inner.set_halign(Gtk.Align.CENTER)
        empty_inner.append(self._empty_label)
        empty_inner.append(self._reset_button)
        empty.set_center_widget(empty_inner)

        self._content = Gtk.Stack()
        self._content.add_named(overlay, "list")
        self._content.add_named(empty, "empty")
        self.widget = self._content

        self._count_label = label("", "volna-journal-count")

        self._clear = icon_button(
            "trash",
            _("Очистить журнал"),
            self._request_clear,
            size=px(28),
            icon_size=px(16),
            extra_class="volna-journal-clear",
        )

        self._controls = hbox(px(8))
        self._controls.add_css_class("volna-journal-controls")
        self._controls.set_valign(Gtk.Align.CENTER)
        self._controls.append(self._filters.entry)
        self._controls.append(self._count_label)
        self._controls.append(self._filters.levels_menu)
        self._controls.append(self._clear)

        self._dialog = _ClearDialog(parent)
        self._journal.subscribe(self._schedule_sync)
        self._sync()

    @property
    def controls(self) -> Gtk.Box:
        """Search, count, level filter and clear: the header's journal actions."""
        return self._controls

    def activate(self) -> None:
        """The tab became visible: follow new events again if it was at the end."""
        if self._follow or self._at_bottom():
            self._schedule_scroll()

    # -- clearing --------------------------------------------------------

    def _request_clear(self) -> None:
        count = len(self._journal.events())
        if count == 0:
            return
        self._dialog.open(count, self._clear_journal)

    def _clear_journal(self) -> None:
        if not self._journal.clear():
            self._on_message(_("Не удалось очистить журнал"))
            return

        # The marker is the feedback for the action; a stale query would hide it
        # and leave "Ничего не найдено" after a successful clear.
        self._filters.reset()

    # -- filter feedback -------------------------------------------------

    def _apply_filter(self) -> None:
        self._update_count()
        self._update_empty()
        self._schedule_scroll()

    # -- feed ------------------------------------------------------------

    def _schedule_sync(self) -> None:
        if self._sync_scheduled:
            return
        self._sync_scheduled = True
        GLib.idle_add(self._sync)

    def _sync(self) -> bool:
        self._sync_scheduled = False
        events = self._journal.events()
        count = self._rows.get_n_items()
        following = self._at_bottom()

        if (
            count == 0
            or len(events) < count
            or self._rows.get_item(0).event != events[0]
            or self._rows.get_item(count - 1).event != events[count - 1]
        ):
            self._rows.remove_all()
            for event in events:
                self._rows.append(JournalRow(event))
            added = len(events)
        else:
            added = len(events) - count
            for event in events[count:]:
                self._rows.append(JournalRow(event))

        self._update_count()
        self._update_empty()
        self._clear.set_sensitive(bool(events))
        self._follow = following

        if added and not following:
            self._unseen += added
            self._update_resume_button()
        elif following:
            self._new_button.set_visible(False)
            self._schedule_scroll()
        return False

    def _update_count(self) -> None:
        total = len(self._journal.events())
        shown = self._filters.model.get_n_items()
        if self._filters.is_active():
            self._count_label.set_text(
                _("%(shown)d из %(total)d") % {"shown": shown, "total": total}
            )
            return

        errors = sum(
            1 for event in self._journal.events() if event.level is Level.ERROR
        )
        text = _events_text(total)
        if errors:
            text = _("%(events)s · %(errors)s") % {
                "events": text,
                "errors": _errors_text(errors),
            }
        self._count_label.set_text(text)

    def _update_empty(self) -> None:
        total = len(self._journal.events())
        shown = self._filters.model.get_n_items()
        if shown:
            self._content.set_visible_child_name("list")
            return

        if total == 0:
            self._empty_label.set_text(_("Событий пока нет."))
            self._reset_button.set_visible(False)
        else:
            self._empty_label.set_text(_("Ничего не найдено"))
            self._reset_button.set_visible(True)
        self._content.set_visible_child_name("empty")

    # -- following the tail ----------------------------------------------

    def _at_bottom(self) -> bool:
        adjustment = self._scrolled.get_vadjustment()
        if adjustment is None:
            return True
        upper = adjustment.get_upper()
        if upper <= 0:
            return True
        return adjustment.get_value() + adjustment.get_page_size() >= upper - px(4)

    def _on_scrolled(self, adjustment: Gtk.Adjustment) -> None:
        # A scroll we asked for is already the way back; ignore the growth of
        # the adjustment between the append and that idle to avoid a flash of
        # the resume button.
        if self._scroll_scheduled:
            return
        if self._at_bottom():
            self._follow = True
            self._unseen = 0
            self._new_button.set_visible(False)
        else:
            self._follow = False
            # Scrolling away pauses the tail; the way back must be visible
            # even before the next event arrives.
            self._update_resume_button()

    def _update_resume_button(self) -> None:
        """Label the way back into the tail and show it."""
        self._new_button.set_label(
            _("Новых: %(count)d ↓") % {"count": self._unseen}
            if self._unseen
            else _("Следовать ↓")
        )
        self._new_button.set_visible(True)

    def _schedule_scroll(self) -> None:
        if self._scroll_scheduled:
            return
        self._scroll_scheduled = True
        GLib.idle_add(self._scroll_to_end)

    def _scroll_to_end(self) -> bool:
        self._scroll_scheduled = False
        position = self._filters.model.get_n_items() - 1
        if position >= 0:
            self._view.scroll_to(position, Gtk.ListScrollFlags.NONE, None)
        self._follow = True
        self._unseen = 0
        self._new_button.set_visible(False)
        return False

    def _jump_to_end(self) -> None:
        self._scroll_to_end()

    # -- rows ------------------------------------------------------------

    def _factory(self) -> Gtk.SignalListItemFactory:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        return factory

    def _setup_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        row = hbox(px(8))
        row.add_css_class("volna-journal-row")

        time_label = label("", "volna-journal-time")
        time_label.set_size_request(px(112), -1)
        source = label("", "volna-journal-source")
        source.set_size_request(px(126), -1)
        source.set_ellipsize(Pango.EllipsizeMode.END)
        message = label("", "volna-journal-message", ellipsize=True)
        message.set_hexpand(True)

        row.append(time_label)
        row.append(source)
        row.append(message)
        # Row widgets are recycled: keep the parts reachable from the binding.
        row._volna_time = time_label
        row._volna_source = source
        row._volna_message = message
        row._volna_row = None
        row._volna_position = -1
        item.set_child(row)

    def _bind_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        journal_row = item.get_item()
        row = item.get_child()
        if not isinstance(journal_row, JournalRow) or not isinstance(row, Gtk.Box):
            return

        row._volna_row = journal_row
        row._volna_position = item.get_position()
        row._volna_time.set_text(journal_row.time_text)
        row._volna_source.set_text(
            f"{journal_row.level_text} · {journal_row.source_text}"
            if journal_row.level_text
            else journal_row.source_text
        )
        row._volna_message.set_text(journal_row.event.message)

        row.remove_css_class("is-warning")
        row.remove_css_class("is-error")
        if journal_row.event.level is Level.ERROR:
            row.add_css_class("is-error")
        elif journal_row.event.level is Level.WARNING:
            row.add_css_class("is-warning")

        tooltip = journal_row.event.message
        if journal_row.event.detail:
            tooltip += f"\n\n{journal_row.event.detail}"
        row.set_tooltip_text(tooltip)
        row.update_property([Gtk.AccessibleProperty.LABEL], [journal_row.accessible])

    def _on_key(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        if keyval != Gdk.KEY_c or not (state & Gdk.ModifierType.CONTROL_MASK):
            return False

        selected = self._selection.get_selected_item()
        if not isinstance(selected, JournalRow):
            return False
        self._copy(selected)
        return True

    def _copy(self, journal_row: JournalRow) -> None:
        display = self._view.get_display()
        if display is not None:
            # ``Gdk.Clipboard`` in PyGObject exposes ``set``; there is no
            # ``set_text`` on the X11 clipboard object.
            display.get_clipboard().set(journal_row.copy_text())
