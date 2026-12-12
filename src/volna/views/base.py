"""Contract every listing view implements.

One mode = one module implementing :class:`ListingView`; the tab owns the
dispatch (design/view-modes.md D1–D4). Data is identical across modes — only
the widget tree differs — so ``render`` receives the same sections everywhere.
"""

from __future__ import annotations

import abc
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import ClassVar

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from ..display import ColumnWidths, GroupAction, ViewMode, ViewSettings  # noqa: E402
from ..scroll_memory import ReadingPosition  # noqa: E402
from ..thumbnails import Thumbnailer  # noqa: E402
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


def _shift_held(gesture: Gtk.GestureClick | None) -> bool:
    """Whether Shift was held for the press this gesture is routing.

    The context menu shows the destructive variant of the delete action when
    the right click itself carries Shift, the same gesture file managers use
    for «delete permanently».
    """
    if gesture is None:
        return False

    state = gesture.get_current_event_state()
    return bool(state & Gdk.ModifierType.SHIFT_MASK)


class ListingView(abc.ABC):
    """One presentation of the listing: build a widget, render sections."""

    mode: ClassVar[ViewMode]

    # Every mode scrolls one ``Gtk.ScrolledWindow``; the subclass creates it in
    # its own ``__init__`` and leaves it here for the shared reading-position
    # code. Only the axis differs: «Столбцы» read along the horizontal edge.
    _scroller: Gtk.ScrolledWindow

    def __init__(
        self,
        *,
        on_activate: Callable[[ListingItem], None],
        on_group_action: Callable[[str, GroupAction], None] | None = None,
        on_column_widths: Callable[[ColumnWidths], None] | None = None,
        on_context: Callable[[ListingItem, float, float, bool], bool] | None = None,
        thumbnails: Thumbnailer | None = None,
    ) -> None:
        self._on_activate = on_activate
        self._on_group_action = on_group_action or (lambda *_args: None)
        self._on_context = on_context or (lambda *_args: False)
        # Widths are a global layout setting; only the table reports drags.
        self._on_column_widths = on_column_widths or (lambda _widths: None)
        # Injected from the application root; ``None`` (tests, a build without
        # previews) keeps every view on glyphs.
        self._thumbnails = thumbnails
        self._settings = ViewSettings()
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
        strip. Left clicks on the chevron are left to the button.
        """
        self._click_root = root
        # A `Gtk.GestureClick` with the default button (=0) only sees the
        # primary button in this GTK build, so the right button gets its own
        # controller; both capture the press before a ListView row sees it.
        for button in (1, 3):
            click = Gtk.GestureClick()
            click.set_button(button)
            click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            click.connect("pressed", self._on_group_pressed, button)
            root.add_controller(click)

    def _on_group_pressed(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
        button: int,
    ) -> bool:
        del n_press
        return self._handle_group_press(button, x, y, gesture)

    def _handle_group_press(
        self,
        button: int,
        x: float,
        y: float,
        gesture: Gtk.GestureClick | None = None,
    ) -> bool:
        """Toggle on the left button, open the menu on the right; claim it.

        Returns ``True`` when the press is consumed. ``gesture`` is optional so
        that tests can drive the routing without a real input device.
        """
        if self._click_root is None:
            return False

        header, on_chevron = self._group_at(x, y)
        if header is None:
            return self._handle_item_press(button, x, y, gesture)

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
    ) -> bool:
        """Offer a right click on an item to the tab; claim it when consumed."""
        if button != 3:
            return False

        found = self._item_at(x, y)
        if found is None:
            return False

        item, _widget = found
        if not self._on_context(item, x, y, _shift_held(gesture)):
            return False
        if gesture is not None:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        return True

    def _item_at(self, x: float, y: float) -> tuple[ListingItem, Gtk.Widget] | None:
        """The item under a point, via the widget its factory marked."""
        root = self._click_root
        if root is None:
            return None

        node = root.pick(int(x), int(y), Gtk.PickFlags.DEFAULT)
        while node is not None and node is not root:
            item = getattr(node, "volna_item", None)
            if isinstance(item, ListingItem):
                return item, node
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
        index = self._position_of_path(position.path)
        if index is None:
            return False

        self._scroll_token += 1
        token = self._scroll_token
        self._restore_tick(token, position, also_visible, 0)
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
        position: ReadingPosition,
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

        index = self._position_of_path(position.path)
        if index is not None and (
            position.offset is None or self._item_widget(position.path) is None
        ):
            # A reveal (no offset) always asks the list, because its bounds can
            # still be stale while the new listing is laid out. With an exact
            # place, a repeated scroll_to on an already visible row makes the
            # virtual list apply another asynchronous scroll after the
            # correction, and the listing lands one row away.
            self._scroll_to_position(index)

        if index is not None and self._restore_settled(position):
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
        if path is None or self._item_widget(path) is not None:
            return

        # Reuse the restore loop: one ``scroll_to`` can still reach a list
        # without its full extent, and «Столбцы» re-chunk after the width
        # settles, so the reveal needs the same retries as the anchor.
        self.restore_reading_position(ReadingPosition(path))

    def _restore_settled(self, position: ReadingPosition) -> bool:
        """Whether the requested place is on screen and aligned."""
        widget = self._item_widget(position.path)
        if widget is None:
            return False

        if position.offset is None:
            # A reveal is done as soon as the folder is on screen.
            return True

        current = self._widget_offset(widget)
        adjustment = self._scroll_adjustment()
        if current is None or adjustment is None:
            return False

        delta = current - position.offset
        if abs(delta) <= _SCROLL_SETTLE_PX:
            return True

        adjustment.set_value(adjustment.get_value() + delta)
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
