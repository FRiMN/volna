"""One directory tab: its own model, scanner and view-mode dispatch.

Tabs are independent so switching keeps that tab's listing, scroll position
and view mode; the window only shows the active tab and mirrors its status.

The tab owns the mode dispatch (design/view-modes.md D4): it creates one
:class:`ListingView` per available mode, keeps exactly one of them visible in
its stack and renders the loaded listing into the active view only.
"""

from __future__ import annotations

import logging
import os
import stat
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from gi.repository import Gdk, GLib, Gtk

from .controller import DirectoryController
from .core import DirModel, Entry, Event, Kind, ScanState, SortKey, counters_of
from .core.refresh import RefreshResult
from .display import (
    COLLAPSE_MODES,
    DEFAULT_CAPABILITIES,
    ColumnWidths,
    FileIcons,
    FolderIcons,
    Group,
    GroupAction,
    ViewCapabilities,
    ViewMode,
    ViewSettings,
    strategy_for,
)
from .files.transfer import TransferTarget
from .filetypes import DIRECTORY_MIME, mime_for
from .filtering import FilterMode, FilterQuery
from .folder_size import DEFAULT_DEPTH, FolderSize
from .folder_size_cache import FolderSizeCache
from .folder_size_service import FolderSizeService
from .history import NavigationHistory
from .i18n import _
from .naming import location_label, tab_icon, tab_title
from .rebasing import rebase_path
from .scroll_memory import ReadingPosition, ScrollMemory, child_on_path
from .selection import Selection
from .size import px
from .thumbnails import Thumbnailer, media_kind
from .transfer_dnd import DragSession
from .trash import TRASH_URI, is_trash_location
from .views.base import (
    GroupReadingPosition,
    ItemPress,
    ListingView,
    OutlineGroup,
    ReadingAnchor,
    Section,
)
from .views.format import (
    folder_size_tooltip,
    format_counters,
    format_date,
    format_folder_size,
    format_size,
)
from .views.item import ListingItem
from .views.registry import VIEWS_BY_MODE
from .watching import WatchBatch, Watcher, WatchFactory
from .widgets import dismiss_on_outside_click  # noqa: E402

_EMPTY_STATE_PAGE = "filter-empty"

_LOG = logging.getLogger("volna.tab")
_EntryStamp = tuple[
    str,
    Kind,
    int | None,
    float | None,
    int | None,
    str | None,
    FolderSize | None,
]


def _entry_stamp(entry: Entry, folder_size: FolderSize | None) -> _EntryStamp:
    """The fields a ``ListingItem`` is built from, as a comparable tuple."""
    return (
        entry.name,
        entry.kind,
        entry.size,
        entry.mtime,
        entry.mode,
        entry.origin,
        folder_size,
    )


# The smallest gap between two applied refresh patches. The watcher already
# coalesces events; this limit keeps a long stream of writes (or a build
# rewriting files) from re-sorting and re-rendering the listing on every
# batch. Changes that arrive during the gap stay queued and are not lost.
REFRESH_INTERVAL_MS = 300

# Folder sizes arrive one directory at a time; coalesce their renders so a
# listing with hundreds of folders does not rebuild its sections for each one.
FOLDER_SIZE_REFRESH_MS = 100


@dataclass(frozen=True, slots=True)
class _PendingScroll:
    """What to put on screen once a loaded listing is ready.

    ``position`` is the earlier reading position of the directory;
    ``came_from`` is the child of the new path on the way back to the directory
    the tab left, set only when the transition ascends (issue #96). It is
    revealed and selected when there is no position yet (the parent was never
    visited), when the position cannot be applied (its item has gone), or when
    the restored place does not show it.
    The navigation counter keeps a late scan from moving a listing the user
    left.
    """

    path: Path
    position: ReadingPosition | None
    came_from: str | None
    navigation: int


class DirectoryTab:
    """Owns one listing: ``model`` + controller + views + scroll."""

    def __init__(
        self,
        path: Path,
        *,
        on_change: Callable[[DirectoryTab], None],
        on_navigate: Callable[[DirectoryTab], None],
        on_filter: Callable[[DirectoryTab], None] | None = None,
        on_selection: Callable[[DirectoryTab], None] | None = None,
        view_settings: ViewSettings | None = None,
        base_settings: ViewSettings | None = None,
        base_preset_id: str | None = None,
        rule_signature: tuple[str, str, str] | None = None,
        on_enter: Callable[[DirectoryTab], None] | None = None,
        on_retarget: Callable[[DirectoryTab], None] | None = None,
        capabilities: ViewCapabilities = DEFAULT_CAPABILITIES,
        column_widths: ColumnWidths | None = None,
        on_column_widths: Callable[[ColumnWidths], None] | None = None,
        on_file_activated: Callable[[Path, Path], None] | None = None,
        on_restore: Callable[[Sequence[ListingItem]], None] | None = None,
        on_delete: Callable[[Sequence[ListingItem], bool], None] | None = None,
        on_create: Callable[[Path, bool], None] | None = None,
        on_rename: Callable[[DirectoryTab, ListingItem], None] | None = None,
        on_copy: Callable[[Sequence[ListingItem]], None] | None = None,
        on_cut: Callable[[Sequence[ListingItem]], None] | None = None,
        on_copy_name: Callable[[Sequence[ListingItem]], None] | None = None,
        on_paste: Callable[[], None] | None = None,
        dnd: DragSession | None = None,
        on_bookmark_toggle: Callable[[Path], None] | None = None,
        is_bookmarked: Callable[[Path], bool] | None = None,
        trash_uri: str = TRASH_URI,
        thumbnails: Thumbnailer | None = None,
        file_icons: FileIcons = FileIcons.OWN,
        folder_icons: FolderIcons = FolderIcons.OWN,
        folder_size_cache: FolderSizeCache | None = None,
        folder_size_enabled: bool = False,
        folder_size_depth: int = DEFAULT_DEPTH,
        watcher_factory: WatchFactory | None = None,
        on_watch_error: Callable[[DirectoryTab, str, str], None] | None = None,
    ) -> None:
        self.path = path
        self._history = NavigationHistory(path)
        self._capabilities = capabilities
        self._settings = (view_settings or ViewSettings()).normalized(capabilities)
        # The temporary layer of a folder-bound view: while it is active the
        # current snapshot is an overlay and ``_base_settings`` is the view to
        # return to when the tab leaves the bound subtree
        # (design/decisions/product/folder-presets.md).
        self._base_settings: ViewSettings | None = (
            base_settings.normalized(capabilities)
            if base_settings is not None
            else None
        )
        self._base_preset_id: str | None = (
            base_preset_id if self._base_settings is not None else None
        )
        self._rule_signature: tuple[str, str, str] | None = (
            rule_signature if self._base_settings is not None else None
        )
        # A navigation calls this after the new path is set and before the
        # reload, so the window can apply the folder rule before the first
        # listing of the directory is shown.
        self._on_enter = on_enter
        self._on_retarget = on_retarget
        # The filter is this tab's session state, not a stored display setting: it
        # narrows the loaded listing without rescanning, and a tab switch
        # restores it along with the listing (design/decisions/view/name-filter.md).
        self._filter = FilterQuery()
        self._filter_match_count: int | None = None
        # Selected paths of this tab, the range anchor and the current item.
        # Session state like the filter, not a stored display setting: it is
        # cleared by navigation and never written to settings.json
        # (design/decisions/view/listing-selection.md).
        self._selection = Selection()
        # «Иконки типов файлов» is application-wide (one choice in the settings
        # window), not part of the per-tab snapshot or the presets: the window
        # owns the value and hands it to every tab it creates
        # (design/decisions/view/file-type-icons.md).
        self._file_icons = file_icons
        # «Иконки папок» is its own application-wide choice: the folder is the
        # listing's landmark, so it does not follow the file mode
        # (design/decisions/view/folder-icons.md).
        self._folder_icons = folder_icons
        # The table layout is global (D30): the window owns it and hands every
        # tab the same snapshot; a drag is reported back through the callback.
        self._column_widths = (column_widths or ColumnWidths()).normalized()
        self._report_column_widths = on_column_widths
        self.model = DirModel(
            sort_key=self._settings.sort_key,
            reverse=self._settings.reverse,
            folders_first=self._settings.folders_first,
            show_hidden=self._settings.show_hidden,
        )
        self._on_change = on_change
        self._on_navigate = on_navigate
        # Filter hits are reported separately: a re-render must not touch the
        # status bar, where a transient operation note may still be showing.
        self._on_filter = on_filter or (lambda _tab: None)
        # The selection is this tab's session state; the window mirrors it into
        # the bottom panel and pays attention only to the active tab.
        self._on_selection = on_selection or (lambda _tab: None)
        # A tab does not know how to start a program itself; the window owns the
        # desktop integration and the status-bar feedback.
        self._on_file_activated = on_file_activated or (lambda _path, _directory: None)
        # Restore is a window action: the tab only reports the item the user
        # asked about and lets the window confirm and run it.
        self._on_restore = on_restore or (lambda _items: None)
        # Delete is likewise the window's: it owns the dialog, the background
        # job and the status note. The tab only names the target and whether
        # Shift asked for a permanent delete.
        self._on_delete = on_delete or (lambda _items, _permanent: None)
        # Create is the window's too: it owns the dialog, the filesystem call
        # and the status note. The empty-area menu reports the directory and
        # whether the user asked for a directory.
        self._on_create = on_create
        # Renaming is the window's too: it owns the modeless window and the
        # background job that fixes the target when the window opens. Without
        # the callback (widget tests) the row menu has no rename item.
        self._on_rename = on_rename
        # Copy, cut, copy-name and paste are the window's: it owns the system
        # clipboard and the transfer queue
        # (design/decisions/files/clipboard-dnd.md). Without the callbacks
        # (widget tests) the listing has neither the shortcuts nor the menu
        # items.
        self._on_copy = on_copy
        self._on_cut = on_cut
        self._on_copy_name = on_copy_name
        self._on_paste = on_paste
        # Drags start in the listing and end in a drop zone; the window owns
        # the session that holds the paths of the running drag.
        self._dnd = dnd
        # Bookmarks are window data too; the row menu asks for the current
        # state when it opens and reports the path to toggle. Without the
        # callback (widget tests) the menu has no bookmark item.
        self._on_bookmark_toggle = on_bookmark_toggle
        self._is_bookmarked = is_bookmarked or (lambda _path: False)
        self._trash_uri = trash_uri
        self._controller = DirectoryController(
            self.model, dispatch=GLib.idle_add, trash_uri=trash_uri
        )
        # Folder sizes are a separate optional layer: their own background
        # workers and their own per-tab result map. The session cache is shared
        # by the window's tabs and survives a tab, but not the process. Off by
        # default; the window applies its choice and depth to every tab.
        self._folder_size_enabled = folder_size_enabled
        self._folder_size_depth = folder_size_depth
        self._folder_size_service = FolderSizeService(
            dispatch=GLib.idle_add,
            max_depth=folder_size_depth,
        )
        self._folder_size_cache = (
            folder_size_cache if folder_size_cache is not None else FolderSizeCache()
        )
        self._folder_sizes: dict[str, FolderSize] = {}
        # Every directory row of the current listing: membership is checked per
        # delivered batch, and the entry carries the mtime that validates a
        # cache hit and the measured size used by sort/grouping.
        self._folder_candidates: dict[str, Entry] = {}
        self._folder_size_timer: int | None = None
        self._folder_size_order_dirty = False
        self._folder_size_selection_dirty = False
        self._restart_folder_sizes_after_refresh = False

        # One view per available mode; the stack shows exactly one of them.
        self._views: dict[ViewMode, ListingView] = {
            mode: factory(
                on_activate=self._on_item_activated,
                on_group_action=self._on_group_action,
                on_column_widths=self._on_column_widths_changed,
                on_context=self._on_item_context,
                on_empty_context=self._on_empty_context,
                on_select=self._on_item_pressed,
                on_clear_selection=self._on_blank_pressed,
                on_band=self._on_band_selected,
                thumbnails=thumbnails,
                dnd=dnd,
                on_drag=self._begin_drag,
                drop_directory=lambda: self.path,
            )
            for mode, factory in VIEWS_BY_MODE.items()
            if mode in capabilities.modes
        }
        self._stack = Gtk.Stack()
        for mode, view in self._views.items():
            self._stack.add_named(view.widget, mode.value)
        # The empty state is a stack page, not an overlay: the stack keeps the
        # active view's identity when the query matches nothing, so switching
        # modes or clearing the query does not rebuild the view.
        self._empty_state = self._create_empty_state()
        self._stack.add_named(self._empty_state, _EMPTY_STATE_PAGE)
        self.widget = self._stack
        self._install_select_all()
        self._active_view = self._views[self._settings.view_mode]
        self._stack.set_visible_child_name(self._settings.view_mode.value)
        for view in self._views.values():
            view.apply(self._settings)
            view.apply_column_widths(self._column_widths)

        self._loaded = False
        self._closed = False
        self._refresh_scheduled = False
        # Collapsed listing groups, by key (design/grouping.md D11): a session
        # state of this tab, not a stored display setting. Keys are namespaced
        # by criterion (``today``, ``size:large``, …) and the shared «Папки»
        # group is ``folders``, so switching the grouping cannot collapse an
        # unrelated group.
        self._collapsed_groups: set[str] = set()
        # The outline popover's rows, rebuilt by every render from the same
        # sections the listing shows (design/group-outline.md §2): light data,
        # never the sections themselves, so reading it cannot rescan or hold
        # the listing's items alive.
        self._outline: tuple[OutlineGroup, ...] = ()
        # One popover per tab, parented to the tab's stack for its lifetime: a
        # fresh popover per right click was reparented and torn down around
        # every open, which GTK reports as broken active-state accounting and
        # can compute its pointing position against a widget already gone.
        self._menu_shell = self._create_menu_shell()
        self._context_popover: Gtk.Popover | None = None
        self._reflow_view: ListingView | None = None
        # Where the user was in every directory this tab has left, for the
        # session (design/decisions/view/scroll-memory.md). Kept by the tab, not
        # by the window: two tabs can read the same directory independently.
        self._scroll_memory = ScrollMemory()
        # What to put on screen once the next listing is loaded, or ``None``.
        # The navigation counter tells a scheduled apply from an earlier
        # navigation that it is stale: only the latest one may move the view.
        self._pending_scroll: _PendingScroll | None = None
        self._navigation = 0

        # Follow the directory while the tab lives (design/decisions/core/live-refresh.md).
        # The factory is injected by the composition root; ``None`` disables the
        # feature (direct tab tests, a build without a monitor).
        self._watcher_factory = watcher_factory
        self._on_watch_error = on_watch_error
        self._watcher: Watcher | None = None
        self._watch_path: Path | None = None
        self._watch_paths: set[str] = set()
        self._watch_reconcile = False
        self._watch_full = False
        self._watch_lost = False
        self._watch_error_reported = False
        self._refresh_error_reported = False
        # One refresh at a time. Events that arrive while one runs stay in the
        # queue above; ``_refresh_in_flight`` only mirrors the controller.
        self._refresh_in_flight = False
        self._refresh_timer: int | None = None
        self._next_refresh_at = 0.0
        # A hidden tab updates its model but does not render: switching back
        # renders once, with the reading position remembered on deactivation.
        self._active = True
        self._render_pending = False
        self._refresh_anchor: ReadingAnchor | None = None
        self._hidden_anchor: ReadingPosition | None = None
        # A listing item is rebuilt only when its Entry object was replaced.
        # ``apply_refresh`` keeps the old Entry for unchanged paths, so
        # re-rendering a 50k listing reuses almost every item.
        self._items: dict[str, tuple[_EntryStamp, ListingItem]] = {}

        self.model.subscribe(Event.ITEM_BATCH, self._schedule_refresh)
        self.model.subscribe(Event.ORDER_CHANGED, self._schedule_refresh)
        self.model.subscribe(Event.SCAN_STATE, self._on_scan_state)
        self.model.subscribe(Event.COUNTERS_CHANGED, self._changed)
        self.model.subscribe(Event.ERROR, self._changed)

    @property
    def folder_size_enabled(self) -> bool:
        """Whether this tab's directory-size layer is active."""
        return self._folder_size_enabled

    @property
    def title(self) -> str:
        return tab_title(self.path)

    @property
    def icon_name(self) -> str:
        return tab_icon(self.path)

    @property
    def location_label(self) -> str:
        """What the toolbar shows: the URI for the trash, the path otherwise."""
        return location_label(self.path)

    @property
    def can_go_back(self) -> bool:
        return self._history.can_back

    @property
    def can_go_forward(self) -> bool:
        return self._history.can_forward

    @property
    def can_go_up(self) -> bool:
        return not is_trash_location(self.path) and self._history.can_up

    @property
    def history_entries(self) -> tuple[Path, ...]:
        """Visited directories of this tab, in visit order."""
        return self._history.entries

    @property
    def history_index(self) -> int:
        """Position of the current directory in :attr:`history_entries`."""
        return self._history.index

    @property
    def view_settings(self) -> ViewSettings:
        return self._settings

    @property
    def persisted_view_settings(self) -> ViewSettings:
        """What settings.json keeps: the base view, never the temporary one."""
        if self._base_settings is not None:
            return self._base_settings

        return self._settings

    @property
    def is_temporary(self) -> bool:
        return self._base_settings is not None

    @property
    def base_preset_id(self) -> str | None:
        return self._base_preset_id

    @property
    def rule_signature(self) -> tuple[str, str, str] | None:
        return self._rule_signature

    @property
    def view_mode(self) -> ViewMode:
        return self._settings.view_mode

    @property
    def column_widths(self) -> ColumnWidths:
        return self._column_widths

    @property
    def filter(self) -> FilterQuery:
        """This tab's filter input; the window mirrors it into the toolbar."""
        return self._filter

    @property
    def filter_match_count(self) -> int | None:
        """Hits in the last rendered listing, or ``None`` when no filter is set."""
        return self._filter_match_count

    @property
    def selection(self) -> Selection:
        """The selected paths, the range anchor and the current item."""
        return self._selection

    @property
    def selected_paths(self) -> frozenset[str]:
        return self._selection.paths

    def visible_paths(self) -> tuple[str, ...]:
        """Paths of the items the active mode shows, in its reading order."""
        return self._active_view.visible_paths()

    def selected_items(self) -> tuple[ListingItem, ...]:
        """The selected items in the listing's order, for copy and move.

        Paths are the contract: a next operation resolves them against the
        directory at the moment it runs, so an index that moved with a sort or
        a refresh never reaches it. The set can hold objects the listing hides
        (a collapsed group, «Скрытые файлы» off) — they stay selected and stay
        in this list.
        """
        return tuple(self._item(entry) for entry in self.selected_entries())

    def selected_entries(self) -> tuple[Entry, ...]:
        """The selected objects as model entries, in the listing's order.

        Read from every loaded entry, not from what the listing shows: the
        filter, «Скрытые файлы» and a collapsed group hide rows without
        unselecting them. The bottom panel's «Выделение» sorts them on its own.
        """
        selected = self._selection.paths
        if not selected:
            return ()

        return tuple(
            entry for entry in self.model.all_entries() if entry.path in selected
        )

    def deselect(self, path: str) -> bool:
        """Take one object out of the set; returns whether it was in it.

        Used by the «Выделение» list's row menu: the set stays the only state,
        so the listing's outline, the tab label and the list follow at once.
        """
        if self._closed or path not in self._selection.paths:
            return False

        self._set_selection(self._selection.removed(path))
        return True

    def select_all(self) -> bool:
        """Select everything the listing shows; returns whether it changed."""
        if self._closed:
            return False

        selection = self._selection.all_of(self._active_view.visible_paths())
        if selection == self._selection:
            return False

        self._set_selection(selection)
        return True

    def _install_select_all(self) -> None:
        """Bind Ctrl+A to this tab's listing, not to the window.

        The controller sits on the tab's stack, so it is only in the key path
        while the focus is inside the listing; with the focus in the path
        field, the filter or the journal, Ctrl+A keeps selecting that text.
        The capture phase is what makes it work at all: the toolkit's own list
        views claim Ctrl+A for their selection model in their default handler,
        and a capture-phase controller sees the press first.

        A window-wide accelerator would take Ctrl+A from every entry
        (design/decisions/view/listing-selection.md).
        """
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key_pressed)
        self._stack.add_controller(keys)

    def _on_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        """Ctrl+A/C/X/V act on the listing; other keys pass on."""
        if not state & Gdk.ModifierType.CONTROL_MASK:
            return False
        # Ctrl+Shift+<key> is another command, and Alt/Super chords belong to
        # the desktop.
        blocked = (
            Gdk.ModifierType.SHIFT_MASK
            | Gdk.ModifierType.ALT_MASK
            | Gdk.ModifierType.SUPER_MASK
        )
        if state & blocked:
            return False

        if keyval in (Gdk.KEY_a, Gdk.KEY_A):
            self.select_all()
            return True
        if keyval in (Gdk.KEY_c, Gdk.KEY_C) and self._on_copy is not None:
            return self._take_selection(self._on_copy)
        if keyval in (Gdk.KEY_x, Gdk.KEY_X) and self._on_cut is not None:
            return self._take_selection(self._on_cut)
        if keyval in (Gdk.KEY_v, Gdk.KEY_V) and self._on_paste is not None:
            self._on_paste()
            return True

        return False

    def show_cut(self, paths: frozenset[str]) -> None:
        """Dim the cut entries in every mode; a hidden mode paints on its bind."""
        for view in self._views.values():
            view.show_cut(paths)

    def _begin_drag(
        self, item: ListingItem, pressed: frozenset[str] = frozenset()
    ) -> Gdk.ContentProvider | None:
        """A drag started on ``item``: the selection if it is in it, else the item.

        The press that began the gesture already selected an unselected item,
        so the dragged set is the current selection
        (design/decisions/files/context-menu-selection-target.md). ``pressed``
        is the selection as it was when the press landed: a drag from a member
        carries that whole set, and puts it back if something narrowed it
        meanwhile.
        """
        if self._closed or self._dnd is None or is_trash_location(self.path):
            return None

        if pressed and item.path in pressed:
            if pressed != self._selection.paths:
                self._set_selection(Selection(frozenset(pressed), item.path, item.path))
            items = tuple(
                self._item(entry)
                for entry in self.model.all_entries()
                if entry.path in pressed
            )
        else:
            items = self.selected_items() or (item,)

        targets = tuple(
            TransferTarget(Path(target.path), target.name, target.is_dir)
            for target in items
        )
        return self._dnd.begin(self.path, targets)

    def _take_selection(
        self, callback: Callable[[Sequence[ListingItem]], None]
    ) -> bool:
        """Hand the selection to copy or cut; with none, the key passes on."""
        items = self.selected_items()
        if not items:
            return False

        callback(items)
        return True

    def _on_item_pressed(self, press: ItemPress) -> None:
        """Apply a primary press: one item, a toggle or a range from the anchor."""
        if self._closed:
            return

        selection = self._selection
        if press.shift and selection.anchor is not None:
            paths = self._active_view.paths_between(selection.anchor, press.item.path)
            self._set_selection(selection.ranged(paths, press.item.path))
            return

        if press.ctrl:
            self._set_selection(selection.toggled(press.item.path))
            return

        self._set_selection(selection.clicked(press.item.path))

    def _on_blank_pressed(self) -> None:
        """A press on empty space drops the selection."""
        if self._closed:
            return

        self._set_selection(self._selection.cleared())

    def _on_band_selected(self, paths: frozenset[str]) -> None:
        """A rubber band reports what it covers, and that is the selection.

        The drag updates on every pointer move, so the preview and the result
        are the same state; Ctrl+drag starts from the painted set and adds.
        """
        if self._closed:
            return

        self._set_selection(self._selection.banded(paths))

    def _set_selection(self, selection: Selection) -> None:
        """Store the selection and paint it; nothing re-renders."""
        if selection == self._selection:
            return

        self._selection = selection
        self._active_view.show_selection(selection.paths, selection.current)
        self._on_selection(self)

    def set_filter(
        self,
        *,
        text: str | None = None,
        mode: FilterMode | None = None,
        case_sensitive: bool | None = None,
    ) -> bool:
        """Change the query or its mode and re-render; never rescans.

        Returns ``False`` when the snapshot did not change. The mode and case
        flag outlive the text: clearing the field keeps the chosen matching
        for the next query.
        """
        query = self._filter.updated(
            text=text, mode=mode, case_sensitive=case_sensitive
        )
        if query == self._filter:
            return False

        was_active = self._filter.active
        self._filter = query
        self._filter_match_count = None
        if was_active or query.active:
            self._schedule_refresh()
        else:
            self._update_empty_state()
        return True

    def apply_column_widths(self, widths: ColumnWidths) -> None:
        """Adopt the shared table layout; the window owns the stored value."""
        self._column_widths = widths.normalized()
        for view in self._views.values():
            view.apply_column_widths(self._column_widths)

    def hold_reflow(self) -> None:
        """A window panel animation is about to resize this tab's editor."""
        if self._reflow_view is not None:
            return

        self._reflow_view = self._active_view
        self._active_view.hold_reflow()

    def release_reflow(self) -> None:
        """The animation settled: reflow the view that was held, not the new one."""
        view = self._reflow_view
        self._reflow_view = None
        if view is not None:
            view.release_reflow()

    def _on_column_widths_changed(self, widths: ColumnWidths) -> None:
        """A drag in this tab's table: publish it, the window fans it out."""
        self._column_widths = widths.normalized()
        if self._report_column_widths is not None:
            self._report_column_widths(self._column_widths)

    def update_view_settings(self, **changes: object) -> bool:
        """Merge display changes into this tab and apply them in place.

        Returns ``False`` when the snapshot did not change. Never rescans:
        ordering, visibility and the view mode are recomputed from the loaded
        entries.
        """
        settings = self._settings.merged(self._capabilities, **changes)
        return self._apply_view_settings(settings)

    def enter_temporary(
        self,
        settings: ViewSettings,
        *,
        base_preset_id: str | None,
        signature: tuple[str, str, str],
    ) -> None:
        """Freeze the current view as the base and show a bound preset."""
        self._base_settings = self._settings
        self._base_preset_id = base_preset_id
        self._rule_signature = signature
        self._apply_view_settings(settings)

    def update_temporary(
        self,
        settings: ViewSettings,
        *,
        signature: tuple[str, str, str],
    ) -> None:
        """A bound folder replaced its preset: the base stays frozen."""
        self._rule_signature = signature
        self._apply_view_settings(settings)

    def leave_temporary(self) -> None:
        """Drop the temporary layer and restore the frozen base view."""
        base = self._base_settings
        self._base_settings = None
        self._base_preset_id = None
        self._rule_signature = None
        if base is not None:
            self._apply_view_settings(base)

    def _apply_view_settings(self, settings: ViewSettings) -> bool:
        settings = settings.normalized(self._capabilities)
        if settings == self._settings:
            return False

        if settings.view_mode != self._settings.view_mode:
            self._switch_view(settings.view_mode)
        self._settings = settings

        self.model.set_folders_first(settings.folders_first)
        self.model.set_show_hidden(settings.show_hidden)
        self.model.set_order(sort_key=settings.sort_key, reverse=settings.reverse)

        self._active_view.apply(settings)
        self._schedule_refresh()
        return True

    def ensure_loaded(self) -> None:
        if self._closed or self._loaded:
            return
        self._loaded = True
        self._reload()

    def reload(self) -> None:
        if self._closed:
            return
        self._loaded = True
        self._reload()

    def _reload(self) -> None:
        """Open the current path again; a same-path reload keeps the watcher."""
        self._ensure_watcher()
        self._reset_watch_queue()
        self._refresh_in_flight = False
        self._next_refresh_at = 0.0
        self._controller.open(str(self.path))

    def refresh_now(self) -> None:
        """Re-read the whole directory quietly, for the manual refresh action.

        Unlike :meth:`reload` this starts no scan: the listing keeps its rows
        and place. The full ``stat`` pass also picks up size and date changes
        that the monitor did not report (a network filesystem, a missed event,
        a model that went quiet).
        """
        if self._closed or self.model.state is not ScanState.READY:
            return

        self._watch_paths.clear()
        self._watch_reconcile = True
        self._watch_full = True
        self._next_refresh_at = 0.0
        self._schedule_watch_refresh(force=True)

    def set_active(self, active: bool) -> None:
        """Tell the tab whether the window shows it.

        A hidden tab still follows its directory: the model is patched, but the
        render waits for activation. The reading position is captured before
        the tab disappears, so entries added while it was hidden do not move
        the place the user left.
        """
        if self._closed or active == self._active:
            return

        if not active:
            if self.model.state is ScanState.READY:
                self._hidden_anchor = self._active_view.reading_position()
            self._active = False
            return

        self._active = True
        if self._watcher is None and self._watcher_factory is not None:
            # A monitor that could not be created earlier is retried when the
            # tab comes back; the journal already has the first failure.
            self._ensure_watcher()
        if self._render_pending:
            if self._folder_size_order_dirty:
                self._folder_size_order_dirty = False
                if self.model.sort_key is SortKey.SIZE:
                    self.model.reorder()
            self._schedule_refresh()
        if self._loaded and self.model.state is ScanState.READY:
            # The cheap name-level check catches events missed while the tab
            # was hidden, a monitor that went silent, or a directory replaced
            # under the same path.
            self._watch_reconcile = True
            if is_trash_location(self.path):
                self._watch_full = True
            self._schedule_watch_refresh()

    def forget_entries(self, paths: Iterable[str]) -> None:
        """Drop entries a delete removed; the listing keeps its place.

        A full rescan would clear the view and make a large catalog blink, so
        the model is updated from the operation's own result instead.
        """
        if self._closed:
            return
        removed = self.model.remove_paths(paths)
        for entry in removed:
            self._items.pop(entry.path, None)
            self._folder_sizes.pop(entry.path, None)
            self._folder_candidates.pop(entry.path, None)
            self._folder_size_cache.discard(entry.path)

    def note_created(self, path: Path) -> None:
        """Add a just-created entry to the listing without rescanning.

        The watcher would report the new name shortly, but waiting for it
        leaves a created file or folder invisible when the monitor is absent
        (a network filesystem, a missed event). The new entry is inserted from
        the filesystem record, selected when the listing shows it, and the
        watcher's own event later becomes a no-op.
        """
        if self._closed:
            return
        normalized = Path(os.path.normpath(os.fspath(path)))
        if normalized.parent != self.path:
            return
        if self.model.state is not ScanState.READY:
            self._watch_reconcile = True
            self._watch_full = True
            self._schedule_watch_refresh()
            return
        try:
            info = os.lstat(normalized)
        except OSError:
            return

        if stat.S_ISDIR(info.st_mode):
            kind = Kind.DIR
        elif stat.S_ISLNK(info.st_mode):
            kind = Kind.SYMLINK
        elif stat.S_ISREG(info.st_mode):
            kind = Kind.FILE
        else:
            kind = Kind.OTHER
        entry = Entry(
            name=normalized.name,
            path=str(normalized),
            kind=kind,
            size=info.st_size,
            mtime=info.st_mtime,
            mode=info.st_mode,
        )
        changed = self.model.apply_refresh(self.model.generation, updated=(entry,))
        if not changed:
            return

        self._items.pop(entry.path, None)
        if entry.is_dir:
            self._folder_candidates[entry.path] = entry
            self._queue_folder_size(entry.path)
        visible = any(item.path == entry.path for item in self._filtered_entries())
        if self._active and visible:
            self._set_selection(self._selection.clicked(entry.path))
            GLib.idle_add(self._reveal_created, entry.path)
        self._schedule_refresh()

    def _reveal_created(self, path: str) -> bool:
        if self._closed or not self._active:
            return False
        self._active_view.restore_reading_position(ReadingPosition(path))
        return False

    def rename_entry(self, old_name: str, new_name: str) -> bool:
        """Show a renamed child under its new name without a rescan.

        Renaming inside the directory changes one row: re-reading the whole
        listing would blank a large catalog and fill it again for a name. The
        new entry is built from the old one, because a rename moves the name
        and leaves the metadata alone, so the watcher's own event for the same
        change carries the same record and is ignored instead of doubling the
        row (design/decisions/files/rename.md).
        """
        if self._closed or self.model.state is not ScanState.READY:
            return False

        old_path = os.fspath(self.path / old_name)
        new_path = os.fspath(self.path / new_name)
        entry = next(
            (entry for entry in self.model.all_entries() if entry.path == old_path),
            None,
        )
        if entry is None:
            return False

        renamed = Entry(
            new_name,
            new_path,
            entry.kind,
            entry.size,
            entry.mtime,
            entry.mode,
            entry.origin,
        )
        self._items.pop(old_path, None)
        self._items.pop(new_path, None)
        if entry.is_dir:
            self._folder_sizes.pop(old_path, None)
            self._folder_sizes.pop(new_path, None)
            self._folder_candidates.pop(old_path, None)
            self._folder_candidates[new_path] = renamed
            self._folder_size_cache.discard(old_path)
            self._folder_size_cache.discard(new_path)
            self._queue_folder_size(new_path)
        self.model.apply_refresh(
            self.model.generation,
            removed=(old_path,),
            updated=(renamed,),
        )
        self._set_selection(self._selection.rewritten(old_path, new_path))
        self._schedule_refresh()
        return True

    def retarget(self, old: Path, new: Path) -> bool:
        """Follow a renamed directory: the tab now shows ``new``.

        The directory is the same one under a new path, so its trail and its
        selection move with it; only the path and the monitor change. The
        listing is read again — the watcher watched the old path — and the
        reading position is applied to the reloaded rows, which are the same
        records. A tab outside the renamed directory still rewrites its own
        history: it may remember the old path from an earlier visit
        (design/decisions/files/rename.md).
        """
        if self._closed or old == new:
            return False

        self._history.rewrite_prefix(old, new)
        moved = rebase_path(self.path, old, new)
        if moved is None or moved == self.path:
            return False

        position = (
            self._active_view.reading_position()
            if self._active and self.model.state is ScanState.READY
            else None
        )
        self._set_selection(self._selection.rewritten(os.fspath(old), os.fspath(new)))
        self.path = moved
        if self._on_retarget is not None:
            self._on_retarget(self)
        self._navigation += 1
        self._pending_scroll = _PendingScroll(
            self.path, position, None, self._navigation
        )
        self.reload()
        self._on_navigate(self)
        return True

    def navigate(self, path: Path) -> bool:
        """Record ``path`` in the tab history and open it; False if unchanged."""
        if self._closed or path == self.path:
            return False
        self._history.visit(path)
        self._load(path)
        return True

    def go_back(self) -> bool:
        return self._go(self._history.back())

    def go_forward(self) -> bool:
        return self._go(self._history.forward())

    def go_up(self) -> bool:
        # The property is the single definition of "up is available"; the
        # action still checks it because a disabled button does not stop a
        # direct call.
        if not self.can_go_up:
            return False
        return self._go(self._history.up())

    def go_to_history(self, index: int) -> bool:
        """Jump to a visited directory, keeping the forward branch."""
        if self._closed:
            return False
        target = self._history.jump(index)
        if target is None:
            return False
        self._load(target)
        return True

    def close(self) -> None:
        self._closed = True
        self._active_view.cancel_scroll_restore()
        self._popdown_item_menu()
        self._stop_watcher()
        self._cancel_refresh_timer()
        self._cancel_folder_size_timer()
        self._folder_size_service.close()
        self._reset_watch_queue()
        self._items.clear()
        self._controller.close()

    def _switch_view(self, mode: ViewMode) -> None:
        """Show ``mode``'s widget: clear the outgoing view, reset the new one."""
        self._popdown_item_menu()
        self._active_view.render(())
        self._active_view = self._views[mode]
        self._stack.set_visible_child_name(mode.value)
        self._active_view.reset_scroll()
        self._update_empty_state()

    def _create_empty_state(self) -> Gtk.Box:
        """The explanation shown when an active query matches nothing."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(4))
        box.add_css_class("volna-filter-empty")
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)

        title = Gtk.Label(label=_("Нет совпадений"))
        title.add_css_class("volna-filter-empty-title")
        box.append(title)

        hint = Gtk.Label(label=_("Попробуйте изменить запрос или режим фильтра"))
        hint.add_css_class("volna-filter-empty-hint")
        box.append(hint)

        return box

    def _update_empty_state(self) -> None:
        show = (
            self._filter.active
            and self._filter_match_count == 0
            and self.model.state is ScanState.READY
        )
        current = self._stack.get_visible_child_name()
        if show:
            if current != _EMPTY_STATE_PAGE:
                self._stack.set_visible_child_name(_EMPTY_STATE_PAGE)
        elif current == _EMPTY_STATE_PAGE:
            self._stack.set_visible_child_name(self._settings.view_mode.value)

    def _go(self, target: Path | None) -> bool:
        """Open a history target; False when that direction is unavailable."""
        if self._closed or target is None:
            return False
        self._load(target)
        return True

    def _load(self, path: Path) -> None:
        self._popdown_item_menu()
        source = self.path
        self._remember_reading_position()
        self.path = path
        if self._on_enter is not None:
            self._on_enter(self)
        # The filter belongs to the listing just left: a query typed for one
        # directory would hide most of the next one without an explanation.
        # The chosen mode and case flag stay, ready for the next query.
        self._filter = self._filter.updated(text="")
        self._filter_match_count = None
        # Collapsed groups belong to the listing just left (D11).
        self._collapsed_groups.clear()
        # So does the outline: the next directory decides its own groups.
        self._outline = ()
        # So does the selection: a path of the previous directory means nothing
        # here, and a delete must never inherit it.
        self._set_selection(Selection())
        # The item cache and the pending refresh describe the listing just
        # left; the new one gets its own entries and its own failures.
        self._items.clear()
        self._refresh_anchor = None
        self._hidden_anchor = None
        self._render_pending = False
        self._watch_error_reported = False
        self._refresh_error_reported = False
        self._update_empty_state()
        self.reload()
        self._active_view.reset_scroll()
        # The reading position wins when the directory was visited. An ascent —
        # any transition whose target is a strict ancestor of the directory
        # being left, whatever control caused it — also asks for the folder on
        # the way back (issue #96): it is revealed and selected. A descent or a
        # sideways jump keeps the exact place and clears the selection.
        self._navigation += 1
        child = child_on_path(path, source)
        self._pending_scroll = _PendingScroll(
            path,
            self._scroll_memory.position(path),
            None if child is None else str(child),
            self._navigation,
        )
        self._on_navigate(self)

    def _remember_reading_position(self) -> None:
        """Store where this tab is in the listing it is about to leave."""
        if self._closed or self.model.state is not ScanState.READY:
            return

        self._scroll_memory.remember(self.path, self._active_view.reading_position())

    def _apply_pending_scroll(self) -> bool:
        """Put the remembered position, or the folder just left, on screen."""
        pending = self._pending_scroll
        if pending is None:
            return False

        if self._closed:
            self._pending_scroll = None
            return False

        if pending.navigation != self._navigation or pending.path != self.path:
            # A later navigation owns the view now; its own apply is scheduled.
            return False

        if self.model.state is not ScanState.READY:
            # The scan is still on its way; its READY schedules the apply
            # again, so the pending target must survive this stale idle.
            return False

        self._pending_scroll = None
        restored = pending.position is not None and (
            self._active_view.restore_reading_position(
                pending.position, also_visible=pending.came_from
            )
        )
        if not restored and pending.came_from is not None:
            self._active_view.restore_reading_position(
                ReadingPosition(pending.came_from)
            )
        # An ascent leaves a folder behind; it is the child of the new path on
        # the way back to the old one. Select it so the ascent lands on a target
        # for the menu and the operations, not just a scrolled-to row (issue
        # #96). The folder must be one the listing shows: a folder deleted
        # between leaving it and arriving at the parent, or hidden by «Скрытые
        # файлы», is not chosen — an invisible path must never become the target
        # of an operation.
        if pending.came_from is not None and self._is_listed(pending.came_from):
            self._set_selection(self._selection.clicked(pending.came_from))

        return False

    def _is_listed(self, path: str) -> bool:
        """Whether ``path`` is an entry the listing shows right now.

        The pending scroll applies after the listing is READY, so this guards
        the ascent selection against a folder that left the directory or is
        hidden by the current display settings (issue #96).
        """
        return any(entry.path == path for entry in self.model.entries())

    def _on_item_activated(self, item: ListingItem) -> None:
        if self._closed:
            return

        # The trash listing is read-only: a deleted item must not be opened or
        # executed from here. Restoring it is the explicit action.
        if is_trash_location(self.path):
            return

        path = Path(item.path)
        # An item from the previous listing must not act on the new directory.
        if path.parent != self.path:
            return

        # A symlink to a directory is a directory for the user, even though the
        # dirent kind says ``symlink``.
        if item.is_dir or path.is_dir():
            self.navigate(path)
            return

        self._on_file_activated(path, self.path)

    def _context_targets(self, item: ListingItem) -> tuple[ListingItem, ...]:
        """What the row menu acts on: the selection, only from a selected row.

        The row under the pointer is selected first when it is outside the
        set, so the target is always the visible selection: a row inside the
        set keeps the whole selection in listing order, hidden paths included
        (design/decisions/files/context-menu-selection-target.md).
        """
        if item.path not in self._selection.paths:
            return ()

        return self.selected_items()

    def _on_item_context(
        self,
        item: ListingItem,
        x: float,
        y: float,
        shift: bool = False,
    ) -> bool:
        """The row menu: restore, open/run, bookmark, recalculate and delete.

        Shift on the right click turns the recoverable delete into the
        irreversible one, so the menu names the consequence before it is
        chosen (design/decisions/files/context-menu-delete.md). Every item
        serves the whole selection; a right click outside the set first makes
        the clicked row the explicit single selection, and an item that cannot
        serve all targets is not shown
        (design/decisions/files/context-menu-selection-target.md).
        """
        if self._closed:
            return False

        trash = is_trash_location(self.path)
        if not trash and Path(item.path).parent != self.path:
            return False

        if not any(entry.path == item.path for entry in self.model.all_entries()):
            return False

        if item.path not in self._selection.paths:
            self._set_selection(self._selection.clicked(item.path))

        targets = self._context_targets(item)
        if not targets:
            self._popdown_item_menu()
            return False

        if trash:
            popover = self._item_menu(x, y)
            restore = self._menu_button(_("Восстановить"))
            restore.connect(
                "clicked", lambda _button: self._restore_items(targets, popover)
            )
            self._fill_item_menu(popover, restore)
            return True

        # An item from the previous listing must not act on the new directory.
        if any(Path(target.path).parent != self.path for target in targets):
            return False

        popover = self._item_menu(x, y)
        buttons = [
            button
            for button in (
                self._open_button(targets, popover),
                self._transfer_button(_("Копировать"), self._on_copy, targets, popover),
                self._transfer_button(_("Вырезать"), self._on_cut, targets, popover),
                self._transfer_button(
                    _("Копировать имя") if len(targets) == 1 else _("Копировать имена"),
                    self._on_copy_name,
                    targets,
                    popover,
                ),
                self._bookmark_button(targets, popover),
                self._recalculate_sizes_button(targets, popover),
                self._rename_button(targets, popover),
                self._delete_button(targets, shift, popover),
            )
            if button is not None
        ]
        self._fill_item_menu(popover, *buttons)
        return True

    def _on_empty_context(self, x: float, y: float) -> bool:
        """The listing's empty area: create a file or a folder here.

        A right click on an item acts on the selection when the clicked row is
        in it; creating is an action of the directory itself, so it lives on
        the empty space and in the main menu
        (design/decisions/files/create-entries.md).
        """
        if self._closed or self._on_create is None:
            return False
        if is_trash_location(self.path) or self.model.state is not ScanState.READY:
            return False

        popover = self._item_menu(x, y)
        buttons = (
            self._create_button(_("Создать файл"), False, popover),
            self._create_button(_("Создать папку"), True, popover),
            self._paste_button(popover),
        )
        self._fill_item_menu(popover, *(b for b in buttons if b is not None))
        return True

    def _paste_button(self, popover: Gtk.Popover) -> Gtk.Button | None:
        """«Вставить» into this directory, when the window handles pastes."""
        callback = self._on_paste
        if callback is None:
            return None

        def paste(_button: Gtk.Button) -> None:
            popover.popdown()
            callback()

        button = self._menu_button(_("Вставить"))
        button.connect("clicked", paste)
        return button

    def _create_button(
        self,
        text: str,
        is_dir: bool,
        popover: Gtk.Popover,
    ) -> Gtk.Button:
        button = self._menu_button(text)
        button.connect(
            "clicked",
            lambda _button: self._run_menu_action(
                popover, partial(self._create_in_listing, is_dir)
            ),
        )
        return button

    def _create_in_listing(self, is_dir: bool) -> None:
        if self._closed or self._on_create is None:
            return
        if is_trash_location(self.path):
            return
        self._on_create(self.path, is_dir)

    def _open_button(
        self, targets: Sequence[ListingItem], popover: Gtk.Popover
    ) -> Gtk.Button | None:
        """«Открыть»/«Запустить», or ``None`` when it cannot serve every target.

        One object opens as before: a directory in this tab, a file in its
        application, an executable is launched. Several objects open only when
        every one is a file — each goes to its application, or is launched when
        every one is executable. A set that includes a directory has no single
        «Открыть»: one tab cannot open several directories at once, and a mixed
        set would open only part of it.
        """
        action: Callable[[], None]
        if len(targets) == 1:
            target = targets[0]
            label = (
                _("Запустить")
                if target.is_executable and not target.is_dir
                else _("Открыть")
            )
            action = partial(self._on_item_activated, target)
        elif all(not target.is_dir for target in targets):
            label = (
                _("Запустить")
                if all(target.is_executable for target in targets)
                else _("Открыть")
            )
            action = partial(self._open_files, targets)
        else:
            return None

        button = self._menu_button(label)
        button.connect(
            "clicked", lambda _button: self._run_menu_action(popover, action)
        )
        return button

    def _bookmark_button(
        self, targets: Sequence[ListingItem], popover: Gtk.Popover
    ) -> Gtk.Button | None:
        """The directories' bookmark action, or ``None`` when not all are folders.

        A file cannot be bookmarked, so a set with a file shows no bookmark
        item. When every directory is already kept, the item removes them all;
        otherwise it adds the missing ones and leaves the kept ones in place.
        """
        if self._on_bookmark_toggle is None or any(
            not target.is_dir for target in targets
        ):
            return None

        marked = [self._is_bookmarked(Path(target.path)) for target in targets]
        if all(marked):
            label = _("Удалить из закладок")
            paths = [Path(target.path) for target in targets]
        else:
            label = _("Добавить в закладки")
            paths = [
                Path(target.path)
                for target, kept in zip(targets, marked, strict=True)
                if not kept
            ]

        button = self._menu_button(label)
        button.connect(
            "clicked", lambda _button: self._toggle_bookmarks(paths, popover)
        )
        return button

    def _recalculate_sizes_button(
        self,
        targets: Sequence[ListingItem],
        popover: Gtk.Popover,
    ) -> Gtk.Button | None:
        """«Пересчитать размер», only for a set made of directories.

        The click bypasses the session cache: it exists precisely for the case
        where the user knows the cached value is stale. A mixed set has no
        single meaning (files have no recursive size), so the item is hidden.
        """
        if not targets or any(not target.is_dir for target in targets):
            return None

        label = (
            _("Пересчитать размер") if len(targets) == 1 else _("Пересчитать размеры")
        )
        button = self._menu_button(label)
        button.connect(
            "clicked",
            lambda _button: self._run_menu_action(
                popover,
                partial(self._recalculate_sizes, targets),
            ),
        )
        return button

    def _recalculate_sizes(self, targets: Sequence[ListingItem]) -> None:
        if (
            self._closed
            or self.model.state is not ScanState.READY
            or is_trash_location(self.path)
        ):
            return

        paths: list[str] = []
        for target in targets:
            path = Path(target.path)
            if path.parent != self.path:
                continue
            if target.path not in self._folder_candidates:
                continue
            self._folder_size_cache.discard(target.path)
            paths.append(target.path)

        if paths:
            self._folder_size_service.add(self.model.generation, paths)

    def _transfer_button(
        self,
        text: str,
        callback: Callable[[Sequence[ListingItem]], None] | None,
        targets: Sequence[ListingItem],
        popover: Gtk.Popover,
    ) -> Gtk.Button | None:
        """«Копировать» / «Вырезать»: put the menu's targets in the clipboard."""
        if callback is None:
            return None

        def take(_button: Gtk.Button) -> None:
            popover.popdown()
            callback(targets)

        button = self._menu_button(text)
        button.connect("clicked", take)
        return button

    def _delete_button(
        self,
        targets: Sequence[ListingItem],
        permanent: bool,
        popover: Gtk.Popover,
    ) -> Gtk.Button:
        """Deleting applies to every object; a set goes as one confirmation."""
        button = self._menu_button(
            _("Удалить безвозвратно") if permanent else _("Удалить")
        )
        button.connect(
            "clicked",
            lambda _button: self._delete_targets(targets, permanent, popover),
        )
        return button

    def _rename_button(
        self,
        targets: Sequence[ListingItem],
        popover: Gtk.Popover,
    ) -> Gtk.Button | None:
        """«Переименовать…», only where it names exactly one object.

        The rename window remembers its target when it opens, so it cannot
        serve a set: a right click on a row that belongs to a multi-item
        selection shows the other actions and no rename
        (design/decisions/files/rename.md).
        """
        if self._on_rename is None or len(targets) != 1:
            return None

        button = self._menu_button(_("Переименовать…"))
        button.connect(
            "clicked", lambda _button: self._rename_target(targets[0], popover)
        )
        return button

    def _rename_target(self, item: ListingItem, popover: Gtk.Popover) -> None:
        popover.popdown()
        if self._on_rename is not None:
            self._on_rename(self, item)

    def _item_menu(self, x: float, y: float) -> Gtk.Popover:
        """The tab's menu, anchored at the clicked point."""
        self._popdown_item_menu()
        popover = self._menu_shell
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)
        self._context_popover = popover
        return popover

    def _create_menu_shell(self) -> Gtk.Popover:
        """Create the menu once and parent it to the tab, not to a view.

        A view is swapped when the mode changes; the stack is stable for the
        whole tab. Its single child fills it, so a click position relative to
        the active view is also a position relative to the stack.
        """
        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)
        dismiss_on_outside_click(popover)
        popover.set_parent(self._stack)
        popover.connect("closed", self._on_item_menu_closed)
        return popover

    def _fill_item_menu(self, popover: Gtk.Popover, *buttons: Gtk.Button) -> None:
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        menu.add_css_class("volna-menu-box")
        for index, button in enumerate(buttons):
            if index:
                menu.append(self._menu_separator())
            menu.append(button)
        popover.set_child(menu)
        popover.popup()

    def _menu_button(self, text: str) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        label = Gtk.Label(label=text, xalign=0.0)
        label.set_hexpand(True)
        label.add_css_class("volna-menu-label")
        button.set_child(label)
        return button

    def _menu_separator(self) -> Gtk.Box:
        separator = Gtk.Box()
        separator.add_css_class("volna-menu-sep")
        separator.set_size_request(-1, 1)
        return separator

    def _run_menu_action(
        self, popover: Gtk.Popover, action: Callable[[], None]
    ) -> None:
        popover.popdown()
        action()

    def _open_files(self, targets: Sequence[ListingItem]) -> None:
        """Open or launch every file of the set, one after another."""
        for target in targets:
            self._on_file_activated(Path(target.path), self.path)

    def _delete_targets(
        self,
        targets: Sequence[ListingItem],
        permanent: bool,
        popover: Gtk.Popover,
    ) -> None:
        popover.popdown()
        self._on_delete(targets, permanent)

    def _toggle_bookmarks(self, paths: Sequence[Path], popover: Gtk.Popover) -> None:
        popover.popdown()
        if self._on_bookmark_toggle is None:
            return
        for path in paths:
            self._on_bookmark_toggle(path)

    def _restore_items(
        self, targets: Sequence[ListingItem], popover: Gtk.Popover
    ) -> None:
        popover.popdown()
        self._on_restore(targets)

    def _on_item_menu_closed(self, popover: Gtk.Popover | None) -> None:
        if popover is None:
            return

        # A hidden popover stays parented for the tab's lifetime; leaving the
        # last point set makes GTK position it against a parent that may be
        # resized (the side panel animates its width) long after the menu.
        popover.set_pointing_to(None)
        if popover is self._context_popover:
            self._context_popover = None

    def _popdown_item_menu(self) -> None:
        popover = self._context_popover
        if popover is None:
            return
        self._context_popover = None
        popover.popdown()

    def _on_scan_state(self, state: ScanState, _generation: int) -> None:
        if self._closed:
            return
        if state is not ScanState.READY:
            # The old hit count describes the listing being replaced.
            self._filter_match_count = None
        if state is ScanState.SCANNING:
            # A real scan replaces the entries, so the old item cache and any
            # pending refresh anchor describe a listing that is gone. The
            # previous listing's folder sizes are gone with it.
            self._reset_folder_sizes()
            self._items.clear()
            self._refresh_anchor = None
            self._render_pending = False
            self._active_view.render(())
            # The listing being replaced owned the outline too.
            self._outline = ()
            self._update_empty_state()
        elif state is ScanState.READY:
            # The refresh is an idle scheduled by the last batch, so this runs
            # after the view has painted the listing and can find its rows.
            GLib.idle_add(self._apply_pending_scroll)
            if self._folder_size_enabled:
                self._start_folder_sizes()
            # Events that arrived during the scan are still queued; the scan
            # already read the directory, but the patch resolves what changed
            # between the scan and now and is cheap when it is a no-op.
            self._schedule_watch_refresh()
        elif state is ScanState.ERROR:
            self._pending_scroll = None
            self._folder_size_service.cancel()
            self._reset_watch_queue()
        self._on_change(self)

    def _changed(self, *_args: object) -> None:
        if self._closed:
            return
        self._on_change(self)

    def _schedule_refresh(self, *_args: object) -> None:
        if self._closed:
            return
        if not self._active:
            # The model is current; the view waits for activation and renders
            # once with the anchor captured when the tab was hidden.
            self._render_pending = True
            return
        if self._refresh_scheduled:
            return
        self._refresh_scheduled = True
        GLib.idle_add(self._refresh)

    def _refresh(self) -> bool:
        self._refresh_scheduled = False
        if self._closed:
            return False
        anchor = self._refresh_anchor
        self._refresh_anchor = None
        sections = self._sections()
        # The outline is a property of this render, like the sections and the
        # filter count: built from them so the popover cannot drift (design/
        # group-outline.md §2), and handed to the window below.
        self._outline = self._outline_of(sections)
        pruned = self._retain_selection()
        self._active_view.render(sections)
        self._active_view.show_selection(self._selection.paths, self._selection.current)
        self._update_empty_state()
        # The filter count is a property of this render; the window owns the
        # label, so it gets a notification that does not re-run the status bar.
        self._on_filter(self)
        if pruned:
            # The render dropped paths the listing no longer shows; whoever
            # mirrors the selection (the bottom «Выделение» tab) must hear it.
            self._on_selection(self)
        self._render_pending = False
        if anchor is not None and self._active:
            self._active_view.restore_reading_anchor(anchor)
        return False

    # -- following the directory -------------------------------------------

    def _ensure_watcher(self) -> None:
        """Attach the watcher for the current path, reusing a same-path one."""
        factory = self._watcher_factory
        if factory is None:
            return
        if self._watcher is not None and self._watch_path == self.path:
            return

        self._stop_watcher()
        try:
            watcher = factory(self.path, self._trash_uri, self._on_watch_batch)
        except Exception as exc:  # noqa: BLE001 — an optional feature degrades
            _LOG.warning("cannot watch %s: %s", self.location_label, exc)
            self._report_watch_error(
                _("Не удалось следить за каталогом: %(path)s")
                % {"path": self.location_label},
                str(exc),
            )
            return

        self._watcher = watcher
        self._watch_path = self.path

    def _stop_watcher(self) -> None:
        watcher = self._watcher
        self._watcher = None
        self._watch_path = None
        if watcher is not None:
            watcher.cancel()

    def _on_watch_batch(self, batch: WatchBatch) -> None:
        if self._closed:
            return
        if batch.lost:
            self._watch_lost = True
            self._watch_reconcile = True
            self._watch_full = True
            self._watch_paths.clear()
        else:
            if batch.reconcile:
                self._watch_reconcile = True
            self._watch_paths.update(batch.paths)

        if is_trash_location(self.path):
            # Trash entries are URIs enumerated by GIO; a targeted lstat cannot
            # read them, so every event becomes a full enumeration.
            self._watch_reconcile = True
            self._watch_full = True

        if self.model.state is ScanState.READY:
            self._schedule_watch_refresh()

    def _schedule_watch_refresh(self, *, force: bool = False) -> None:
        """Start a refresh now, after the rate limit, or leave it queued."""
        if self._closed or self.model.state is not ScanState.READY:
            return
        if self._refresh_in_flight:
            # The result handler schedules what arrived meanwhile.
            return
        if not (self._watch_paths or self._watch_reconcile or self._watch_lost):
            return

        if not force:
            remaining = self._next_refresh_at - time.monotonic()
            if remaining > 0:
                if self._refresh_timer is None:
                    self._refresh_timer = GLib.timeout_add(
                        max(1, int(remaining * 1000) + 1),
                        self._on_refresh_timer,
                    )
                return

        self._cancel_refresh_timer()
        self._start_watch_refresh()

    def _on_refresh_timer(self) -> bool:
        self._refresh_timer = None
        self._schedule_watch_refresh()
        return False

    def _cancel_refresh_timer(self) -> None:
        if self._refresh_timer is not None:
            GLib.source_remove(self._refresh_timer)
            self._refresh_timer = None

    def _start_watch_refresh(self) -> None:
        paths = frozenset(self._watch_paths)
        reconcile = self._watch_reconcile or self._watch_lost
        full = self._watch_full or self._watch_lost
        self._watch_paths.clear()
        self._watch_reconcile = False
        self._watch_full = False

        started = self._controller.request_refresh(
            self.model.generation,
            paths=paths,
            reconcile=reconcile,
            full=full,
            on_result=self._on_refresh_result,
            on_error=self._on_refresh_error,
        )
        if started:
            self._refresh_in_flight = True
            self._restart_folder_sizes_after_refresh = full
            return

        # The controller is busy with this generation (the in-flight flag
        # should have caught that) or the listing changed under us. Put the
        # work back and retry after the minimum interval rather than spinning.
        self._watch_paths.update(paths)
        self._watch_reconcile = self._watch_reconcile or reconcile
        self._watch_full = self._watch_full or full
        self._next_refresh_at = time.monotonic() + REFRESH_INTERVAL_MS / 1000
        self._schedule_watch_refresh()

    def _on_refresh_result(self, result: RefreshResult) -> None:
        self._refresh_in_flight = False
        self._next_refresh_at = time.monotonic() + REFRESH_INTERVAL_MS / 1000
        if self._closed:
            return
        if (
            result.generation != self.model.generation
            or self.model.state is not ScanState.READY
        ):
            self._schedule_watch_refresh()
            return

        anchor = self._capture_anchor()
        previous = {entry.path: entry for entry in self.model.all_entries()}
        changed = self.model.apply_refresh(
            result.generation,
            removed=result.removed,
            updated=result.updated,
        )
        self._apply_folder_size_refresh(
            removed=result.removed,
            updated=result.updated,
            previous=previous,
        )
        if changed:
            for path in result.removed:
                self._items.pop(path, None)
            if self._pending_scroll is None:
                self._refresh_anchor = anchor

        if self._restart_folder_sizes_after_refresh:
            self._restart_folder_sizes_after_refresh = False
            self._restart_folder_sizes()

        if self._watch_lost:
            # The directory is back: the old monitor watched the inode that
            # disappeared, so it must be re-attached to the path.
            self._watch_lost = False
            self._stop_watcher()
            self._ensure_watcher()

        self._schedule_watch_refresh()

    def _on_refresh_error(self, error: BaseException) -> None:
        self._refresh_in_flight = False
        self._next_refresh_at = time.monotonic() + REFRESH_INTERVAL_MS / 1000
        self._restart_folder_sizes_after_refresh = False
        if self._closed:
            return
        self._report_refresh_error(
            _("Не удалось обновить каталог: %(path)s") % {"path": self.location_label},
            str(error),
        )
        if self._watch_lost:
            self._watch_lost = False
            self._stop_watcher()
            self._reset_watch_queue()
            return
        self._schedule_watch_refresh()

    # -- folder sizes ------------------------------------------------------

    def apply_folder_size_settings(self, *, enabled: bool, depth: int) -> None:
        """Apply the window's enable/depth choice to this tab immediately."""
        if enabled == self._folder_size_enabled and depth == self._folder_size_depth:
            return

        self._folder_size_enabled = enabled
        self._folder_size_depth = depth
        self._folder_size_service.set_depth(depth)
        self._reset_folder_sizes()
        self._folder_size_order_dirty = True
        if enabled and self.model.state is ScanState.READY:
            self._start_folder_sizes()
        self._schedule_folder_size_refresh()

    def _set_entry_folder_size(
        self,
        entry: Entry,
        size: int | None,
        approximate: bool,
    ) -> bool:
        """Store the measured value on the entry when it actually changed."""
        if size is None:
            approximate = False
        if entry.folder_size == size and entry.folder_size_approximate == approximate:
            return False

        entry.folder_size = size
        entry.folder_size_approximate = approximate
        if entry.path in self._selection.paths:
            self._folder_size_selection_dirty = True
        return True

    def _start_folder_sizes(self, *, force: bool = False) -> None:
        """Use valid cached sizes and measure the rest; ``force`` ignores cache."""
        if not self._folder_size_enabled or is_trash_location(self.path):
            return
        directories = [entry for entry in self.model.all_entries() if entry.is_dir]
        self._folder_candidates = {entry.path: entry for entry in directories}
        pending: list[str] = []
        changed = False
        for entry in directories:
            cached = (
                None
                if force
                else self._folder_size_cache.get(
                    entry.path,
                    mtime=entry.mtime,
                    depth=self._folder_size_depth,
                )
            )
            if cached is None:
                if self._set_entry_folder_size(entry, None, False):
                    self._folder_size_order_dirty = True
                    changed = True
                pending.append(entry.path)
                continue
            if self._folder_sizes.get(entry.path) != cached:
                self._folder_sizes[entry.path] = cached
                changed = True
            if self._set_entry_folder_size(entry, cached.size, cached.approximate):
                self._folder_size_order_dirty = True
                changed = True

        self._folder_size_service.start(
            self.model.generation,
            pending,
            self._on_folder_sizes,
        )
        if changed:
            self._schedule_folder_size_refresh()

    def _restart_folder_sizes(self) -> None:
        """Re-measure the current folders, keeping their old values meanwhile."""
        if self._closed or self.model.state is not ScanState.READY:
            return
        self._start_folder_sizes(force=True)

    def _queue_folder_size(self, path: str) -> None:
        """Measure one new/changed folder without restarting the whole listing."""
        if (
            not self._folder_size_enabled
            or self._closed
            or self.model.state is not ScanState.READY
        ):
            return
        if is_trash_location(self.path):
            return
        self._folder_size_service.add(self.model.generation, [path])

    def _reset_folder_sizes(self) -> None:
        self._cancel_folder_size_timer()
        self._folder_size_service.cancel()
        self._folder_sizes.clear()
        self._folder_candidates.clear()
        for entry in self.model.all_entries():
            if entry.is_dir:
                self._set_entry_folder_size(entry, None, False)
        self._folder_size_order_dirty = False
        self._restart_folder_sizes_after_refresh = False

    def _on_folder_sizes(
        self,
        generation: int,
        results: tuple[FolderSize, ...],
    ) -> None:
        if (
            not self._folder_size_enabled
            or self._closed
            or generation != self.model.generation
            or self.model.state is not ScanState.READY
        ):
            return

        changed = False
        for result in results:
            entry = self._folder_candidates.get(result.path)
            if entry is None:
                continue
            self._folder_size_cache.put(
                result,
                mtime=entry.mtime,
                depth=self._folder_size_depth,
            )
            if self._set_entry_folder_size(entry, result.size, result.approximate):
                self._folder_size_order_dirty = True
                changed = True
            if self._folder_sizes.get(result.path) == result:
                continue
            self._folder_sizes[result.path] = result
            changed = True

        if changed:
            self._schedule_folder_size_refresh()

    def _schedule_folder_size_refresh(self) -> None:
        if self._closed:
            return
        if not self._active:
            self._render_pending = True
            return
        if self._folder_size_timer is not None:
            return
        self._folder_size_timer = GLib.timeout_add(
            FOLDER_SIZE_REFRESH_MS,
            self._on_folder_size_timer,
        )

    def _on_folder_size_timer(self) -> bool:
        self._folder_size_timer = None
        if self._closed:
            return False
        if self._refresh_anchor is None:
            self._refresh_anchor = self._capture_anchor()
        if self._folder_size_order_dirty:
            self._folder_size_order_dirty = False
            if self.model.sort_key is SortKey.SIZE:
                self.model.reorder()
        if self._folder_size_selection_dirty:
            self._folder_size_selection_dirty = False
            self._on_selection(self)
        self._schedule_refresh()
        return False

    def _cancel_folder_size_timer(self) -> None:
        if self._folder_size_timer is not None:
            GLib.source_remove(self._folder_size_timer)
            self._folder_size_timer = None

    def _apply_folder_size_refresh(
        self,
        *,
        removed: Iterable[str],
        updated: Iterable[Entry],
        previous: dict[str, Entry],
    ) -> None:
        """Keep measured sizes consistent with a live or manual refresh."""
        if not self._folder_size_enabled:
            return

        changed = False
        for path in removed:
            self._folder_candidates.pop(path, None)
            self._folder_size_cache.discard(path)
            if self._folder_sizes.pop(path, None) is not None:
                changed = True

        queue: list[str] = []
        for entry in updated:
            if not entry.is_dir:
                self._folder_candidates.pop(entry.path, None)
                self._folder_size_cache.discard(entry.path)
                if self._folder_sizes.pop(entry.path, None) is not None:
                    changed = True
                continue

            self._folder_candidates[entry.path] = entry
            old = previous.get(entry.path)
            if old is not None and old.is_dir and old.mtime == entry.mtime:
                # The model keeps the previous object when its metadata is
                # equal; the candidate must point at that object, not at the
                # refreshed copy that was not inserted into the listing.
                self._folder_candidates[entry.path] = old
                measured = self._folder_sizes.get(entry.path)
                if measured is not None and self._set_entry_folder_size(
                    old, measured.size, measured.approximate
                ):
                    self._folder_size_order_dirty = True
                    changed = True
                continue

            if self._folder_sizes.pop(entry.path, None) is not None:
                changed = True
            cached = self._folder_size_cache.get(
                entry.path,
                mtime=entry.mtime,
                depth=self._folder_size_depth,
            )
            if cached is not None:
                self._folder_sizes[entry.path] = cached
                if self._set_entry_folder_size(entry, cached.size, cached.approximate):
                    self._folder_size_order_dirty = True
                changed = True
                continue
            if self._set_entry_folder_size(entry, None, False):
                self._folder_size_order_dirty = True
                changed = True
            queue.append(entry.path)

        if queue:
            self._folder_size_service.add(self.model.generation, queue)
        if changed:
            self._schedule_folder_size_refresh()

    def _capture_anchor(self) -> ReadingPosition | None:
        """Where the reader is now, before the model changes under the view."""
        if not self._active:
            return self._hidden_anchor
        if self._pending_scroll is not None:
            # A navigation restore owns the scroll; a patch must not cancel it.
            return None

        return self._active_view.reading_position()

    def _capture_reading_anchor(self) -> ReadingAnchor | None:
        """The row the reader is on, caption or item, before a group action."""
        if not self._active:
            return self._hidden_anchor
        if self._pending_scroll is not None:
            # A navigation restore owns the scroll; the action must not cancel it.
            return None

        return self._active_view.reading_anchor()

    def _report_watch_error(self, message: str, detail: str) -> None:
        if self._watch_error_reported:
            return
        self._watch_error_reported = True
        if self._on_watch_error is not None:
            self._on_watch_error(self, message, detail)

    def _report_refresh_error(self, message: str, detail: str) -> None:
        if self._refresh_error_reported:
            return
        self._refresh_error_reported = True
        _LOG.warning("%s: %s", message, detail)
        if self._on_watch_error is not None:
            self._on_watch_error(self, message, detail)

    def _reset_watch_queue(self) -> None:
        self._watch_paths.clear()
        self._watch_reconcile = False
        self._watch_full = False
        self._watch_lost = False
        self._cancel_refresh_timer()

    def _sections(self) -> tuple[Section, ...]:
        """The loaded listing as view sections, one per group of the strategy.

        Grouping is a display policy over the loaded model, so this never
        touches the scanner (design/grouping.md D3, D8): the model already has
        the entries and their order. Collapse applies only in the modes that
        support it (§12): other modes get their headers with
        ``collapsed=False``. The ungrouped strategy yields one header-less
        section, which is exactly the flat listing the views already paint.
        The filter narrows the entries before grouping, so group captions and
        their counters describe the hits, not the whole directory.
        """
        entries = self._filtered_entries()
        self._filter_match_count = len(entries) if self._filter.active else None
        strategy = strategy_for(self._settings.grouping)
        collapsible = self._settings.view_mode in COLLAPSE_MODES
        groups = strategy.groups(
            entries,
            now=time.time(),
            group_folders=self._settings.group_folders,
        )

        return tuple(
            Section(
                items=tuple(self._item(entry) for entry in group.entries),
                header=group.header,
                key=group.key,
                collapsed=(
                    collapsible
                    and group.key is not None
                    and group.key in self._collapsed_groups
                ),
                stats=(
                    format_counters(counters_of(group.entries))
                    if group.header is not None
                    else ""
                ),
            )
            for group in groups
        )

    def _retain_selection(self) -> bool:
        """Drop the paths the directory no longer has.

        Hiding entries from the listing is a view choice: the filter, «Скрытые
        файлы» off and a collapsed group must not unselect what they hide, so
        the set is kept against every loaded entry — not against the rows a
        mode happens to show. Only a path that left the directory leaves for
        good; showing it again must not bring it back
        (design/spec/05-interactions.md §12,
        design/decisions/view/selection-keeps-filtered.md).
        """
        available = {entry.path for entry in self.model.all_entries()}
        before = self._selection
        self._selection = self._selection.retained(available)
        return self._selection != before

    def _filtered_entries(self) -> list[Entry]:
        """The model's visible entries narrowed by the active query."""
        entries = self.model.entries()
        if not self._filter.active:
            return entries
        return [entry for entry in entries if self._filter.matches(entry.name)]

    def _on_group_action(self, key: str, action: GroupAction) -> None:
        """Apply a group-header interaction (design/grouping.md D14)."""
        if self._closed or self._settings.view_mode not in COLLAPSE_MODES:
            return

        anchor = self._capture_reading_anchor()
        groups = self._visible_groups()
        keys = {group.key for group in groups if group.key is not None}
        if action is GroupAction.TOGGLE:
            self._collapsed_groups ^= {key}
        elif action is GroupAction.COLLAPSE_OTHERS:
            self._collapsed_groups = keys - {key}
        elif action is GroupAction.COLLAPSE_ALL:
            self._collapsed_groups = set(keys)
        elif action is GroupAction.EXPAND_ALL:
            self._collapsed_groups.clear()

        self._refresh_anchor = self._surviving_anchor(anchor, groups)
        self._schedule_refresh()

    def _surviving_anchor(
        self,
        anchor: ReadingAnchor | None,
        groups: Sequence[Group],
    ) -> ReadingAnchor | None:
        """The anchor to restore after the new collapse state is rendered.

        An item hidden by its group's collapse cannot be restored; the
        group's caption is what remains of the place the reader was looking at
        (design/grouping.md D14). Captions always survive a group action.
        """
        if anchor is None or isinstance(anchor, GroupReadingPosition):
            return anchor

        group = next(
            (
                group
                for group in groups
                if any(entry.path == anchor.path for entry in group.entries)
            ),
            None,
        )
        if (
            group is not None
            and group.key is not None
            and group.key in self._collapsed_groups
        ):
            return self._active_view.group_reading_anchor(group.key)

        return anchor

    def _visible_groups(self) -> list[Group]:
        """The currently visible groups of the grouping strategy."""
        strategy = strategy_for(self._settings.grouping)
        return strategy.groups(
            self._filtered_entries(),
            now=time.time(),
            group_folders=self._settings.group_folders,
        )

    def _group_keys(self) -> set[str]:
        """Keys of the currently visible groups; empty for a flat listing."""
        return {group.key for group in self._visible_groups() if group.key is not None}

    def _outline_of(self, sections: tuple[Section, ...]) -> tuple[OutlineGroup, ...]:
        """The outline rows of ``sections``: one per named group, in order.

        Built from the sections the listing renders, so the popover's labels,
        order and counters cannot drift from it (design/group-outline.md §2).
        A section without a key carries no group identity and stays out; the
        ungrouped listing yields the empty tuple, which is «оглавления нет».
        """
        outline: list[OutlineGroup] = []
        for section in sections:
            if section.header is None or section.key is None:
                continue

            outline.append(
                OutlineGroup(
                    key=section.key,
                    label=section.header,
                    count=len(section.items),
                    stats=section.stats,
                    collapsed=section.collapsed,
                )
            )

        return tuple(outline)

    def outline_groups(self) -> tuple[OutlineGroup, ...]:
        """The active listing's groups for the outline popover (design/group-outline.md §2).

        Built by the last render: reading it never rescans and never re-runs
        the grouping strategy, and it holds no listing items. An empty tuple
        means the listing has no groups — «Без группировки», a query that
        matches nothing, or a scan still in progress.
        """
        return self._outline

    def reveal_group(self, key: str) -> bool:
        """Show ``key``'s group at the reading edge through the active view.

        The view owns the geometry (design/group-outline.md §3); ``False``
        means the listing has no such group right now and nothing moved.
        Navigation only: selection, settings and the scan are untouched.
        """
        if self._closed:
            return False

        return self._active_view.reveal_group(key)

    def apply_file_icons(self, mode: FileIcons) -> bool:
        """Switch how the listing paints a file's face.

        Re-renders from the loaded entries: the type comes from the name, so
        no rescan is needed. Returns whether the mode changed.
        """
        if mode == self._file_icons:
            return False

        self._file_icons = mode
        self._items.clear()
        self._schedule_refresh()
        return True

    def apply_folder_icons(self, mode: FolderIcons) -> bool:
        """Switch where a directory's face comes from.

        Re-renders from the loaded entries; a folder preview still replaces
        the icon when it is ready. Returns whether the mode changed.
        """
        if mode == self._folder_icons:
            return False

        self._folder_icons = mode
        self._items.clear()
        self._schedule_refresh()
        return True

    def _item(self, entry: Entry) -> ListingItem:
        """The view item for ``entry``, reused while its fields are unchanged.

        The scanner fills size and date by mutating the dirent entries during
        the stat phase, and a refresh may replace an entry object. Comparing
        the listing fields covers both: a patch that touches one row rebuilds
        one item, not the whole listing (the difference on 50k is ~400 ms vs
        a few ms).
        """
        folder_size = self._folder_sizes.get(entry.path) if entry.is_dir else None
        stamp = _entry_stamp(entry, folder_size)
        cached = self._items.get(entry.path)
        if cached is not None and cached[0] == stamp:
            return cached[1]

        item = self._build_item(entry)
        self._items[entry.path] = (stamp, item)
        return item

    def _build_item(self, entry: Entry) -> ListingItem:
        # The folder and the executable keep their own cues: the folder is the
        # listing's landmark (its own setting decides the source), and the
        # ``>_`` marker says the file can run. Only plain files take the
        # desktop's type icon. A name with no known type gets no MIME, and the
        # views keep our neutral glyph for it unless the mode asks for the
        # theme's generic icon (R-DEGRADE).
        mime = None
        generic_icons = False
        if entry.is_dir:
            if self._folder_icons is FolderIcons.THEME:
                mime = DIRECTORY_MIME
        elif self._file_icons is not FileIcons.OWN and not entry.is_executable:
            mime = mime_for(entry.name)
            generic_icons = self._file_icons is FileIcons.ALL

        if entry.is_dir:
            measured = self._folder_sizes.get(entry.path)
            if measured is None:
                size_text = "—"
                size_tooltip = None
            else:
                size_text = format_folder_size(
                    measured.size,
                    approximate=measured.approximate,
                )
                size_tooltip = (
                    folder_size_tooltip(self._folder_size_depth)
                    if measured.approximate
                    else None
                )
        else:
            size_text = format_size(entry.size)
            size_tooltip = None

        return ListingItem(
            entry.name,
            entry.path,
            size_text,
            format_date(entry.mtime),
            entry.is_dir,
            entry.is_executable,
            origin=entry.origin,
            mtime=entry.mtime,
            media=media_kind(entry.path),
            mime=mime,
            generic_icons=generic_icons,
            size_tooltip=size_tooltip,
        )
