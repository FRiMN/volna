"""Contract every listing view implements.

One mode = one module implementing :class:`ListingView`; the tab owns the
dispatch (design/view-modes.md D1–D4). Data is identical across modes — only
the widget tree differs — so ``render`` receives the same sections everywhere.
"""

from __future__ import annotations

import abc
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from ..display import ColumnWidths, GroupAction, ViewMode, ViewSettings  # noqa: E402
from ..scroll_memory import ReadingPosition  # noqa: E402
from ..size import px  # noqa: E402
from ..thumbnails import Thumbnailer  # noqa: E402
from ..transfer_dnd import DragSession, DropZone  # noqa: E402
from .group_header import GroupHeader  # noqa: E402
from .item import ListingItem  # noqa: E402

# A restored position cannot ask GTK to align the item to the edge (this GTK
# build has no ALIGN_TOP), so the view calls scroll_to and then corrects the
# adjustment itself. Both need a laid-out list: the restore is first requested
# in an idle that can run before the new rows are measured, so it retries over
# a few frames. A longer loop would fight the user's own scrolling.
_SCROLL_RESTORE_ATTEMPTS = 20
_SCROLL_RESTORE_INTERVAL_MS = 16
# A row's own padding can keep it a pixel or two away from the column's edge;
# that is the same place for the reader, and chasing it would scroll on every
# frame.
_SCROLL_SETTLE_PX = 2.0

# Painted by the views, not by GTK: the listing never selects a model row (a
# «Значки» row holds several tiles, «Подробности» interleaves group captions),
# so the state lives in the tab and arrives here as class names
# (design/decisions/view/listing-selection.md).
SELECTED_CLASS = "volna-selected"
CURRENT_CLASS = "volna-current"
CUT_CLASS = "volna-cut"

# The rubber band of a drag on empty space: the views paint the rectangle
# above the listing and report what it covers.
BAND_CLASS = "volna-rubber-band"


@dataclass(frozen=True, slots=True)
class Section:
    """A part of the listing under an optional header (one group).

    The tab builds one unnamed section (``header=None``) for an ungrouped
    listing and one named section per group otherwise; the header's item
    summary is ``stats`` — folders, files and size, the same string the editor
    header shows (design/grouping.md D4). ``key`` identifies the group to the
    tab's collapse state and ``collapsed`` says whether the tab
    currently hides this group's content (design/grouping.md D13): a view only
    *renders* the state, the tab decides it.
    """

    items: tuple[ListingItem, ...]
    header: str | None = None
    key: str | None = None
    collapsed: bool = False
    stats: str = ""


@dataclass(frozen=True, slots=True)
class OutlineGroup:
    """One group of the outline popover (design/group-outline.md §2).

    The tab builds it from the same sections the listing renders, so the
    popover's labels, order and counters cannot drift from the listing's. It
    carries no items: the outline is a map of the listing, not a copy of it.
    """

    key: str
    label: str
    count: int
    stats: str = ""
    collapsed: bool = False


@dataclass(frozen=True, slots=True)
class GroupReadingPosition:
    """A group caption at the reading edge and its distance from it.

    The caption counterpart of :class:`ReadingPosition`: collapsing a group
    hides its items, so the caption is the anchor that survives the render
    (design/grouping.md D14). ``None`` means «bring the caption into view»
    rather than restore an exact offset.
    """

    key: str
    offset: float | None = None


ReadingAnchor = ReadingPosition | GroupReadingPosition


def _pressed_modifiers(gesture: Gtk.GestureClick | None) -> tuple[bool, bool]:
    """Whether Ctrl and Shift were held for the press this gesture routes.

    Read from the press itself rather than from the keyboard state: the
    modifiers that qualify a click are the ones the user held while clicking.
    """
    if gesture is None:
        return False, False

    state = gesture.get_current_event_state()
    return bool(state & Gdk.ModifierType.CONTROL_MASK), bool(
        state & Gdk.ModifierType.SHIFT_MASK
    )


def _shift_held(gesture: Gtk.GestureClick | None) -> bool:
    """Whether Shift was held for the press this gesture is routing.

    The context menu shows the destructive variant of the delete action when
    the right click itself carries Shift, the same gesture file managers use
    for «delete permanently».
    """
    return _pressed_modifiers(gesture)[1]


@dataclass(frozen=True, slots=True)
class ItemPress:
    """A primary press on a listing item, with the modifiers that qualify it.

    The view only routes it: which item the click selects, adds to or ranges
    over is the tab's decision, because the selection outlives the view.
    """

    item: ListingItem
    ctrl: bool = False
    shift: bool = False


class ListingView(abc.ABC):
    """One presentation of the listing: build a widget, render sections."""

    mode: ClassVar[ViewMode]

    # Every mode scrolls one ``Gtk.ScrolledWindow``; the subclass creates it in
    # its own ``__init__`` and leaves it here for the shared reading-position
    # code. Only the axis differs: «Столбцы» read along the horizontal edge.
    _scroller: Gtk.ScrolledWindow
    _overlay: Gtk.Overlay

    def __init__(
        self,
        *,
        on_activate: Callable[[ListingItem], None],
        on_group_action: Callable[[str, GroupAction], None] | None = None,
        on_column_widths: Callable[[ColumnWidths], None] | None = None,
        on_context: Callable[[ListingItem, float, float, bool], bool] | None = None,
        on_empty_context: Callable[[float, float], bool] | None = None,
        on_select: Callable[[ItemPress], None] | None = None,
        on_clear_selection: Callable[[], None] | None = None,
        on_band: Callable[[frozenset[str]], None] | None = None,
        thumbnails: Thumbnailer | None = None,
        dnd: DragSession | None = None,
        on_drag: Callable[[ListingItem, frozenset[str]], Gdk.ContentProvider | None]
        | None = None,
        drop_directory: Callable[[], Path | None] | None = None,
    ) -> None:
        self._on_activate = on_activate
        self._on_group_action = on_group_action or (lambda *_args: None)
        self._on_context = on_context or (lambda *_args: False)
        # A right click on the empty tail of the listing is not an item
        # action; the tab uses it for actions of the directory itself.
        self._on_empty_context = on_empty_context or (lambda _x, _y: False)
        # Selection is the tab's state; the view reports the press and paints
        # what the tab decided (design/decisions/view/listing-selection.md).
        self._on_select = on_select or (lambda _press: None)
        self._on_clear_selection = on_clear_selection or (lambda: None)
        # A rubber band reports what it covers; the tab turns that into its
        # selection, so a drag previews and commits through the same state.
        self._on_band = on_band or (lambda _paths: None)
        # Widths are a global layout setting; only the table reports drags.
        self._on_column_widths = on_column_widths or (lambda _widths: None)
        # Injected from the application root; ``None`` (tests, a build without
        # previews) keeps every view on glyphs.
        self._thumbnails = thumbnails
        # Drag and drop inside the window: the session holds the running drag,
        # ``on_drag`` turns the item under the pointer into the dragged set
        # (design/decisions/files/copy-move.md). Without them (widget tests of
        # a bare view) the listing neither starts nor accepts a drag.
        self._dnd = dnd
        self._on_drag = on_drag
        self._drop_directory = drop_directory
        self._drag_widget: Gtk.Widget | None = None
        # A plain press on a member of a multi-item selection waits for the
        # release: a drag must carry the whole set, a click narrows it.
        self._deferred_press: ItemPress | None = None
        # The set as it was at that press: a drag from a member carries it even
        # if something narrowed the selection before the drag started.
        self._pressed_selection: frozenset[str] = frozenset()
        self._scroll_step = (0.0, 0.0)
        self._scroll_timer: int | None = None
        self._settings = ViewSettings()
        # The state classes to paint, pushed by :meth:`show_selection` on every
        # render and on every click; empty until the tab has a selection.
        self._selected_paths: frozenset[str] = frozenset()
        self._current_path: str | None = None
        # Entries waiting in the clipboard for a move: painted dimmed.
        self._cut_paths: frozenset[str] = frozenset()
        # The rubber band: the rectangle, the selection it started from and
        # whether the current drag is one.
        self._band: Gtk.Widget | None = None
        self._banding = False
        self._band_start = (0.0, 0.0)
        self._band_base: frozenset[str] = frozenset()
        # Group-menu sensitivity, recomputed from the sections on every render
        # (design/grouping.md D14): a view cannot see the whole group set from a
        # single header, but it does see every section it is about to paint.
        self._others_collapsible = False
        self._any_expanded = False
        self._any_collapsed = False
        # Where group clicks are picked from (the mode's scrollable); ``None``
        # until the widget tree exists.
        self._click_root: Gtk.Widget | None = None
        # Captions by group key: ``Gtk.ListView`` recycles row widgets, and the
        # details table hosts a caption only in its first column.
        self._headers: dict[str, GroupHeader] = {}
        # Bumped by every scroll reset and restore: an alignment scheduled for
        # the previous listing must not move the one now on screen.
        self._scroll_token = 0
        # The last settled-looking observation of the current restore: a
        # geometry computed before GTK allocates the new rows can look right
        # once, then move on the next frame.
        self._restore_confirmation: tuple[int, float, float] | None = None

    @property
    def _previews(self) -> Thumbnailer | None:
        """The thumbnailer, or ``None`` while «Превью файлов и папок» is off."""
        return self._thumbnails if self._settings.show_thumbnails else None

    @property
    @abc.abstractmethod
    def widget(self) -> Gtk.Widget:
        """Root widget; the tab puts it into its own stack."""

    @abc.abstractmethod
    def render(self, sections: Sequence[Section]) -> None:
        """Replace everything on screen with ``sections``."""

    # -- group interaction ------------------------------------------------

    def _install_group_clicks(self, root: Gtk.Widget) -> None:
        """Route clicks on group captions through the view, not the widgets.

        ``Gtk.ListView`` and ``Gtk.ColumnView`` claim right clicks in their own
        capture phase, so a handler on the caption never sees them; a handler on
        the scroller does, and it also reaches the empty cells of a details
        strip. Left clicks are routed the same way: the view reports the press
        to the tab and does not claim it, so a double click still opens the
        item and the chevron still reaches its button.
        """
        self._click_root = root
        self._install_dnd(root)
        # A `Gtk.GestureClick` with the default button (=0) only sees the
        # primary button in this GTK build, so the right button gets its own
        # controller; both capture the press before a ListView row sees it.
        for button in (1, 3):
            click = Gtk.GestureClick()
            click.set_button(button)
            click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            click.connect("pressed", self._on_group_pressed, button)
            if button == 1:
                click.connect("released", self._on_group_released)
                click.connect("cancel", self._on_group_cancelled)
            root.add_controller(click)

    def _install_dnd(self, root: Gtk.Widget) -> None:
        """One drag source and one drop zone for the whole listing.

        Installed on the scroller, not on item factories: the item under the
        pointer is found the way clicks find it, so the three modes share one
        implementation and a recycled row carries no drag state (R-GTK-FACTORY).
        """
        session = self._dnd
        if session is None or self._on_drag is None:
            return

        source = Gtk.DragSource()
        source.set_actions(Gdk.DragAction.COPY | Gdk.DragAction.MOVE)
        source.connect("prepare", self._on_drag_prepare)
        source.connect("drag-begin", self._on_drag_begin)
        source.connect("drag-end", self._on_drag_end)
        root.add_controller(source)

        DropZone(
            root,
            session,
            self._drop_spot,
            on_motion=self._autoscroll,
            on_leave=self._stop_autoscroll,
        )

    def _on_drag_prepare(
        self, _source: Gtk.DragSource, x: float, y: float
    ) -> Gdk.ContentProvider | None:
        # A drag from empty space is a rubber band, from a caption a click.
        found = self._item_at(x, y)
        if found is None or self._on_drag is None or self._banding:
            return None

        self._drag_widget = found[1]
        snapshot = (
            self._pressed_selection
            if found[0].path in self._pressed_selection
            else frozenset()
        )
        return self._on_drag(found[0], snapshot)

    def _on_drag_begin(self, source: Gtk.DragSource, _drag: Gdk.Drag) -> None:
        # The set being dragged stays as it is: the click is not a click now.
        self._deferred_press = None
        # The picture under the pointer follows it, so the user sees what moves.
        widget = self._drag_widget
        self._drag_widget = None
        if widget is not None:
            source.set_icon(Gtk.WidgetPaintable.new(widget), 0, 0)

    def _on_drag_end(
        self, _source: Gtk.DragSource, _drag: Gdk.Drag, _delete_data: bool
    ) -> None:
        # Dropped, cancelled with Esc or released over nothing: always over.
        if self._dnd is not None:
            self._dnd.end()
        self._deferred_press = None
        self._pressed_selection = frozenset()
        self._stop_autoscroll()

    def _drop_spot(self, x: float, y: float) -> tuple[Path, Gtk.Widget] | None:
        """The folder row under the pointer; empty space is the directory itself."""
        found = self._item_at(x, y)
        if found is None:
            directory = (
                self._drop_directory() if self._drop_directory is not None else None
            )
            return None if directory is None else (directory, self._scroller)

        item, widget = found
        if not item.is_dir:
            return None

        return Path(item.path), widget

    def _autoscroll(self, x: float, y: float) -> None:
        """Scroll toward an edge the pointer is near while a drag is over it."""
        scroller = self._scroller
        zone = px(36)
        step_x = _edge_step(x, scroller.get_width(), zone)
        step_y = _edge_step(y, scroller.get_height(), zone)
        self._scroll_step = (step_x, step_y)
        if (step_x or step_y) and self._scroll_timer is None:
            self._scroll_timer = GLib.timeout_add(30, self._scroll_tick)

    def _scroll_tick(self) -> bool:
        step_x, step_y = self._scroll_step
        if not (step_x or step_y):
            self._scroll_timer = None
            return False

        for adjustment, step in (
            (self._scroller.get_hadjustment(), step_x),
            (self._scroller.get_vadjustment(), step_y),
        ):
            if adjustment is not None and step:
                limit = adjustment.get_upper() - adjustment.get_page_size()
                adjustment.set_value(min(max(adjustment.get_value() + step, 0), limit))

        return True

    def _stop_autoscroll(self) -> None:
        self._scroll_step = (0.0, 0.0)
        if self._scroll_timer is not None:
            GLib.source_remove(self._scroll_timer)
            self._scroll_timer = None

    def _install_band(self, root: Gtk.Widget) -> Gtk.Overlay:
        """Wrap the scrollable in an overlay and give it the rubber band.

        The rectangle is drawn in the viewport, above the listing, so it stays
        put while the content scrolls under it; what it covers is found from
        the items' own bounds, not from a mode-specific layout.
        """
        overlay = Gtk.Overlay()
        overlay.set_child(root)

        band = Gtk.Box()
        band.add_css_class(BAND_CLASS)
        # The rectangle is a picture: a press through it must reach the
        # listing, or a second drag would never begin.
        band.set_can_target(False)
        band.set_halign(Gtk.Align.START)
        band.set_valign(Gtk.Align.START)
        band.set_visible(False)
        overlay.add_overlay(band)
        # The rectangle is a picture, not content: it must not widen the
        # listing's minimum size and must not paint outside it.
        overlay.set_measure_overlay(band, False)
        overlay.set_clip_overlay(band, True)
        self._band = band

        drag = Gtk.GestureDrag()
        drag.set_button(1)
        # Capture, like the press routing: the toolkit's list views run their
        # own drag gestures, and a band starting on empty space must win.
        drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        drag.connect("drag-begin", self._on_band_begin)
        drag.connect("drag-update", self._on_band_update)
        drag.connect("drag-end", self._on_band_end)
        drag.connect("cancel", self._on_band_cancel)
        root.add_controller(drag)

        return overlay

    def _band_start_at(self, x: float, y: float) -> bool:
        """Whether a drag from here is a rubber band, not a control or an item.

        A drag that starts on an item belongs to the item (a double click, a
        column resize, the group chevron), so only empty space of the listing
        content starts a band.
        """
        root = self._click_root
        if root is None or not self._clears_selection_at(x, y):
            return False
        if self._item_at(x, y) is not None:
            return False
        header, _on_chevron = self._group_at(x, y)
        if header is not None:
            return False

        node = root.pick(int(x), int(y), Gtk.PickFlags.DEFAULT)
        while node is not None and node is not root:
            if isinstance(node, (Gtk.Button, Gtk.Range)):
                return False
            node = node.get_parent()

        return True

    def _on_band_begin(self, gesture: Gtk.GestureDrag, x: float, y: float) -> None:
        if not self._band_start_at(x, y):
            self._banding = False
            return

        ctrl, _shift = _pressed_modifiers(gesture)
        self._banding = True
        self._band_start = (x, y)
        self._band_base = self._selected_paths if ctrl else frozenset()
        self._show_band(x, y, x, y)
        # The band owns the drag now; the toolkit's own gestures around the
        # rows must not take the pointer back mid-rectangle.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _on_band_update(
        self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float
    ) -> None:
        if not self._banding:
            return

        x, y = self._band_start
        right, bottom = x + offset_x, y + offset_y
        self._show_band(x, y, right, bottom)
        self._on_band(self._band_base | self._band_paths(x, y, right, bottom))

    def _on_band_end(
        self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float
    ) -> None:
        if not self._banding:
            return

        x, y = self._band_start
        right, bottom = x + offset_x, y + offset_y
        self._on_band(self._band_base | self._band_paths(x, y, right, bottom))
        self._banding = False
        self._hide_band()

    def _on_band_cancel(
        self, _gesture: Gtk.GestureDrag, _sequence: object = None
    ) -> None:
        if not self._banding:
            return

        self._banding = False
        self._hide_band()
        # The drag was abandoned: put back what the preview replaced.
        self._on_band(self._band_base)

    def _show_band(self, x: float, y: float, right: float, bottom: float) -> None:
        band = self._band
        if band is None:
            return

        band.set_margin_start(int(min(x, right)))
        band.set_margin_top(int(min(y, bottom)))
        band.set_size_request(int(abs(right - x)), int(abs(bottom - y)))
        band.set_visible(True)

    def _hide_band(self) -> None:
        if self._band is not None:
            self._band.set_visible(False)

    def _band_paths(
        self, x: float, y: float, right: float, bottom: float
    ) -> frozenset[str]:
        """The items whose widget the rectangle covers, at least partly."""
        left, top = min(x, right), min(y, bottom)
        right, bottom = max(x, right), max(y, bottom)

        paths: set[str] = set()
        for widget, item in self._visible_items():
            found, bounds = widget.compute_bounds(self._scroller)
            if not found:
                continue

            if (
                bounds.get_x() < right
                and bounds.get_y() < bottom
                and bounds.get_x() + bounds.get_width() > left
                and bounds.get_y() + bounds.get_height() > top
            ):
                paths.add(item.path)

        return frozenset(paths)

    def _on_group_pressed(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
        button: int,
    ) -> bool:
        return self._handle_group_press(button, x, y, gesture, n_press)

    def _on_group_released(
        self, _gesture: Gtk.GestureClick, _n_press: int, _x: float, _y: float
    ) -> None:
        press, self._deferred_press = self._deferred_press, None
        if press is not None:
            # The snapshot stays for one drag start: a backend that reports the
            # release before the drag begins must not lose the pressed set.
            self._on_select(press)

    def _on_group_cancelled(
        self, _gesture: Gtk.GestureClick, _sequence: object = None
    ) -> None:
        self._deferred_press = None

    def _handle_group_press(
        self,
        button: int,
        x: float,
        y: float,
        gesture: Gtk.GestureClick | None = None,
        n_press: int = 1,
    ) -> bool:
        """Toggle on the left button, open the menu on the right; claim it.

        Returns ``True`` when the press is consumed. ``gesture`` is optional so
        that tests can drive the routing without a real input device.
        """
        if self._click_root is None:
            return False

        header, on_chevron = self._group_at(x, y)
        if header is None:
            return self._handle_item_press(button, x, y, gesture, n_press)

        if button == 1 and on_chevron:
            return False

        if button == 1:
            header.toggle()
        elif button == 3:
            header.open_menu()
        else:
            return False

        if gesture is not None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        return True

    def _handle_item_press(
        self,
        button: int,
        x: float,
        y: float,
        gesture: Gtk.GestureClick | None = None,
        n_press: int = 1,
    ) -> bool:
        """Route a press on an item: the menu on the right, the selection left.

        A primary press is never claimed: the row keeps its own handling, so a
        double click still opens the item and the table still focuses the row
        it activates (the same reason the toolkit's row selection is unused).
        """
        if button == 1:
            self._report_primary_press(x, y, gesture, n_press)
            return False

        if button != 3:
            return False

        found = self._item_at(x, y)
        if found is None:
            if self._clears_selection_at(x, y) and self._on_empty_context(x, y):
                if gesture is not None:
                    gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                return True
            return False

        item, _widget = found
        if not self._on_context(item, x, y, _shift_held(gesture)):
            return False
        if gesture is not None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        return True

    def _report_primary_press(
        self,
        x: float,
        y: float,
        gesture: Gtk.GestureClick | None,
        n_press: int,
    ) -> None:
        """Tell the tab what a primary press selected, or that it cleared."""
        # The second press of a double click must not toggle the item back out
        # when Ctrl is held: opening a row is not a selection gesture.
        if n_press > 1:
            return

        found = self._item_at(x, y)
        self._pressed_selection = frozenset()
        if found is None:
            # Ctrl turns the listing into an additive mode: neither a click nor
            # a drag on empty space may drop what is already selected.
            ctrl, _shift = _pressed_modifiers(gesture)
            if not ctrl and self._clears_selection_at(x, y):
                self._on_clear_selection()
            return

        item, _widget = found
        ctrl, shift = _pressed_modifiers(gesture)
        press = ItemPress(item, ctrl, shift)
        self._deferred_press = None
        selected = item.path in self._selected_paths
        if (
            gesture is not None
            and selected
            and not shift
            and (ctrl or len(self._selected_paths) > 1)
        ):
            # Applying the press now would change the set a drag carries:
            # a plain press would narrow it, a Ctrl press would drop this item.
            # Wait for the release, and let a drag use the set as it was.
            self._deferred_press = press
            self._pressed_selection = self._selected_paths
            return

        self._pressed_selection = frozenset()
        self._on_select(press)

    def _clears_selection_at(self, x: float, y: float) -> bool:
        """Whether a press on nothing is empty space rather than a control.

        «Подробности» override this: its column-header band is not the listing
        content, and dragging a column edge must not drop the selection.
        """
        del x, y
        return True

    # -- selection ---------------------------------------------------------

    def show_selection(self, paths: frozenset[str], current: str | None = None) -> None:
        """Paint the tab's selection, after a render or a click.

        Painting walks only the widgets that are on screen; a recycled one gets
        its state again from :meth:`mark_selection` when it is bound.
        """
        self._selected_paths = paths
        self._current_path = current
        self._repaint_selection()

    def show_cut(self, paths: frozenset[str]) -> None:
        """Dim the entries a ``Ctrl+X`` is holding for a move."""
        if paths == self._cut_paths:
            return

        self._cut_paths = paths
        self._repaint_selection()

    def mark_selection(self, widget: Gtk.Widget) -> None:
        """Apply the current selection to a widget just bound to an item.

        Called by every factory bind/fill path: a recycled widget must not keep
        the state of the item it showed before (R-GTK-FACTORY).
        """
        item = getattr(widget, "volna_item", None)
        self._decorate(widget, item.path if isinstance(item, ListingItem) else None)

    def _repaint_selection(self) -> None:
        for widget, item in self._visible_items():
            self._decorate(widget, item.path)

    def _decorate(self, widget: Gtk.Widget, path: str | None) -> None:
        _set_class(
            widget, SELECTED_CLASS, path is not None and path in self._selected_paths
        )
        _set_class(
            widget, CURRENT_CLASS, path is not None and path == self._current_path
        )
        _set_class(widget, CUT_CLASS, path is not None and path in self._cut_paths)

    @abc.abstractmethod
    def visible_paths(self) -> tuple[str, ...]:
        """The items the listing shows, in the order the user reads them.

        Shift+click ranges over this order and Ctrl+A takes it whole; group
        captions and collapsed groups are not in it, because they are not
        items. Each mode answers from its own model, so «Столбцы» reads by
        column and the other modes by row.
        """

    def paths_between(self, anchor: str, target: str) -> tuple[str, ...]:
        """The range from ``anchor`` to ``target`` in the visible order.

        An anchor that is no longer on screen cannot start a range, so the
        press selects just its target instead.
        """
        paths = self.visible_paths()
        try:
            first = paths.index(anchor)
            last = paths.index(target)
        except ValueError:
            return (target,)

        if first > last:
            first, last = last, first

        return paths[first : last + 1]

    def _item_at(self, x: float, y: float) -> tuple[ListingItem, Gtk.Widget] | None:
        """The item under a point, via the widget its factory marked.

        The walk stops at the first marked widget: it carries the answer in
        every mode, and everything above it is the table's own machinery — the
        row widget of «Подробности», which a bind callback must never hold
        (design/decisions/view/listing-selection.md). A marked widget without
        an item is a group strip, whose caption routes itself.
        """
        root = self._click_root
        if root is None:
            return None

        node = root.pick(int(x), int(y), Gtk.PickFlags.DEFAULT)
        while node is not None and node is not root:
            if hasattr(node, "volna_item"):
                item = node.volna_item
                return (item, node) if isinstance(item, ListingItem) else None

            node = node.get_parent()
        return None

    def _group_at(self, x: float, y: float) -> tuple[GroupHeader | None, bool]:
        """The caption under a point and whether the point is on its chevron."""
        root = self._click_root
        if root is None:
            return None, False

        node = root.pick(int(x), int(y), Gtk.PickFlags.DEFAULT)
        on_chevron = False
        while node is not None and node is not root:
            if isinstance(node, Gtk.Button) and node.has_css_class(
                "volna-group-chevron"
            ):
                on_chevron = True

            found = self._group_for_node(node)
            if found is not None:
                return found, on_chevron

            node = node.get_parent()

        return None, False

    def _group_for_node(self, node: Gtk.Widget) -> GroupHeader | None:
        """The caption a picked node belongs to; views extend this (details cells)."""
        return node if isinstance(node, GroupHeader) else None

    def _read_menu_state(self, sections: Sequence[Section]) -> None:
        """Cache what the group menu may offer, from the sections themselves."""
        self._others_collapsible = len(sections) > 1
        self._any_expanded = any(not section.collapsed for section in sections)
        self._any_collapsed = any(section.collapsed for section in sections)

    def apply(self, settings: ViewSettings) -> None:
        """React to display settings (content zoom); the tab re-renders afterwards."""
        self._settings = settings

    # A window panel reveal animates the editor's width over a few frames. A
    # width-driven mode would reflow on each of them and miss the frame
    # deadline; it holds the reflow until the animation has settled instead.
    def hold_reflow(self) -> None:  # noqa: B027
        """A container animation is resizing the view; reflow after it settles."""

    def release_reflow(self) -> None:  # noqa: B027
        """The animation settled; reflow to the width it left behind."""

    # Modes without numeric columns have no widths; the table overrides this.
    def apply_column_widths(self, widths: ColumnWidths) -> None:  # noqa: B027
        """React to the shared «Подробности» column widths."""
        del widths

    # -- reading position --------------------------------------------------

    def reading_position(self) -> ReadingPosition | None:
        """The item at the reading edge of the viewport and its offset.

        The edge is the top for the vertical modes and the left for «Столбцы».
        The first item that is at least partly visible wins; an item cut by the
        edge is restored there instead of being scrolled fully into view.
        """
        found = self._edge_item()
        if found is None:
            return None

        widget, item = found
        offset = self._widget_offset(widget)
        if offset is None:
            return ReadingPosition(item.path, 0.0)

        return ReadingPosition(item.path, max(0.0, offset))

    def reading_anchor(self) -> ReadingAnchor | None:
        """The topmost visible row, an item or a group caption, and its offset.

        The group actions use this instead of :meth:`reading_position`:
        collapsing a group hides its items, and the caption is what remains on
        screen to keep the reading place (design/grouping.md D14).
        """
        item = self._edge_item()
        caption = self._edge_caption()
        if item is None and caption is None:
            return None

        if item is None:
            assert caption is not None
            return self._caption_anchor(caption[0], caption[1])

        if caption is None:
            return self._item_anchor(item[0], item[1])

        item_span = self._widget_span(item[0])
        caption_span = self._widget_span(caption[0])
        if (
            item_span is not None
            and caption_span is not None
            and caption_span[0] <= item_span[0]
        ):
            return self._caption_anchor(caption[0], caption[1])

        return self._item_anchor(item[0], item[1])

    def group_reading_anchor(self, key: str) -> GroupReadingPosition:
        """Where group ``key``'s caption is now, or the reading edge if hidden.

        Used when a group action hides the current item anchor: the collapsed
        group's own caption becomes the surviving place to restore.
        """
        widget = self._caption_widget(key)
        if widget is not None:
            offset = self._widget_offset(widget)
            if offset is not None:
                return GroupReadingPosition(key, offset)

        return GroupReadingPosition(key, self._reading_edge())

    def _item_anchor(self, widget: Gtk.Widget, item: ListingItem) -> ReadingPosition:
        offset = self._widget_offset(widget)
        return ReadingPosition(item.path, 0.0 if offset is None else offset)

    def _caption_anchor(self, widget: Gtk.Widget, key: str) -> GroupReadingPosition:
        offset = self._widget_offset(widget)
        return GroupReadingPosition(key, 0.0 if offset is None else offset)

    def restore_reading_position(
        self,
        position: ReadingPosition,
        *,
        also_visible: str | None = None,
    ) -> bool:
        """Bring ``position``'s item back; False when the item is gone.

        ``scroll_to`` only guarantees that the item is visible, so the exact
        offset is applied afterwards. The restore repeats for a few frames:
        the listing may still be waiting for the layout that gives the rows
        their place. Without an offset the item is merely revealed.

        ``also_visible`` is an item that must be on screen once the place is
        restored — the folder an ancestor listing was entered from. It is
        scrolled into view only when the remembered place does not already
        show it, so the usual way up keeps the exact position.
        """
        return self.restore_reading_anchor(position, also_visible=also_visible)

    def restore_reading_anchor(
        self,
        anchor: ReadingAnchor,
        *,
        also_visible: str | None = None,
    ) -> bool:
        """Bring either an item or a group caption back into place."""
        index = self._position_of_anchor(anchor)
        if index is None:
            return False

        self._scroll_token += 1
        token = self._scroll_token
        self._restore_confirmation = None
        # Wait one frame before measuring: right after a render the pooled
        # widgets still carry the previous layout until GTK allocates the new
        # rows, and settling on their old bounds would end the restore before
        # the listing moved.
        GLib.timeout_add(
            _SCROLL_RESTORE_INTERVAL_MS,
            self._restore_tick,
            token,
            anchor,
            also_visible,
            0,
        )
        return True

    def reset_scroll(self) -> None:
        """Return to the start; called when this mode becomes active.

        Also invalidates a pending restore, so a scroll scheduled for the
        listing just left cannot move the one that replaced it.
        """
        self.cancel_scroll_restore()
        adjustment = self._scroll_adjustment()
        if adjustment is not None:
            adjustment.set_value(adjustment.get_lower())

    def cancel_scroll_restore(self) -> None:
        """Drop a pending restore; used when the view is going away."""
        self._scroll_token += 1

    # -- group reveal (design/group-outline.md §3) ------------------------

    def reveal_group(self, key: str) -> bool:
        """Bring group ``key``'s caption to the reading edge; False when absent.

        Navigation only: selection, settings, mode and the scan are untouched.
        The caption is scrolled into view first and aligned to the reading edge
        once the list has laid the row out; a caption already at the edge does
        not move. A key the listing no longer has is a no-op.
        """
        index = self._position_of_group(key)
        if index is None:
            return False

        self._scroll_token += 1
        self._reveal_tick(self._scroll_token, key, 0)
        return True

    def _position_of_group(self, key: str) -> int | None:
        """Model position of the group's caption row; None when the mode has none.

        The flat «Значки» grid and any listing without groups keep the default,
        so ``reveal_group`` reports False without scrolling anything.
        """
        del key
        return None

    def _caption_widget(self, key: str) -> Gtk.Widget | None:
        """The widget painting ``key``'s caption that the viewport can show."""
        del key
        return None

    def _reading_edge(self) -> float:
        """Viewport coordinate the reading edge sits at.

        The top for the vertical modes; «Подробности» overrides it to sit below
        its sticky column header.
        """
        return 0.0

    def _reveal_tick(self, token: int, key: str, attempt: int) -> bool:
        """Scroll and align once more; stop when the caption sits at the edge.

        The loop mirrors :meth:`_restore_tick`: ``scroll_to`` runs only while
        the caption is off screen, because a repeated ``scroll_to`` on a
        visible row makes the virtual list apply another asynchronous scroll
        after the correction and the caption lands away from the edge. The
        first ``scroll_to`` can also reach a list whose rows are not laid out
        yet, so a caption's bounds only become meaningful once they are.
        """
        if token != self._scroll_token:
            return False

        index = self._position_of_group(key)
        if index is None:
            return False

        if self._caption_widget(key) is None:
            # Off screen, or not laid out yet: ask the list to bring it.
            self._scroll_to_position(index)

        if self._reveal_aligned(key):
            return False

        if attempt + 1 >= _SCROLL_RESTORE_ATTEMPTS:
            return False

        GLib.timeout_add(
            _SCROLL_RESTORE_INTERVAL_MS, self._reveal_tick, token, key, attempt + 1
        )
        return False

    def _reveal_aligned(self, key: str) -> bool:
        """Put ``key``'s caption at the reading edge; True once it is there."""
        widget = self._caption_widget(key)
        if widget is None:
            # The row is not on screen yet; the loop retries once it is.
            return False

        offset = self._widget_offset(widget)
        adjustment = self._scroll_adjustment()
        if offset is None or adjustment is None:
            return False

        delta = offset - self._reading_edge()
        if abs(delta) <= _SCROLL_SETTLE_PX:
            return True

        adjustment.set_value(adjustment.get_value() + delta)
        return False

    def _caption_near_edge(
        self, matches: Callable[[Gtk.Widget], bool]
    ) -> Gtk.Widget | None:
        """The matched caption widget the viewport shows, nearest the edge.

        Virtual lists keep pooled widgets mapped outside the viewport, and a
        recycled cell can still carry a previous group's caption, so only a
        widget whose span overlaps the viewport can be the one the reader sees.
        """
        extent = self._viewport_extent()
        best: tuple[float, Gtk.Widget] | None = None
        for widget in _mapped_widgets(self._scroller.get_child()):
            if not matches(widget):
                continue

            span = self._widget_span(widget)
            if span is None:
                continue

            start, end = span
            if end <= 0 or start >= extent:
                continue

            distance = abs(start - self._reading_edge())
            if best is None or distance < best[0]:
                best = (distance, widget)

        return None if best is None else best[1]

    @property
    def _scroll_axis(self) -> Gtk.Orientation:
        """The axis the mode reads along; «Столбцы» override it."""
        return Gtk.Orientation.VERTICAL

    def _scroll_adjustment(self) -> Gtk.Adjustment | None:
        """The adjustment of the reading axis."""
        if self._scroll_axis == Gtk.Orientation.HORIZONTAL:
            return self._scroller.get_hadjustment()

        return self._scroller.get_vadjustment()

    @abc.abstractmethod
    def _position_of_path(self, path: str) -> int | None:
        """Model position of the row that shows the item at ``path``."""

    @abc.abstractmethod
    def _scroll_to_position(self, position: int) -> None:
        """Ask the mode's virtual list to bring a model position into view."""

    def _edge_item(self) -> tuple[Gtk.Widget, ListingItem] | None:
        """The item nearest the reading edge that the viewport overlaps."""
        if not self._scroller.get_mapped():
            return None

        extent = self._viewport_extent()
        if extent <= 0:
            return None

        best: tuple[float, Gtk.Widget, ListingItem] | None = None
        for widget, item in self._visible_items():
            span = self._widget_span(widget)
            if span is None:
                continue

            start, end = span
            if end <= 0 or start >= extent:
                continue

            if best is None or start < best[0]:
                best = (start, widget, item)

        return None if best is None else (best[1], best[2])

    def _edge_caption(self) -> tuple[Gtk.Widget, str] | None:
        """The group caption nearest the reading edge the viewport overlaps."""
        if not self._scroller.get_mapped():
            return None

        extent = self._viewport_extent()
        if extent <= 0:
            return None

        best: tuple[float, Gtk.Widget, str] | None = None
        for widget in _mapped_widgets(self._scroller.get_child()):
            if not isinstance(widget, GroupHeader) or not widget.key:
                continue

            span = self._widget_span(widget)
            if span is None:
                continue

            start, end = span
            if end <= 0 or start >= extent:
                continue

            if best is None or start < best[0]:
                best = (start, widget, widget.key)

        return None if best is None else (best[1], best[2])

    def _position_of_anchor(self, anchor: ReadingAnchor) -> int | None:
        if isinstance(anchor, GroupReadingPosition):
            return self._position_of_group(anchor.key)

        return self._position_of_path(anchor.path)

    def _anchor_widget(self, anchor: ReadingAnchor) -> Gtk.Widget | None:
        if isinstance(anchor, GroupReadingPosition):
            return self._caption_widget(anchor.key)

        return self._item_widget(anchor.path)

    def _viewport_extent(self) -> int:
        """Size of the reading axis the reader can see, in pixels."""
        if self._scroll_axis == Gtk.Orientation.HORIZONTAL:
            return self._scroller.get_width()

        return self._scroller.get_height()

    def _visible_items(self) -> Iterator[tuple[Gtk.Widget, ListingItem]]:
        """Mapped widgets that show an item, under the mode's virtual list.

        Every mode marks item widgets with ``volna_item``; group captions and
        recycled pool widgets without a current item are skipped. A mapped
        widget can still sit outside the viewport, so callers that need what
        the reader sees check the span against ``_viewport_extent``.
        """
        root = self._scroller.get_child()
        if root is None:
            return

        yield from _mapped_items(root)

    def _item_widget(self, path: str) -> Gtk.Widget | None:
        """The visible widget currently showing ``path``, if it is on screen."""
        extent = self._viewport_extent()
        if extent <= 0:
            return None

        for widget, item in self._visible_items():
            if item.path != path:
                continue

            # ``mapped`` is not enough: a virtual list keeps pooled widgets
            # mapped outside the viewport, and treating one as visible would
            # skip a scroll that the reader needs.
            span = self._widget_span(widget)
            if span is None:
                continue

            start, end = span
            if end <= 0 or start >= extent:
                continue

            return widget

        return None

    def _widget_span(self, widget: Gtk.Widget) -> tuple[float, float] | None:
        """Start and end of ``widget`` on the reading axis, in viewport pixels."""
        found, bounds = widget.compute_bounds(self._scroller)
        if not found:
            return None

        if self._scroll_axis == Gtk.Orientation.HORIZONTAL:
            start = bounds.get_x()
            return start, start + bounds.get_width()

        start = bounds.get_y()
        return start, start + bounds.get_height()

    def _widget_offset(self, widget: Gtk.Widget) -> float | None:
        """Distance from the reading edge to ``widget``, in viewport pixels."""
        span = self._widget_span(widget)

        return None if span is None else span[0]

    def _restore_tick(
        self,
        token: int,
        position: ReadingAnchor,
        also_visible: str | None,
        attempt: int,
    ) -> bool:
        """Apply the restore once more; stop when it has taken effect.

        ``scroll_to`` is repeated because the first call can reach a list whose
        scroll extent is still one viewport wide; the repeated call then works
        once the new columns or rows have been allocated. The model position is
        looked up again every tick: «Столбцы» and grouped «Значки» re-chunk when
        their width settles, and a row resolved before that would name another
        column.
        """
        if token != self._scroll_token:
            return False

        index = self._position_of_anchor(position)
        if index is not None and (
            position.offset is None or self._anchor_widget(position) is None
        ):
            # A reveal (no offset) always asks the list, because its bounds can
            # still be stale while the new listing is laid out. With an exact
            # place, a repeated scroll_to on an already visible row makes the
            # virtual list apply another asynchronous scroll after the
            # correction, and the listing lands one row away.
            self._scroll_to_position(index)

        if index is not None and self._restore_settled(position, token):
            self._ensure_visible(also_visible)
            return False

        if attempt + 1 >= _SCROLL_RESTORE_ATTEMPTS:
            return False

        GLib.timeout_add(
            _SCROLL_RESTORE_INTERVAL_MS,
            self._restore_tick,
            token,
            position,
            also_visible,
            attempt + 1,
        )
        return False

    def _ensure_visible(self, path: str | None) -> None:
        """Bring ``path`` into view if the restored place does not show it."""
        if path is None:
            return

        widget = self._item_widget(path)
        if widget is not None and self._fully_on_screen(widget):
            return

        # Reuse the restore loop: one ``scroll_to`` can still reach a list
        # without its full extent, and «Столбцы» re-chunk after the width
        # settles, so the reveal needs the same retries as the anchor.
        self.restore_reading_position(ReadingPosition(path))

    def _fully_on_screen(self, widget: Gtk.Widget) -> bool:
        """Whether ``widget`` lies wholly inside the reading viewport.

        An item taller than the viewport can never be shown whole; its leading
        edge at the reading edge is the best available and counts as fully on
        screen.
        """
        span = self._widget_span(widget)
        if span is None:
            return False

        start, end = span
        extent = self._viewport_extent()
        if end - start >= extent:
            return start >= -_SCROLL_SETTLE_PX

        return start >= -_SCROLL_SETTLE_PX and end <= extent + _SCROLL_SETTLE_PX

    def _reveal_settled(self, widget: Gtk.Widget) -> bool:
        """Whether a reveal shows ``widget`` whole; nudge it otherwise.

        Stopping at a partial overlap would leave the folder an ascent lands
        on half cut by an edge, so the reveal scrolls until the folder is
        wholly on screen (owner, 2026-12-18, follow-up to #96).
        """
        if self._fully_on_screen(widget):
            return True

        span = self._widget_span(widget)
        adjustment = self._scroll_adjustment()
        if span is None or adjustment is None:
            return False

        start, end = span
        extent = self._viewport_extent()
        if start < -_SCROLL_SETTLE_PX:
            adjustment.set_value(adjustment.get_value() + start)
        elif end > extent + _SCROLL_SETTLE_PX:
            adjustment.set_value(adjustment.get_value() + (end - extent))
        else:
            return True

        return False

    def _restore_settled(self, position: ReadingAnchor, token: int) -> bool:
        """Whether the requested place is on screen, aligned and stable."""
        widget = self._anchor_widget(position)
        if widget is None:
            self._restore_confirmation = None
            return False

        adjustment = self._scroll_adjustment()
        current = self._widget_offset(widget)
        if current is None or adjustment is None:
            # The row is not realised or the list has no axis yet; a later
            # frame may still lay it out.
            self._restore_confirmation = None
            return False

        if not self._align_to_place(widget, current, adjustment, position.offset):
            return False

        return self._confirm_stable(current, adjustment, token)

    def _align_to_place(
        self,
        widget: Gtk.Widget,
        current: float,
        adjustment: Gtk.Adjustment,
        offset: float | None,
    ) -> bool:
        """Whether the anchor sits where the place asks; nudge it otherwise.

        A reveal (``offset`` None) is done when the item lies wholly on screen;
        an exact place is done when its offset is within the settle tolerance.
        Both correct by scrolling, so the retry loop keeps calling until one
        of them reports done.
        """
        if offset is None:
            return self._reveal_settled(widget)

        delta = current - offset
        if abs(delta) <= _SCROLL_SETTLE_PX:
            return True

        # The reposition invalidates any stability evidence so far; the next
        # tick observes the new place from scratch.
        self._restore_confirmation = None
        adjustment.set_value(adjustment.get_value() + delta)
        return False

    def _confirm_stable(
        self, current: float, adjustment: Gtk.Adjustment, token: int
    ) -> bool:
        """Two observations in a row: a row allocated by the previous layout
        can still sit at the requested place until GTK lays out the new
        rows a frame later."""
        observation = (token, round(current, 2), round(adjustment.get_value(), 2))
        if self._restore_confirmation == observation:
            self._restore_confirmation = None
            return True

        self._restore_confirmation = observation
        return False


def _mapped_items(root: Gtk.Widget) -> Iterator[tuple[Gtk.Widget, ListingItem]]:
    """Item widgets below ``root`` that GTK currently has on screen."""
    child = root.get_first_child()
    while child is not None:
        if child.get_mapped() and child.get_root() is not None:
            item = getattr(child, "volna_item", None)
            if isinstance(item, ListingItem):
                yield child, item

            yield from _mapped_items(child)

        child = child.get_next_sibling()


def _mapped_widgets(root: Gtk.Widget | None) -> Iterator[Gtk.Widget]:
    """Widgets below ``root`` that GTK currently has allocated.

    The group-reveal walk needs every caption widget a mode paints, not only
    the item widgets :func:`_mapped_items` reports: a group caption carries no
    ``volna_item``. A pooled widget outside the viewport is still mapped, so
    callers check each span against the viewport before trusting it.
    """
    if root is None:
        return

    child = root.get_first_child()
    while child is not None:
        if child.get_mapped() and child.get_root() is not None:
            yield child
            yield from _mapped_widgets(child)

        child = child.get_next_sibling()


def _set_class(widget: Gtk.Widget, name: str, present: bool) -> None:
    """Add or remove a state class without redundantly invalidating the style."""
    has = widget.has_css_class(name)
    if present == has:
        return

    if present:
        widget.add_css_class(name)
    else:
        widget.remove_css_class(name)


def _edge_step(point: float, extent: float, zone: float) -> float:
    """Pixels to scroll per tick: faster the closer the point is to an edge."""
    if extent <= 0 or zone <= 0:
        return 0.0
    if point < zone:
        return -max(2.0, (zone - max(point, 0.0)) / zone * 24.0)
    if point > extent - zone:
        return max(2.0, (point - (extent - zone)) / zone * 24.0)
    return 0.0
