"""The bottom window: «Операции» and «Журнал» under a draggable divider.

The panel owns its header (two tabs, the journal controls, «Очистить
завершённые» and the collapse toggle), the stack that switches between the
operations list and the journal, the reveal that collapses it and the divider
that resizes it. It reports nothing to the window: the layout the settings
store writes is read back through :attr:`open` and :attr:`height`.

The divider belongs to the editor column, not to the whole centre: the bottom
window spans the full width under the left panel (spec 03 §3), so a full-width
grip band would read as an empty gap between the panel and the bottom header
(issue #61). The window appends :attr:`splitter` where the grip belongs and
calls :meth:`attach` with the pane that stays put while the panel resizes.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .display import BOTTOM_MAX_HEIGHT, BOTTOM_MIN_HEIGHT  # noqa: E402
from .glyph import icon  # noqa: E402
from .journal_panel import JournalPanel  # noqa: E402
from .operations import Operation, OperationBook  # noqa: E402
from .operations.panel import OperationsPanel  # noqa: E402
from .selection_panel import VISIBLE_FROM, SelectionPanel  # noqa: E402
from .size import px  # noqa: E402
from .splitter import PanelSplitter  # noqa: E402
from .widgets import hbox, icon_button, vbox  # noqa: E402


class BottomPanel:
    """The collapsible bottom window with its views.

    «Операции» and «Журнал» are permanent; «Выделение» is contextual and shows
    only while a tab has more than two selected objects (see
    .selection_panel.VISIBLE_FROM). It is the last tab, so appearing and
    disappearing never shifts the permanent tabs under the pointer.
    """

    def __init__(
        self,
        *,
        operations: OperationBook,
        operations_panel: OperationsPanel,
        journal_panel: JournalPanel,
        selection_panel: SelectionPanel,
        open_: bool,
        height: int,
    ) -> None:
        self._operations = operations
        self._journal_panel = journal_panel
        self._selection_panel = selection_panel
        self._open = open_
        self._height = height
        self._view = "ops"
        # The last permanent tab shown: where hiding «Выделение» returns to.
        self._fallback_view = "ops"
        self._selection_visible = False
        self._drag_start = height

        self._splitter = PanelSplitter(
            Gtk.Orientation.VERTICAL,
            on_begin=self._on_splitter_begin,
            on_update=self._on_splitter_update,
            on_end=self._on_splitter_end,
            tooltip="Изменить высоту нижней панели",
        )
        self._splitter.set_resizable(open_)

        self.tab_buttons: dict[str, Gtk.Button] = {}
        self.widget = self._build(operations_panel, selection_panel)
        self._operations.subscribe(self._on_operations_changed)
        self._on_operations_changed("", None)

    @property
    def open(self) -> bool:
        """Whether the panel is expanded; the layout the store persists."""
        return self._open

    @property
    def height(self) -> int:
        """The content height in device pixels; the layout the store persists."""
        return self._height

    @property
    def splitter(self) -> PanelSplitter:
        """The grip above the panel; the window places it in the editor column."""
        return self._splitter

    def attach(self, parent: Gtk.Widget) -> None:
        """Watch drags on ``parent`` and start when the press lands on the grip."""
        self._splitter.attach(parent)

    def _build(
        self, operations_panel: OperationsPanel, selection_panel: SelectionPanel
    ) -> Gtk.Box:
        bottom = vbox(0)
        bottom.add_css_class("volna-bottom")

        header = Gtk.CenterBox()
        header.add_css_class("volna-bottom-header")
        header.set_size_request(-1, px(40))

        tabs = hbox(0)
        self.operations_tab = self._tab("Операции", "ops", active=True)
        tabs.append(self.operations_tab)
        tabs.append(self._tab("Журнал", "journal"))
        self.selection_tab = self._tab("Выделение", "selection")
        self.selection_tab.set_visible(False)
        tabs.append(self.selection_tab)
        header.set_start_widget(tabs)

        controls = self._journal_panel.controls
        controls.set_visible(False)
        selection_controls = selection_panel.controls
        selection_controls.set_visible(False)

        actions = hbox(px(8))
        actions.set_margin_end(px(6))
        actions.append(controls)
        actions.append(selection_controls)
        self.clear_button = icon_button(
            "trash",
            "Очистить завершённые",
            self._on_clear_operations,
            size=px(28),
            icon_size=px(16),
            extra_class="volna-op-clear",
        )
        actions.append(self.clear_button)
        glyph, text = self._toggle_state()
        self.toggle = icon_button(glyph, text, self._toggle_panel)
        actions.append(self.toggle)
        header.set_end_widget(actions)
        self._sync_actions()

        self.stack = Gtk.Stack()
        self.stack.add_css_class("volna-bottom-content")
        self.stack.set_size_request(-1, self._height)
        self.stack.add_named(operations_panel.widget, "ops")
        self.stack.add_named(self._journal_panel.widget, "journal")
        self.stack.add_named(selection_panel.widget, "selection")
        self.stack.set_visible_child_name(self._view)

        self._revealer = Gtk.Revealer()
        self._revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self._revealer.set_transition_duration(120)
        self._revealer.set_child(self.stack)
        self._revealer.set_reveal_child(self._open)

        bottom.append(header)
        bottom.append(self._revealer)
        return bottom

    def _tab(self, text: str, view: str, *, active: bool = False) -> Gtk.Button:
        tab = Gtk.Button(label=text)
        tab.set_has_frame(False)
        tab.add_css_class("volna-bottom-tab")
        if active:
            tab.add_css_class("is-active")
        tab.connect("clicked", lambda _button: self._select(view))
        self.tab_buttons[view] = tab
        return tab

    def _select(self, view: str) -> None:
        if view == "selection" and not self._selection_visible:
            return

        self._show_view(view)
        if not self._open:
            # Choosing a tab is a request for its content, not just a label:
            # a collapsed panel opens instead of switching invisibly.
            self._set_open(True)
        if self._view == "journal":
            self._journal_panel.activate()

    def _show_view(self, view: str) -> None:
        """Switch the active tab and the stack without touching panel state."""
        if view != self._view:
            self._view = view
            if view != "selection":
                self._fallback_view = view
            for key, button in self.tab_buttons.items():
                if key == view:
                    button.add_css_class("is-active")
                else:
                    button.remove_css_class("is-active")
            self.stack.set_visible_child_name(view)

        self._sync_actions()

    def show_selection(self, count: int) -> None:
        """Mirror the active tab's selection: the tab exists from three objects.

        One or two selected objects are read from the listing itself; a larger
        set is worth a list of its own. Hiding the tab the user is on returns
        to the last permanent tab, without opening a collapsed panel.
        """
        visible = count >= VISIBLE_FROM
        self.selection_tab.set_visible(visible)
        text = f"Выделение ({count})" if visible else "Выделение"
        if self.selection_tab.get_label() != text:
            self.selection_tab.set_label(text)

        if visible == self._selection_visible:
            return

        self._selection_visible = visible
        if not visible and self._view == "selection":
            self._show_view(self._fallback_view)

    def _toggle_panel(self) -> None:
        self._set_open(not self._open)

    def _set_open(self, open_: bool) -> None:
        if open_ == self._open:
            return

        self._open = open_
        self._revealer.set_reveal_child(open_)
        self._splitter.set_resizable(open_)
        self._sync_actions()

        glyph, text = self._toggle_state()
        self.toggle.set_child(icon(glyph, px(16)))
        self.toggle.set_tooltip_text(text)
        self.toggle.update_property([Gtk.AccessibleProperty.LABEL], [text])

    def _toggle_state(self) -> tuple[str, str]:
        """Glyph and label of the collapse toggle for the current state."""
        if self._open:
            return "min", "Свернуть панель"

        return "max", "Развернуть панель"

    def _sync_actions(self) -> None:
        """Show each tab's own header actions; a collapsed panel shows none."""
        view = self._view if self._open else None
        self._journal_panel.controls.set_visible(view == "journal")
        self._selection_panel.controls.set_visible(view == "selection")
        self.clear_button.set_visible(view == "ops")

    def _on_clear_operations(self) -> None:
        self._operations.clear_finished()

    def _on_operations_changed(self, _kind: str, _operation: Operation | None) -> None:
        self.clear_button.set_sensitive(self._operations.has_finished)
        active = sum(
            not operation.finished for operation in self._operations.operations()
        )
        self.operations_tab.set_label(f"Операции ({active})" if active else "Операции")

    def _on_splitter_begin(self) -> None:
        self._drag_start = self._height

    def _on_splitter_update(self, _offset_x: float, offset_y: float) -> None:
        # Dragging the divider up grows the panel, so the offset is inverted.
        self._set_height(self._drag_start - round(offset_y))

    def _on_splitter_end(self) -> None:
        pass

    def _set_height(self, height: int) -> None:
        height = max(px(BOTTOM_MIN_HEIGHT), min(px(BOTTOM_MAX_HEIGHT), height))
        if height == self._height:
            return

        self._height = height
        self.stack.set_size_request(-1, height)
