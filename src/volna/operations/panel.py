"""The bottom panel's «Операции» tab: one 24 px row per session operation.

The panel is a renderer for :class:`volna.operations.OperationBook`: rows are
created when an operation is added and updated in place as its progress
changes, so a delete of a thousand objects does not rebuild the list a
thousand times. Completed rows stay until the header's «Очистить завершённые»
button is pressed.

A row follows the design's six columns: glyph, name, 4 px progress, percent,
rate and status. The rate is «—» when the operation has nothing to measure:
deletion moves a tree through the trash and reports no bytes per second, and
an invented number would be worse than an empty cell.
"""

from __future__ import annotations

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from ..glyph import icon  # noqa: E402
from ..size import px  # noqa: E402
from ..widgets import hbox, label, vbox  # noqa: E402
from .model import Operation, OperationBook, OperationState  # noqa: E402

_STATE_CLASS = {
    OperationState.QUEUED: "is-queued",
    OperationState.RUNNING: "is-running",
    OperationState.DONE: "is-done",
    OperationState.PARTIAL: "is-partial",
    OperationState.FAILED: "is-failed",
    OperationState.CANCELLED: "is-cancelled",
}
_ALL_STATE_CLASSES = frozenset(_STATE_CLASS.values())
ROW_HEIGHT = 24


class OperationRow:
    """One operation's widgets; ``update`` mirrors the model in place."""

    def __init__(self, operation: Operation) -> None:
        self.operation = operation
        self.widget = hbox(px(8))
        self.widget.add_css_class("volna-op-row")
        self.widget.set_size_request(-1, px(ROW_HEIGHT))

        slot = Gtk.CenterBox()
        slot.set_size_request(px(20), -1)
        self._icon = icon(operation.glyph, px(16))
        slot.set_center_widget(self._icon)
        self.widget.append(slot)

        self._name = label(operation.title, "volna-op-name", ellipsize=True)
        self._name.set_size_request(px(280), -1)
        self.widget.append(self._name)

        self._bar = Gtk.ProgressBar()
        self._bar.add_css_class("volna-op-bar")
        self._bar.set_show_text(False)
        self._bar.set_valign(Gtk.Align.CENTER)
        self._bar.set_hexpand(True)
        self._bar.set_size_request(px(160), px(4))
        self.widget.append(self._bar)

        self._percent = label("", "volna-op-pct")
        self._percent.set_size_request(px(52), -1)
        self._percent.set_halign(Gtk.Align.END)
        self._percent.set_xalign(1)
        self.widget.append(self._percent)

        self._rate = label("", "volna-op-rate")
        self._rate.set_size_request(px(84), -1)
        self._rate.set_halign(Gtk.Align.END)
        self._rate.set_xalign(1)
        self.widget.append(self._rate)

        self._status = label("", "volna-op-status")
        self._status.set_size_request(px(92), -1)
        self.widget.append(self._status)

        # Only an operation with its own stop hook (a mount) gets the ✕: a
        # trash move has no point where it could be interrupted.
        self._cancel = Gtk.Button()
        self._cancel.add_css_class("volna-icon")
        self._cancel.add_css_class("volna-op-cancel")
        self._cancel.set_child(icon("close", px(12)))
        self._cancel.set_size_request(px(20), px(20))
        self._cancel.set_valign(Gtk.Align.CENTER)
        self._cancel.set_tooltip_text(_("Отменить операцию"))
        self._cancel.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Отменить операцию")]
        )
        self._cancel.connect("clicked", self._on_cancel)
        self.widget.append(self._cancel)

        self.update(operation)

    def update(self, operation: Operation) -> None:
        self.operation = operation
        self._name.set_text(operation.title)
        self._bar.set_fraction(operation.fraction)
        self._percent.set_text(operation.percent_text)
        self._rate.set_text(operation.rate or "—")
        self._status.set_text(operation.status)
        self._cancel.set_visible(
            operation.cancel is not None and not operation.finished
        )
        self._cancel.set_sensitive(not operation.finished)

        for css_class in _ALL_STATE_CLASSES:
            self.widget.remove_css_class(css_class)
        self.widget.add_css_class(_STATE_CLASS[operation.state])

        tooltip = f"{operation.title}\n{operation.status}"
        if operation.detail:
            tooltip = f"{tooltip}\n{operation.detail}"
        self.widget.set_tooltip_text(tooltip)
        self.widget.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [f"{operation.title}: {operation.status}"],
        )

    def _on_cancel(self, _button: Gtk.Button) -> None:
        # The row stays «running» until the operation's own callback reports
        # the cancellation; a second click is refused meanwhile.
        self._cancel.set_sensitive(False)
        if self.operation.cancel is not None:
            self.operation.cancel()


class OperationsPanel:
    """The panel's content: a scrolling row list and its empty state."""

    def __init__(self, book: OperationBook) -> None:
        self._book = book
        self._rows: dict[int, OperationRow] = {}

        self._list = vbox(0)
        self._scroller = Gtk.ScrolledWindow()
        # No vexpand: GtkWidget.compute_expand propagates a vexpand child up
        # the whole chain, and the bottom window would start taking height
        # from the listing instead of keeping its 180 px. The outer stack
        # already allocates its visible child the full content area.
        self._scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scroller.set_child(self._list)
        self._scroller.add_css_class("volna-op-scroll")

        self._empty = label(_("Операций пока нет."), "volna-op-empty")
        self._empty.set_halign(Gtk.Align.CENTER)
        self._empty.set_valign(Gtk.Align.CENTER)

        self.widget = Gtk.Stack()
        self.widget.add_named(self._scroller, "list")
        self.widget.add_named(self._empty, "empty")
        self.widget.set_visible_child_name("empty")

        self._book.subscribe(self._on_change)
        for operation in self._book.operations():
            self._add_row(operation)
        self._sync()

    @property
    def rows(self) -> tuple[OperationRow, ...]:
        # Visual order (newest first), which follows the book, not dict order.
        return tuple(
            self._rows[operation.id]
            for operation in self._book.operations()
            if operation.id in self._rows
        )

    def _on_change(self, kind: str, operation: Operation | None) -> None:
        if kind == "added":
            assert operation is not None
            self._add_on_top(operation)
        elif kind == "changed":
            assert operation is not None
            row = self._rows.get(operation.id)
            if row is None:
                self._add_row(operation)
            else:
                row.update(operation)
        elif kind == "cleared":
            for row in self._rows.values():
                self._list.remove(row.widget)
            self._rows.clear()
            for current in self._book.operations():
                self._add_row(current)

        self._sync()

    def _add_on_top(self, operation: Operation) -> None:
        # A new row goes above the others. At the top the view stays there; a
        # scrolled list shifts its content by one row, so the offset grows by
        # the same amount and the rows the user reads do not move.
        adjustment = self._scroller.get_vadjustment()
        offset = adjustment.get_value()
        self._add_row(operation, top=True)
        if offset > 0:
            GLib.idle_add(self._keep_offset, offset + px(ROW_HEIGHT))

    def _keep_offset(self, offset: float) -> bool:
        # The new row is measured on the next layout pass; setting the value
        # earlier would clamp it to the old, shorter range.
        self._scroller.get_vadjustment().set_value(offset)
        return False

    def _add_row(self, operation: Operation, *, top: bool = False) -> None:
        row = OperationRow(operation)
        self._rows[operation.id] = row
        if top:
            self._list.prepend(row.widget)
        else:
            self._list.append(row.widget)

    def _sync(self) -> None:
        self.widget.set_visible_child_name("list" if self._rows else "empty")
