"""GTK4 main window for Volna (design direction C: Dolphin x JetBrains).

The window owns dynamic directory tabs and the toolbar: main menu, navigation,
display mode stub and the path widget (inline editing). The right
panel from the design is temporarily hidden in the app.

Geometry follows the interface scale from design/spec/02-design-tokens.md §10:
the compact grid (100 %) is the base and size.px() scales it to the desktop's
UI scale, so the numbers below are the compact ones:

    40 toolbar + 1 hairline + app body + 1 hairline + 28 status = 900
    app body = 40 header band + 1 strong line + workspace + 5 grip + bottom
    bottom = 40 header + chosen content height (default 140)
    workspace = left panel + 5 px grip + flex editor
    left panel = chosen width (default 280) open, 0 hidden

The panel sizes are dragged with the gripper on each boundary and restored
from the last run with the visibility (design/decisions/panels/panel-sizes.md).
Both panels open by default; their layout, including the left section, is
restored from the last run (design/decisions/panels/panel-visibility.md, design/decisions/panels/active-section.md).

On a 125 % desktop the same numbers render as the design's «wide» preset
(50 / 350 / 225 / 1125) without a second stylesheet.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gio, GLib, Gtk  # noqa: E402

from .about_window import AboutWindow  # noqa: E402
from .appearance import ThemeManager  # noqa: E402
from .bookmarks import BookmarkBook, BookmarkStore, MemoryBookmarkStore  # noqa: E402
from .bookmarks.actions import BookmarkActions  # noqa: E402
from .bottom_panel import BottomPanel  # noqa: E402
from .core import Event, ScanState  # noqa: E402
from .create_actions import CreateActions  # noqa: E402
from .delete_actions import DeleteActions  # noqa: E402
from .devices import Mount, free_space, mount_for  # noqa: E402
from .display import (  # noqa: E402
    DEFAULT_CAPABILITIES,
    DEFAULT_FILE_ICONS,
    DEFAULT_FOLDER_ICONS,
    DEFAULT_FOLDER_SIZE_DEPTH,
    DEFAULT_INTERFACE_LANGUAGE,
    DEFAULT_LOW_SPACE_THRESHOLD,
    DEFAULT_STARTUP_DIRECTORY,
    DEFAULT_THEME,
    ColumnWidths,
    FileIcons,
    FolderIcons,
    FolderPresetBook,
    FolderPresetsStore,
    FolderSizeDepth,
    InterfaceLanguage,
    MemoryFolderPresetsStore,
    MemoryPresetStore,
    PanelState,
    PlacesState,
    PresetBook,
    PresetStore,
    StartupDirectory,
    Theme,
    ViewCapabilities,
    ViewSettings,
    ViewSettingsStore,
    WindowGeometry,
)
from .files.delete import (  # noqa: E402
    DeleteResult,
    DeleteTarget,
    delete_targets,
)
from .files.rename import rename_target  # noqa: E402
from .filter_bar import FilterBar  # noqa: E402
from .filtering import FilterQuery  # noqa: E402
from .folder_size_cache import FolderSizeCache  # noqa: E402
from .glyph import icon  # noqa: E402
from .group_outline import GroupOutline  # noqa: E402
from .journal import Journal, Level, MemoryJournalStore  # noqa: E402
from .journal_panel import JournalPanel  # noqa: E402
from .launch import Launcher, LaunchKind  # noqa: E402
from .launch import activate as launch_entry  # noqa: E402
from .left_panel import LeftPanel  # noqa: E402
from .naming import window_title  # noqa: E402
from .operations import OperationBook  # noqa: E402
from .operations.panel import OperationsPanel  # noqa: E402
from .path_bar import PathBar  # noqa: E402
from .places import Place, read_places  # noqa: E402
from .preset_actions import PresetActions  # noqa: E402
from .rail import Rail  # noqa: E402
from .rename_actions import RenameActions, Renamer  # noqa: E402
from .resize_handles import ResizeHandles  # noqa: E402
from .selection_panel import SelectionPanel  # noqa: E402
from .settings_window import FolderRuleRow, SettingsWindow  # noqa: E402
from .size import px, to_base  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .tabs import TabStrip  # noqa: E402
from .thumbnails import Thumbnailer  # noqa: E402
from .toolbar import Toolbar  # noqa: E402
from .transfer_actions import TransferActions  # noqa: E402
from .trash import TRASH_LOCATION, TRASH_URI, is_trash_location  # noqa: E402
from .trash.empty import EmptyResult, empty_trash  # noqa: E402
from .trash.restore import (  # noqa: E402
    RestoreResult,
    RestoreTarget,
    restore_targets,
)
from .trash_actions import TrashActions  # noqa: E402
from .view_panel import ViewPanel  # noqa: E402
from .views.base import OutlineGroup  # noqa: E402
from .views.format import format_counters, format_size  # noqa: E402
from .volume_actions import VolumeActions  # noqa: E402
from .watching import WatchFactory  # noqa: E402
from .widgets import (  # noqa: E402
    TITLEBAR_FREE,
    dismiss_on_outside_click,
    hbox,
    label,
    vbox,
)
from .window_placement import read_geometry, restore_position  # noqa: E402

# The status bar's free-space query is a statvfs call; live refresh can invoke
# the status update several times a second, so the device block is refreshed at
# this floor instead. Navigation to another filesystem refreshes immediately.
_STATUS_DEVICE_SECONDS = 1.0

_LOG = logging.getLogger("volna.window")


def _launch_detail(path: Path, reason: str) -> str:
    """The journal's technical field: the full path and the reason, if any."""
    return f"{path}: {reason}" if reason else str(path)


def _status_text(state: ScanState, *, trash: bool = False) -> str:
    if state is ScanState.SCANNING:
        return _("Scanning…")
    if state is ScanState.ERROR:
        return (
            _("Failed to read the Trash")
            if trash
            else _("Failed to read the directory")
        )
    return _("Done.")


def _inside_entry(widget: Gtk.Widget) -> bool:
    node: Gtk.Widget | None = widget
    while node is not None:
        if isinstance(node, Gtk.Entry):
            return True
        node = node.get_parent()
    return False


def _inside(widget: Gtk.Widget, ancestor: Gtk.Widget) -> bool:
    node: Gtk.Widget | None = widget
    while node is not None:
        if node is ancestor:
            return True
        node = node.get_parent()
    return False


def _popovers(root: Gtk.Widget) -> Iterator[Gtk.Popover]:
    """Every popover already built under ``root``, at any depth."""
    child = root.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Popover):
            yield child
        yield from _popovers(child)
        child = child.get_next_sibling()


Restorer = Callable[[Sequence[RestoreTarget]], Sequence[RestoreResult]]
Emptier = Callable[[str], Sequence[EmptyResult]]
Deleter = Callable[[Sequence[DeleteTarget], Path, bool], Sequence[DeleteResult]]
TrashProbe = Callable[[str], bool]


@dataclass(frozen=True, slots=True)
class WindowSnapshot:
    """The values a window opens with, read once from the settings document.

    Plain data only: the stored view and panel layout, the appearance choices,
    the startup directory and the platform capabilities. Reading the file,
    resolving the startup path and creating the stores is the composition
    root's job (``main.py``); the window applies what it is given.
    """

    start_path: Path | None = None
    view: ViewSettings = field(default_factory=ViewSettings)
    columns: ColumnWidths = field(default_factory=ColumnWidths)
    panels: PanelState = field(default_factory=PanelState)
    places_state: PlacesState = field(default_factory=PlacesState)
    theme: Theme = DEFAULT_THEME
    file_icons: FileIcons = DEFAULT_FILE_ICONS
    folder_icons: FolderIcons = DEFAULT_FOLDER_ICONS
    low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value
    folder_size_enabled: bool = False
    folder_size_depth: FolderSizeDepth = DEFAULT_FOLDER_SIZE_DEPTH
    startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY
    language: InterfaceLanguage = DEFAULT_INTERFACE_LANGUAGE
    # The main window's remembered size and screen position (platform/window-geometry).
    window: WindowGeometry = field(default_factory=WindowGeometry)
    issues: tuple[str, ...] = ()
    # The fixed «Места» registry. ``None`` resolves it from XDG at
    # construction; direct window tests pass a tuple so they stay independent
    # of this machine's directories.
    places: Sequence[Place] | None = None
    capabilities: ViewCapabilities = DEFAULT_CAPABILITIES


@dataclass(frozen=True, slots=True)
class WindowServices:
    """The live collaborators the window uses, owned by the application.

    Stores, the journal, the theme manager, the shared thumbnailer and the
    desktop ports. Only the settings store is required: without it the window
    has nowhere to persist its state, and defaults for the rest would hide
    that. A direct window test substitutes fakes here instead of relaying
    twenty keyword arguments.
    """

    settings_store: ViewSettingsStore
    preset_store: PresetStore | None = None
    folder_presets_store: FolderPresetsStore | None = None
    bookmark_store: BookmarkStore | None = None
    journal: Journal | None = None
    theme_manager: ThemeManager | None = None
    thumbnails: Thumbnailer | None = None
    watch_factory: WatchFactory | None = None
    launcher: Launcher | None = None
    restorer: Restorer | None = None
    emptier: Emptier | None = None
    deleter: Deleter | None = None
    renamer: Renamer | None = None
    trash_probe: TrashProbe | None = None
    trash_uri: str = TRASH_URI


class MainWindow(Gtk.ApplicationWindow):
    """Main Volna window: chrome, header band, empty panels."""

    def __init__(
        self,
        *,
        snapshot: WindowSnapshot,
        services: WindowServices,
        application: Gtk.Application | None = None,
    ) -> None:
        super().__init__(application=application)
        self.set_title(window_title(Path.home()))
        self.set_decorated(False)
        self._window_geometry = snapshot.window.normalized()
        self.set_default_size(
            px(self._window_geometry.width), px(self._window_geometry.height)
        )
        self.set_size_request(px(900), px(600))
        self.set_resizable(True)
        self.add_css_class("volna-window")

        self._tabs: list[DirectoryTab] = []
        self._active_tab: DirectoryTab | None = None
        self._pending_rule_tabs: set[DirectoryTab] = set()
        self._note_timeout: int | None = None
        self._capabilities = snapshot.capabilities
        # Panel layout is window state, not a view setting: it comes from the
        # last run with the last view (D36, D36b). A file without the key opens
        # both panels on «Места» (design/spec 05 §14). The history entries stay
        # session state (D31): the section is restored, not its contents.
        panels = snapshot.panels.normalized()
        # «Места» is a fixed registry: the rows and their order are policy,
        # the file only names the hidden ones. ``places`` is injectable so a
        # test does not depend on this machine's XDG directories.
        self._places = (
            tuple(snapshot.places) if snapshot.places is not None else read_places()
        )
        self._places_state = snapshot.places_state
        # The status bar's device block: the mount lookup is cached per path,
        # the free space is refreshed at most once per second (a background
        # patch calls the status update several times a second).
        self._status_mount_path: Path | None = None
        self._status_mount: Mount | None = None
        self._status_device_at = 0.0
        self._initial_settings = snapshot.view.normalized(snapshot.capabilities)
        self._column_widths = snapshot.columns.normalized()
        self._settings_store = services.settings_store
        self._theme = snapshot.theme
        # «Иконки типов файлов» is application-wide: every tab gets the same
        # value and the settings window flips it for all of them
        # (design/decisions/view/file-type-icons.md).
        self._file_icons = snapshot.file_icons
        # «Иконки папок»: independent of the file mode, because the folder is
        # the listing's landmark (design/decisions/view/folder-icons.md).
        self._folder_icons = snapshot.folder_icons
        self._low_space_gib = snapshot.low_space_gib
        # Directory sizes are application-wide and off by default: the
        # settings window toggles the background layer and its bounded depth
        # (design/decisions/core/folder-size-settings.md).
        self._folder_size_enabled = snapshot.folder_size_enabled
        self._folder_size_depth = snapshot.folder_size_depth
        # «Папка при запуске» is application-wide: the settings window flips
        # it and the choice is persisted with the window state
        # (product/startup-directory.md).
        self._startup_directory = snapshot.startup_directory
        # «Язык интерфейса» is application-wide and saved immediately; it
        # takes effect on the next launch because the UI is built in one
        # language.
        self._language = snapshot.language
        # «Последняя папка» remembers the last real directory; the virtual
        # trash is not one, so closing there keeps the previous path instead of
        # erasing it (product/startup-directory.md).
        self._last_directory: str | None = None
        self._theme_manager = services.theme_manager
        self._startup_issues = snapshot.issues
        self._launcher = services.launcher or launch_entry
        # ``None`` disables live refresh (direct window tests); the composition
        # root passes the Gio factory, like it does for the trash probe.
        self._watch_factory = services.watch_factory
        # One generator for the whole application: every tab and both views
        # share its queue and its cached previews (R-COMPOSE).
        self._thumbnails = services.thumbnails
        # Session-only cache of measured folder sizes: shared by every tab of
        # this window and dropped when the window closes
        # (design/decisions/core/folder-size-cache.md).
        self._folder_size_cache = FolderSizeCache()
        self._closing = False
        self._paste_action: Gio.SimpleAction | None = None
        self._journal = services.journal or Journal(MemoryJournalStore())
        preset_store = services.preset_store or MemoryPresetStore()
        preset_document = preset_store.load()
        folder_store = services.folder_presets_store or MemoryFolderPresetsStore()
        folder_document = folder_store.load()
        bookmark_store = services.bookmark_store or MemoryBookmarkStore()
        bookmark_document = bookmark_store.load()
        self._startup_issues = (
            snapshot.issues
            + preset_document.issues
            + folder_document.issues
            + bookmark_document.issues
        )
        for issue in self._startup_issues:
            self._journal.record(Level.WARNING, "settings", issue)
        self._presets = PresetActions(
            self,
            parent=self,
            book=PresetBook(preset_document.presets),
            store=preset_store,
            folder_book=FolderPresetBook(folder_document.bindings),
            folder_store=folder_store,
            journal=self._journal,
            capabilities=snapshot.capabilities,
        )
        self._bookmarks = BookmarkActions(
            self,
            parent=self,
            book=BookmarkBook(bookmark_document.bookmarks),
            store=bookmark_store,
            journal=self._journal,
        )
        self._settings_window: SettingsWindow | None = None
        self._about_window: AboutWindow | None = None
        self._guarded_popovers: set[Gtk.Popover] = set()
        self._view_panel = self._create_view_panel()
        # The group outline lives in the editor header; its rows follow the
        # active tab's groups (design/group-outline.md). The cache lets a status
        # refresh skip a rebuild, and the None start forces the first sync.
        self._outline = GroupOutline(on_select=self._on_outline_select)
        self._outline_groups: tuple[OutlineGroup, ...] | None = None
        self._journal_panel = JournalPanel(
            self._journal, parent=self, on_message=self._show_status_note
        )
        # Operations outlive one status note: the bottom panel lists the
        # delete queue while the status bar keeps its single-line result.
        self._operations = OperationBook()
        self._operations_panel = OperationsPanel(self._operations)
        self._volumes = VolumeActions(
            self,
            parent=self,
            operations=self._operations,
            journal=self._journal,
        )
        self._trash = TrashActions(
            self,
            parent=self,
            operations=self._operations,
            journal=self._journal,
            restorer=services.restorer or restore_targets,
            emptier=services.emptier or empty_trash,
            probe=services.trash_probe,
            trash_uri=services.trash_uri,
        )
        # Listing deletes have their own job: a trash restore/empty and a file
        # delete are independent operations with independent status text.
        self._deletes = DeleteActions(
            self,
            parent=self,
            operations=self._operations,
            journal=self._journal,
            deleter=services.deleter or delete_targets,
        )
        # Copy and move share the system clipboard and one queue
        # (design/decisions/files/clipboard-dnd.md).
        self._transfers = TransferActions(
            self,
            operations=self._operations,
            journal=self._journal,
        )
        self._creates = CreateActions(
            self,
            parent=self,
            journal=self._journal,
        )
        # A rename has its own modeless window and background job: it is not a
        # queued «Операции» row and it does not touch the status bar
        # (design/decisions/files/rename.md).
        self._renames = RenameActions(
            self,
            parent=self,
            journal=self._journal,
            renamer=services.renamer or rename_target,
        )
        # Panel sizes are device pixels while the window lives and compact-grid
        # px in the file (design/decisions/panels/panel-sizes.md).
        self._left = LeftPanel(
            self,
            parent=self,
            places=self._places,
            places_state=self._places_state,
            bookmarks_section=self._bookmarks.section,
            journal=self._journal,
            low_space_gib=snapshot.low_space_gib,
            on_mount=self._volumes.mount,
            on_unmount=self._volumes.unmount,
            on_stop=self._volumes.stop,
            open_=panels.left_open,
            section=panels.left_section,
            width=px(panels.left_width),
        )
        # Drop zones of the left panel: «Места», «Закладки» and the tree take
        # a drag from the listing (design/decisions/files/copy-move.md).
        session = self._transfers.session
        self._left.places_section.panel.accept_drops(session)
        self._left.files_section.panel.accept_drops(session)
        self._bookmarks.section.panel.accept_drops(session)
        self._selection_panel = SelectionPanel(on_remove=self._on_remove_from_selection)
        self._bottom = BottomPanel(
            operations=self._operations,
            operations_panel=self._operations_panel,
            journal_panel=self._journal_panel,
            selection_panel=self._selection_panel,
            open_=panels.bottom_open,
            height=px(panels.bottom_height),
        )

        self._install_actions()
        self.set_child(self._content())
        self._install_popover_guard()
        self.connect("close-request", self._on_close_request)
        restore_position(self, self._window_geometry)
        self._open_tab(
            Path(snapshot.start_path)
            if snapshot.start_path is not None
            else Path.home()
        )
        self._trash.start()

    # -- chrome -------------------------------------------------------

    def _create_view_panel(self) -> ViewPanel:
        return ViewPanel(
            settings=self._current_view_settings,
            update=self._update_view_settings,
            capabilities=self._capabilities,
            presets=self._presets.section,
        )

    def _install_popover_guard(self) -> None:
        """Close the modeless settings window when a main-window popup opens.

        A Gtk.Popover takes a seat grab; while it is open, a click on the
        separate settings toplevel is swallowed by the grab, so neither the
        popup nor the settings window can be closed with the mouse. The
        settings window therefore yields to a popup: it is modeless while the
        user browses, but one popup surface at a time. Popovers are built
        lazily (group context menus), so the walk repeats whenever the settings
        window opens.
        """
        for popover in _popovers(self):
            if popover in self._guarded_popovers:
                continue
            popover.connect("show", self._on_main_popover_show)
            # The View panel and the group outline manage their own outside-click
            # dismissal; the guard must not add a second gesture to them.
            if (
                popover is not self._view_panel.popover
                and popover is not self._outline.popover
            ):
                dismiss_on_outside_click(popover)
            self._guarded_popovers.add(popover)

    def _on_main_popover_show(self, _popover: Gtk.Popover) -> None:
        settings = self._settings_window
        if settings is not None and settings.get_visible():
            settings.close()

    def _open_settings(self) -> None:
        self._install_popover_guard()
        if self._settings_window is None:
            self._settings_window = SettingsWindow(
                self,
                theme=self._theme,
                on_theme_change=self._apply_theme,
                file_icons=self._file_icons,
                on_file_icons_change=self._apply_file_icons,
                folder_icons=self._folder_icons,
                on_folder_icons_change=self._apply_folder_icons,
                low_space_gib=self._low_space_gib,
                on_low_space_change=self._apply_low_space,
                folder_size_enabled=self._folder_size_enabled,
                on_folder_size_enabled_change=self._apply_folder_size_enabled,
                folder_size_depth=self._folder_size_depth,
                on_folder_size_depth_change=self._apply_folder_size_depth,
                startup_directory=self._startup_directory,
                on_startup_directory_change=self._apply_startup_directory,
                language=self._language,
                on_language_change=self._apply_language,
                places=self._places,
                places_state=self._places_state,
                on_place_change=self._apply_place_visibility,
                on_place_group_change=self._apply_place_group,
                folder_rules=self._folder_rule_rows(),
                on_unbind_folder=self._unbind_folder_from_settings,
            )
        else:
            self._settings_window.sync(
                self._theme,
                self._file_icons,
                self._folder_icons,
                self._places_state,
                low_space_gib=self._low_space_gib,
                folder_size_enabled=self._folder_size_enabled,
                folder_size_depth=self._folder_size_depth,
                startup_directory=self._startup_directory,
                language=self._language,
            )
            self._settings_window.sync_folders(self._folder_rule_rows())
        self._settings_window.open()

    def _apply_theme(self, theme: Theme) -> None:
        """Apply a theme from the settings window and persist the choice."""
        if theme is self._theme:
            return

        self._theme = theme
        _LOG.info("theme changed to %s", theme.id)
        if self._theme_manager is not None:
            self._theme_manager.apply(theme)
        if self._active_tab is not None:
            self._save_settings()

    def _apply_file_icons(self, mode: FileIcons) -> None:
        """Switch how every tab paints a file's face and persist the choice."""
        if mode == self._file_icons:
            return

        self._file_icons = mode
        _LOG.info("file icons: %s", mode.value)
        for tab in self._tabs:
            tab.apply_file_icons(mode)
        if self._active_tab is not None:
            self._save_settings()

    def _apply_folder_icons(self, mode: FolderIcons) -> None:
        """Switch where every tab takes a directory's face and persist it."""
        if mode == self._folder_icons:
            return

        self._folder_icons = mode
        _LOG.info("folder icons: %s", mode.value)
        for tab in self._tabs:
            tab.apply_folder_icons(mode)
        if self._active_tab is not None:
            self._save_settings()

    def _apply_low_space(self, gib: int) -> None:
        """Apply a new red threshold to the device list and persist the choice."""
        if gib == self._low_space_gib:
            return

        self._low_space_gib = gib
        _LOG.info("device free-space threshold: %s GiB", gib)
        self._left.set_low_space(gib)
        if self._active_tab is not None:
            self._save_settings()

    def _apply_folder_size_enabled(self, enabled: bool) -> None:
        """Start or stop the background folder-size layer and persist it."""
        if enabled == self._folder_size_enabled:
            return

        self._folder_size_enabled = enabled
        _LOG.info("folder sizes: %s", "on" if enabled else "off")
        self._broadcast_folder_size_settings()
        if self._active_tab is not None:
            self._save_settings()

    def _apply_folder_size_depth(self, depth: FolderSizeDepth) -> None:
        """Change the walk's depth and restart the sizing layer for every tab."""
        if depth == self._folder_size_depth:
            return

        self._folder_size_depth = depth
        _LOG.info("folder-size depth: %s", int(depth))
        self._broadcast_folder_size_settings()
        if self._active_tab is not None:
            self._save_settings()

    def _broadcast_folder_size_settings(self) -> None:
        for tab in self._tabs:
            tab.apply_folder_size_settings(
                enabled=self._folder_size_enabled,
                depth=int(self._folder_size_depth),
            )

    def _apply_startup_directory(self, mode: StartupDirectory) -> None:
        """Remember the startup choice and persist it immediately."""
        if mode == self._startup_directory:
            return

        self._startup_directory = mode
        _LOG.info("startup directory: %s", mode.value)
        if self._active_tab is not None:
            self._save_settings()

    def _apply_language(self, language: InterfaceLanguage) -> None:
        """Remember the interface language; it takes effect after restart."""
        if language == self._language:
            return

        self._language = language
        _LOG.info("interface language: %s", language.value)
        if self._active_tab is not None:
            self._save_settings()
        self._show_status_note(_("The interface language will change after restart."))

    def _apply_place_visibility(self, place_id: str, visible: bool) -> None:
        """Show or hide one «Места» row and persist the choice immediately."""
        state = self._places_state.with_visible(place_id, visible)
        if state == self._places_state:
            return

        self._places_state = state
        _LOG.info("place %s: %s", place_id, "shown" if visible else "hidden")
        self._left.set_places_state(state)
        if self._active_tab is not None:
            self._save_settings()

    def _apply_place_group(self, group_id: str, enabled: bool) -> None:
        """Switch an optional «Места» group and persist the choice immediately."""
        state = self._places_state.with_group(group_id, enabled)
        if state == self._places_state:
            return

        self._places_state = state
        _LOG.info("place group %s: %s", group_id, "shown" if enabled else "hidden")
        self._left.set_places_state(state)
        if self._active_tab is not None:
            self._save_settings()

    def _current_view_settings(self) -> ViewSettings:
        tab = self._active_tab
        return tab.view_settings if tab is not None else self._initial_settings

    def _update_view_settings(self, **changes: object) -> bool:
        tab = self._active_tab
        if tab is None:
            return False

        applied = tab.update_view_settings(**changes)
        if applied:
            self._presets.forget_manual_selection()
        return applied

    def _on_column_widths(self, widths: ColumnWidths) -> None:
        """A tab dragged a table divider: every tab shares the new layout (D30)."""
        widths = widths.normalized()
        if widths == self._column_widths:
            return

        self._column_widths = widths
        for tab in self._tabs:
            tab.apply_column_widths(widths)

    def _copy_active_path(self) -> None:
        """Copy the active tab's path (issue #21), not the ellipsized label."""
        tab = self._active_tab
        if tab is None:
            return

        if self._transfers.copy_text(tab.location_label):
            self._show_status_note(_("Path copied"))

    def _nav_current_path(self) -> Path | None:
        tab = self._active_tab
        return tab.path if tab is not None else None

    def _parse_path(self, text: str) -> Path | None:
        value = text.strip()
        if value.rstrip("/") == "trash:":
            return TRASH_LOCATION
        if not value:
            path = Path("/")
        else:
            try:
                path = Path(value).expanduser()
            except (OSError, RuntimeError):
                return None

        if not path.is_absolute():
            base = Path.home()
            if self._active_tab is not None and not is_trash_location(
                self._active_tab.path
            ):
                base = self._active_tab.path
            path = base / path

        try:
            path = Path(os.path.normpath(path))
        except (OSError, ValueError):
            return None

        # A pasted log line or a component over NAME_MAX makes stat raise
        # ENAMETOOLONG; it is an invalid path, not an application error.
        try:
            return path if path.is_dir() else None
        except (OSError, ValueError):
            return None

    def _navigate_active_tab(self, path: Path) -> None:
        tab = self._active_tab
        if tab is None:
            return
        self._path.set_invalid(False)
        if not tab.navigate(path):
            self._path.show_location(tab.location_label)

    def _go_back(self) -> None:
        if self._active_tab is not None:
            self._active_tab.go_back()

    def _go_forward(self) -> None:
        if self._active_tab is not None:
            self._active_tab.go_forward()

    def _go_up(self) -> None:
        if self._active_tab is not None:
            self._active_tab.go_up()

    def _on_file_activated(self, path: Path, directory: Path) -> None:
        """Open or run a listing file and tell the user what happened.

        Only a refusal or a failure goes to the journal: success is visible in
        the opened window or the started process, and a row per open would fill
        the feed with actions the user just took.
        """
        result = self._launcher(path, directory)
        if result.kind is LaunchKind.RAN:
            self._show_status_note(_("Started: %(name)s") % {"name": path.name})
        elif result.kind is LaunchKind.OPEN_FAILED:
            self._journal.record(
                Level.ERROR,
                "launch",
                _("Failed to open: %(name)s") % {"name": path.name},
                _launch_detail(path, result.detail),
            )
            self._show_status_note(_("Failed to open: %(name)s") % {"name": path.name})
        elif result.kind is LaunchKind.RUN_FAILED:
            self._journal.record(
                Level.ERROR,
                "launch",
                _("Failed to start: %(name)s") % {"name": path.name},
                _launch_detail(path, result.detail),
            )
            self._show_status_note(_("Failed to start: %(name)s") % {"name": path.name})

    def _record_scan_error(self, tab: DirectoryTab, error: BaseException) -> None:
        """One failed read is one journal row; the status bar stays generic."""
        if is_trash_location(tab.path):
            message = _("Failed to read the Trash")
        else:
            message = _("Failed to read the directory: %(path)s") % {
                "path": tab.location_label
            }
        self._journal.record(Level.ERROR, "scan", message, str(error))

    def _record_watch_error(
        self, _tab: DirectoryTab, message: str, detail: str
    ) -> None:
        """A watcher or a background refresh failed; the tab keeps working.

        R-DEGRADE: live refresh is optional, so one row in the journal and the
        last good listing are enough; the manual refresh remains available.
        """
        if self._closing:
            return
        self._journal.record(Level.WARNING, "watch", message, detail)

    # -- feature hosts (volume, trash, presets, bookmarks) ---------------

    @property
    def closing(self) -> bool:
        return self._closing

    def trash_changed(self) -> None:
        self._trash.refresh()

    def note(self, text: str) -> None:
        self._show_status_note(text)

    def update_status(self) -> None:
        self._update_active_status()

    def set_paste_enabled(self, enabled: bool) -> None:
        if self._paste_action is not None:
            self._paste_action.set_enabled(enabled)

    def volumes_changed(self) -> None:
        self._left.volumes_changed()

    def navigate(self, path: Path) -> None:
        self._navigate_active_tab(path)

    def active_tab(self) -> DirectoryTab | None:
        return self._active_tab

    def tabs(self) -> Sequence[DirectoryTab]:
        return self._tabs

    def open_trash(self) -> None:
        self._navigate_active_tab(TRASH_LOCATION)

    def current_path(self) -> Path | None:
        return self._nav_current_path()

    def bookmarks_changed(self) -> None:
        self._left.refresh_bookmarks()

    def rebase_bookmarks(self, old: Path, new: Path) -> None:
        """A directory was renamed: move the bookmarks under it and save."""
        self._bookmarks.rebase(old, new)

    def rebase_folder_bindings(self, old: Path, new: Path) -> None:
        """A directory was renamed: move folder rules under it and save."""
        self._presets.rebase_folder_bindings(old, new)

    def rename_applied(self) -> None:
        """A listing entry or a directory was renamed: repaint what names it.

        The tab titles, the active tab's path and the bookmark marks follow
        from the paths that changed; the status bar is not part of this, since
        a rename has no result line there
        (design/decisions/files/rename.md).
        """
        for opened in self._tabs:
            self._tab_bar.refresh(opened)

        tab = self._active_tab
        if tab is None:
            return
        self._remember_directory(tab)
        self._path.show_location(tab.location_label)
        self._bookmarks.refresh()
        self._update_nav_buttons()
        self.sync_view_panel()
        # A rename has no result line of its own: keep whatever note the status
        # bar may be showing from an unrelated operation.
        self._update_active_status(keep_note=True)

    def current_settings(self) -> ViewSettings:
        return self._current_view_settings()

    def apply_settings(self, **changes: object) -> bool:
        return self._update_view_settings(**changes)

    def close_view_panel(self) -> None:
        self._view_panel.close()

    def open_view_panel(self) -> None:
        self._view_panel.open()

    def sync_view_panel(self) -> None:
        self._view_panel.sync()
        self._sync_settings_folders()

    def current_temporary(self) -> bool:
        tab = self._active_tab
        return tab is not None and tab.is_temporary

    def current_base_preset_id(self) -> str | None:
        tab = self._active_tab
        return None if tab is None else tab.base_preset_id

    def folder_rules_changed(self, *, force: bool = False) -> None:
        """Apply a binding or preset change to the open tabs.

        The active tab is recalculated at once; hidden tabs remember the
        change and recalculate on their next activation so their temporary
        layer cannot drift away from the rules.
        """
        for tab in self._tabs:
            if tab is self._active_tab:
                self._recompute_tab_rule(tab, force=force)
            else:
                self._pending_rule_tabs.add(tab)
        self.sync_view_panel()

    def _folder_rule_rows(self) -> list[FolderRuleRow]:
        return [
            FolderRuleRow(path, preset_name, broken)
            for path, preset_name, broken in self._presets.rule_rows()
        ]

    def _sync_settings_folders(self) -> None:
        if self._settings_window is not None:
            self._settings_window.sync_folders(self._folder_rule_rows())

    def _unbind_folder_from_settings(self, path: str) -> None:
        self._presets.unbind_folder(path)

    def _restore_selection(self, preset_id: str | None) -> None:
        if preset_id is None:
            self._presets.book.clear_selection()
            return

        preset = self._presets.book.resolve(preset_id)
        if preset is None:
            self._presets.book.clear_selection()
            return

        self._presets.book.select(preset.id)

    def _enter_directory(self, tab: DirectoryTab) -> None:
        """A tab navigated: apply the folder rule before its first listing."""
        self._pending_rule_tabs.discard(tab)
        self._recompute_tab_rule(tab, force=True)

    def _retarget_directory(self, tab: DirectoryTab) -> None:
        """A renamed directory keeps its view; the rule path follows the move."""
        self._pending_rule_tabs.discard(tab)
        self._recompute_tab_rule(tab, force=False)

    def _recompute_tab_rule(self, tab: DirectoryTab, *, force: bool) -> None:
        resolution = self._presets.resolve_folder(tab.path)
        if resolution is not None and resolution.live:
            preset = self._presets.book.resolve(resolution.binding.preset_id)
            if preset is not None:
                signature = (
                    resolution.binding.path,
                    resolution.binding.preset_id,
                    preset.id,
                )
                signature_matches = (
                    tab.rule_signature is not None
                    and tab.rule_signature[1:] == signature[1:]
                )
                if not force and tab.is_temporary and signature_matches:
                    return

                settings = preset.settings.normalized(self._capabilities)
                if not tab.is_temporary:
                    base = self._presets.preset_for_settings(tab.view_settings)
                    tab.enter_temporary(
                        settings,
                        base_preset_id=base.id if base is not None else None,
                        signature=signature,
                    )
                else:
                    tab.update_temporary(settings, signature=signature)
                if tab is self._active_tab:
                    self._presets.book.select(preset.id)
                return

        if tab.is_temporary:
            base_id = tab.base_preset_id
            tab.leave_temporary()
            if tab is self._active_tab:
                self._restore_selection(base_id)

    def current_label(self) -> str | None:
        tab = self._active_tab
        return tab.location_label if tab is not None else None

    def parse_path(self, text: str) -> Path | None:
        return self._parse_path(text)

    def copy_path(self) -> None:
        self._copy_active_path()

    def go_back(self) -> None:
        self._go_back()

    def go_forward(self) -> None:
        self._go_forward()

    def go_up(self) -> None:
        self._go_up()

    def open_settings(self) -> None:
        self._open_settings()

    def minimize_window(self) -> None:
        self.minimize()

    def toggle_maximize(self) -> None:
        if self.is_maximized():
            self.unmaximize()
        else:
            self.maximize()

    def close_window(self) -> None:
        self.close()

    def leave_unmounted(self, mount_path: Path | None) -> None:
        tab = self._active_tab
        if mount_path is None or tab is None:
            return
        if tab.path != mount_path and mount_path not in tab.path.parents:
            return

        self._navigate_active_tab(self._existing_ancestor(mount_path))

    @staticmethod
    def _existing_ancestor(path: Path) -> Path:
        candidate = path.parent
        while not candidate.is_dir() and candidate != candidate.parent:
            candidate = candidate.parent

        return candidate if candidate.is_dir() else Path.home()

    def _remember_directory(self, tab: DirectoryTab) -> None:
        """Keep the last real directory the active tab shows."""
        if tab.path.is_absolute() and not is_trash_location(tab.path):
            self._last_directory = tab.path.as_posix()

    def _on_tab_navigated(self, tab: DirectoryTab) -> None:
        """Mirror a tab's new location in the toolbar (back/forward/up too)."""
        if tab is not self._active_tab:
            return
        self._remember_directory(tab)
        self._path.show_location(tab.location_label)
        self.set_title(window_title(tab.path))
        self._refresh_tab_widget(tab)
        self._sync_filter_controls(tab)
        self._bookmarks.refresh()
        self._update_nav_buttons()
        self._update_active_status()
        self._left.tab_navigated(tab)
        self._view_panel.sync()

    def _update_nav_buttons(self) -> None:
        tab = self._active_tab
        self._toolbar.set_navigation(
            back=tab is not None and tab.can_go_back,
            forward=tab is not None and tab.can_go_forward,
            up=tab is not None and tab.can_go_up,
        )
        can_create = tab is not None and not is_trash_location(tab.path)
        self._create_file_action.set_enabled(can_create)
        self._create_folder_action.set_enabled(can_create)
        self._left.set_locate_sensitive(
            tab is not None and not is_trash_location(tab.path)
        )

    def _refresh_tab_widget(self, tab: DirectoryTab) -> None:
        self._tab_bar.refresh(tab)

    def _show_status_note(self, text: str) -> None:
        self._status_label.set_text(text)
        if self._note_timeout is not None:
            GLib.source_remove(self._note_timeout)
        self._note_timeout = GLib.timeout_add(2000, self._clear_status_note)

    def _clear_status_note(self) -> bool:
        self._note_timeout = None
        self._path.set_invalid(False)
        self._update_active_status()
        return False

    def _install_titlebar_right_click(self, handle: Gtk.WindowHandle) -> None:
        """Keep the window menu on free header space, not on its controls (#20).

        ``Gtk.WindowHandle`` treats a right click anywhere below it as a
        titlebar right click. The toolbar is both a titlebar and a control
        strip, so claim button 3 over a control in the capture phase: the
        handle's own bubble gesture then never opens the menu. Areas marked
        ``volna-titlebar-free`` keep the standard behaviour.
        """
        gesture = Gtk.GestureClick()
        gesture.set_button(3)
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect("pressed", self._on_titlebar_right_click)
        handle.add_controller(gesture)

    def _on_titlebar_right_click(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
    ) -> None:
        del n_press

        handle = gesture.get_widget()
        if handle is None:
            return

        target = handle.pick(int(x), int(y), Gtk.PickFlags.DEFAULT)
        if target is None or target is handle:
            return
        if target.has_css_class(TITLEBAR_FREE):
            return

        # An entry opens its own context menu and claims the press itself;
        # claiming here would hide that menu instead of showing it.
        if _inside_entry(target):
            return

        # The path field shows its own context menu (issue #21) for the same
        # reason: the location widget claims the press in its bubble handler.
        if _inside(target, self._path.location):
            return

        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    # -- body ---------------------------------------------------------

    def _content(self) -> Gtk.Overlay:
        root = vbox(0)
        window_handle = Gtk.WindowHandle()
        self._path = PathBar(self)
        self._toolbar = Toolbar(
            self,
            path=self._path,
            view_trigger=self._view_panel.trigger(),
        )
        window_handle.set_child(self._toolbar)
        self._install_titlebar_right_click(window_handle)
        root.append(window_handle)
        root.append(self._hairline())
        root.append(self._app_body())
        root.append(self._hairline())
        root.append(self._statusbar())

        overlay = Gtk.Overlay()
        overlay.set_child(root)
        self._resize = ResizeHandles(
            self,
            on_header_press=self._toolbar.dispatch_stuck,
        )
        self._resize.attach(overlay)
        return overlay

    def _app_body(self) -> Gtk.Box:
        body = hbox(0)
        body.set_vexpand(True)

        self._rail = Rail(
            on_section=self._left.on_rail_clicked,
            on_trash=self._trash.open,
        )
        self._trash.attach_rail(self._rail.trash_button, self._rail.trash_icon)
        self._left.attach_rail(self._rail)
        body.append(self._rail)

        center = vbox(0)
        center.set_hexpand(True)
        center.set_vexpand(True)
        center.append(self._header_band())
        center.append(self._hairline(strong=True))
        center.append(self._workspace())
        center.append(self._bottom.widget)
        self._bottom.attach(center)
        body.append(center)

        return body

    def _header_band(self) -> Gtk.Box:
        band = hbox(0)
        band.add_css_class("volna-band")
        band.set_size_request(-1, px(40))

        self._tab_bar = TabStrip(
            on_activate=self._activate,
            on_close=self._close_tab,
            on_context_menu=self._bookmarks.open_tab_menu,
            dnd=self._transfers.session,
        )

        band.append(self._left.header_widget)
        band.append(self._tab_bar)
        return band

    def _workspace(self) -> Gtk.Box:
        workspace = hbox(0)
        workspace.set_vexpand(True)
        workspace.set_size_request(-1, px(200))

        editor = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        editor.add_css_class("volna-editor")
        editor.set_hexpand(True)
        editor.set_size_request(px(200), -1)

        editor_header = hbox(0)
        editor_header.add_css_class("volna-editor-header")
        editor_header.set_size_request(-1, px(32))

        # The group outline is the leftmost control: it belongs to the listing,
        # so it sits with the listing's chrome, ahead of the counters (design/
        # group-outline.md §4).
        outline_trigger = self._outline.trigger()
        outline_trigger.set_margin_start(px(8))
        editor_header.append(outline_trigger)

        self._counts_label = label("", "volna-editor-counts", ellipsize=True)
        self._counts_label.set_hexpand(True)
        self._counts_label.set_margin_start(px(12))
        editor_header.append(self._counts_label)

        restore_all = Gtk.Button(label=_("Restore everything"))
        restore_all.add_css_class("volna-trash-action")
        restore_all.set_valign(Gtk.Align.CENTER)
        restore_all.set_margin_end(px(8))
        restore_all.set_tooltip_text(_("Restore all objects from the Trash"))
        restore_all.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [_("Restore all objects from the Trash")],
        )
        restore_all.set_visible(False)
        editor_header.append(restore_all)

        empty_trash = Gtk.Button(label=_("Empty Trash"))
        empty_trash.add_css_class("volna-trash-action")
        empty_trash.add_css_class("is-danger")
        empty_trash.set_valign(Gtk.Align.CENTER)
        empty_trash.set_margin_end(px(8))
        empty_trash.set_tooltip_text(_("Delete all objects from the Trash permanently"))
        empty_trash.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [_("Delete all objects from the Trash permanently")],
        )
        empty_trash.set_visible(False)
        editor_header.append(empty_trash)
        self._trash.attach_actions(restore_all, empty_trash)

        # The filter takes the free width; counts and the trash actions keep
        # the left side, and the bookmark star finishes the row at the edge.
        self._filter_bar = FilterBar(self._on_filter_changed)
        editor_header.append(self._filter_bar)

        # The star is the toolbar's last control: the filter keeps the free
        # width, and the bookmark action finishes the row at the window edge.
        bookmark_star = Gtk.Button()
        bookmark_star.add_css_class("volna-editor-bookmark")
        bookmark_star.set_valign(Gtk.Align.CENTER)
        bookmark_star.set_margin_end(px(8))
        editor_header.append(bookmark_star)
        self._bookmarks.attach_star(bookmark_star)

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_hexpand(True)

        editor.append(editor_header)
        editor.append(self._stack)
        # The bottom grip belongs to the editor column, not to the whole
        # centre: the bottom window spans the full width under the left panel
        # (spec 03 §3), so a full-width grip band would read as an empty gap
        # between the panel and the bottom header (issue #61).
        editor.append(self._bottom.splitter)

        workspace.append(self._left.widget)
        workspace.append(self._left.splitter)
        workspace.append(editor)
        self._left.attach(workspace)
        return workspace

    # -- panels ---------------------------------------------------------

    def _panel_state(self) -> PanelState:
        """The panel layout the store writes with the last view (D36, D36b)."""
        return PanelState(
            left_open=self._left.open,
            left_section=self._left.section,
            bottom_open=self._bottom.open,
            left_width=to_base(self._left.width),
            bottom_height=to_base(self._bottom.height),
        )

    def _statusbar(self) -> Gtk.Box:
        status = hbox(px(12))
        status.add_css_class("volna-statusbar")
        status.set_size_request(-1, px(28))

        status_text = label(_("Done."), "volna-status", ellipsize=True)
        status_text.set_hexpand(True)
        self._status_label = status_text
        status.append(status_text)

        right = hbox(px(8))
        right.append(icon("disk", px(14)))
        self._status_free = label("", "volna-status-item", ellipsize=True)
        self._status_sep = label("·", "volna-status-sep")
        self._status_device = label("", "volna-status-item")
        self._status_sep.set_visible(False)
        self._status_device.set_visible(False)
        right.append(self._status_free)
        right.append(self._status_sep)
        right.append(self._status_device)
        status.append(right)
        return status

    # -- tabs and actions -----------------------------------------------

    def _install_actions(self) -> None:
        new_tab = Gio.SimpleAction.new("new-tab", None)
        new_tab.connect("activate", self._on_new_tab_action)
        self.add_action(new_tab)

        self._close_action = Gio.SimpleAction.new("close-tab", None)
        self._close_action.connect("activate", self._on_close_tab_action)
        self.add_action(self._close_action)

        focus_filter = Gio.SimpleAction.new("focus-filter", None)
        focus_filter.connect("activate", self._on_focus_filter_action)
        self.add_action(focus_filter)

        bookmark_action = Gio.SimpleAction.new("bookmark-add", None)
        bookmark_action.connect("activate", self._on_bookmark_add_action)
        self.add_action(bookmark_action)

        reload_action = Gio.SimpleAction.new("reload", None)
        reload_action.connect("activate", self._on_reload_action)
        self.add_action(reload_action)

        self._create_file_action = Gio.SimpleAction.new("create-file", None)
        self._create_file_action.connect("activate", self._on_create_file_action)
        self.add_action(self._create_file_action)

        self._create_folder_action = Gio.SimpleAction.new("create-folder", None)
        self._create_folder_action.connect("activate", self._on_create_folder_action)
        self.add_action(self._create_folder_action)

        self._paste_action = Gio.SimpleAction.new("paste", None)
        self._paste_action.connect("activate", lambda *_args: self._transfers.paste())
        self.add_action(self._paste_action)
        self._transfers.sync_paste_state()

        about_action = Gio.SimpleAction.new("about", None)
        about_action.connect("activate", self._on_about_action)
        self.add_action(about_action)

    def _on_new_tab_action(self, *_args: object) -> None:
        self._open_tab(self._new_tab_path())

    def _on_close_tab_action(self, *_args: object) -> None:
        self._close_active_tab()

    def _on_focus_filter_action(self, *_args: object) -> None:
        self._filter_bar.focus()

    def _on_bookmark_add_action(self, *_args: object) -> None:
        self._bookmarks.add_current()

    def _on_reload_action(self, *_args: object) -> None:
        """Re-read the active directory in place, without a scan or a flash.

        The watcher normally keeps the listing current; this is the manual
        fallback for a network filesystem or a missed event, and the reason the
        action exists rather than a header button (design/spec 04 §4).
        """
        tab = self._active_tab
        if tab is not None:
            tab.refresh_now()

    def _on_create_file_action(self, *_args: object) -> None:
        self._creates.open_active(directory=False)

    def _on_create_folder_action(self, *_args: object) -> None:
        self._creates.open_active(directory=True)

    def _on_about_action(self, *_args: object) -> None:
        if self._about_window is None:
            self._about_window = AboutWindow(self)
        self._about_window.open()

    def _new_tab_path(self) -> Path:
        if self._active_tab is not None:
            return self._active_tab.path
        return Path.home()

    def _open_tab(self, path: Path) -> DirectoryTab:
        parent = self._active_tab
        if parent is not None:
            base_settings = parent.persisted_view_settings
            if parent.is_temporary:
                base_preset_id = parent.base_preset_id
            else:
                base_preset = self._presets.preset_for_settings(parent.view_settings)
                base_preset_id = base_preset.id if base_preset is not None else None
        else:
            base_settings = self._initial_settings
            base_preset = self._presets.preset_for_settings(base_settings)
            base_preset_id = base_preset.id if base_preset is not None else None

        resolution = self._presets.resolve_folder(path)
        live_preset = None
        if resolution is not None and resolution.live:
            live_preset = self._presets.book.resolve(resolution.binding.preset_id)

        if live_preset is not None:
            assert resolution is not None
            view_settings = live_preset.settings.normalized(self._capabilities)
            temporary_base: ViewSettings | None = base_settings
            temporary_base_id: str | None = base_preset_id
            signature: tuple[str, str, str] | None = (
                resolution.binding.path,
                resolution.binding.preset_id,
                live_preset.id,
            )
            self._presets.book.select(live_preset.id)
        else:
            view_settings = base_settings
            temporary_base = None
            temporary_base_id = None
            signature = None
            self._restore_selection(base_preset_id)

        tab = DirectoryTab(
            path,
            on_change=self._on_tab_change,
            on_navigate=self._on_tab_navigated,
            on_filter=self._on_tab_filter,
            on_selection=self._on_tab_selection,
            view_settings=view_settings,
            base_settings=temporary_base,
            base_preset_id=temporary_base_id,
            rule_signature=signature,
            on_enter=self._enter_directory,
            on_retarget=self._retarget_directory,
            capabilities=self._capabilities,
            column_widths=self._column_widths,
            on_column_widths=self._on_column_widths,
            on_file_activated=self._on_file_activated,
            on_restore=self._trash.request_restore,
            on_delete=self._deletes.request,
            on_create=self._creates.request,
            on_rename=self._renames.request,
            on_copy=self._transfers.copy,
            on_cut=self._transfers.cut,
            on_copy_name=self._transfers.copy_names,
            on_paste=self._transfers.paste,
            dnd=self._transfers.session,
            on_bookmark_toggle=self._bookmarks.toggle,
            is_bookmarked=self._bookmarks.is_bookmarked,
            trash_uri=self._trash.uri,
            thumbnails=self._thumbnails,
            file_icons=self._file_icons,
            folder_icons=self._folder_icons,
            folder_size_cache=self._folder_size_cache,
            folder_size_enabled=self._folder_size_enabled,
            folder_size_depth=int(self._folder_size_depth),
            watcher_factory=self._watch_factory,
            on_watch_error=self._record_watch_error,
        )
        tab.model.subscribe(
            Event.ERROR,
            lambda error, _generation, created=tab: self._record_scan_error(
                created, error
            ),
        )
        initial = not self._tabs
        self._tabs.append(tab)
        self._stack.add_child(tab.widget)
        self._tab_bar.add(tab)

        self._activate(tab, initial=initial)
        self._refresh_tab_controls()
        return tab

    def _activate(self, tab: DirectoryTab, *, initial: bool = False) -> None:
        if tab not in self._tabs:
            return

        # The outgoing tab captures its reading position while it is still
        # mapped; the incoming one renders what it collected while hidden.
        previous = self._active_tab
        if previous is not None and previous is not tab:
            previous.set_active(False)
        self._active_tab = tab
        # A tab switch closes the outline: the popover belonged to the listing
        # just left, even when the new one happens to show the same groups
        # (design/group-outline.md §4).
        self._outline.close()
        self._remember_directory(tab)
        if tab in self._pending_rule_tabs:
            self._pending_rule_tabs.discard(tab)
            self._recompute_tab_rule(tab, force=False)
        self._stack.set_visible_child(tab.widget)
        tab.set_active(True)
        self._bookmarks.refresh()
        self._path.show_location(tab.location_label)
        # The window title follows the active tab (issue #148): the task
        # switcher reads it, and two «Волна» windows are only tellable apart
        # by the path they show.
        self.set_title(window_title(tab.path))
        self._tab_bar.set_active(tab)
        tab.ensure_loaded()
        self._sync_filter_controls(tab)
        self._update_active_status()
        self._update_nav_buttons()
        self._view_panel.sync()
        self._left.tab_activated(tab, initial=initial)
        self._sync_selection_panel()
        self._tab_bar.scroll_into_view(tab)

    def _close_active_tab(self) -> None:
        if self._active_tab is not None:
            self._close_tab(self._active_tab)

    def _close_tab(self, tab: DirectoryTab) -> None:
        if len(self._tabs) <= 1 or tab not in self._tabs:
            return

        index = self._tabs.index(tab)
        was_active = tab is self._active_tab
        self._bookmarks.close_menu()
        self._tabs.pop(index)
        self._pending_rule_tabs.discard(tab)
        self._stack.remove(tab.widget)
        self._tab_bar.remove(tab)
        tab.close()

        if was_active:
            self._activate(self._tabs[max(0, index - 1)])
        self._refresh_tab_controls()

    def _refresh_tab_controls(self) -> None:
        can_close = len(self._tabs) > 1
        self._tab_bar.set_closable(can_close)
        self._close_action.set_enabled(can_close)
        self._toolbar.set_can_close(can_close)
        self._update_nav_buttons()

    def _on_tab_change(self, tab: DirectoryTab) -> None:
        if tab is not self._active_tab:
            return
        # A background patch updates counters and the filter label; it must
        # not replace a transient note such as «В корзину» before its timeout.
        self._update_active_status(keep_note=True)

    def _update_active_status(self, *, keep_note: bool = False) -> None:
        tab = self._active_tab
        if tab is None:
            return
        self._counts_label.set_text(format_counters(tab.model.counters()))
        self._update_filter_count(tab)
        self._sync_outline()
        self._update_status_device()
        self._trash.sync(tab)

        if self._deletes.busy:
            self._status_label.set_text(_("Deleting…"))
            return
        if self._transfers.busy:
            self._status_label.set_text(_("Copying and moving…"))
            return
        if self._trash.restoring:
            self._status_label.set_text(_("Restoring…"))
            return
        if self._trash.emptying:
            self._status_label.set_text(_("Emptying…"))
            return
        volume = self._volumes.job
        if volume is not None:
            self._status_label.set_text(f"{volume.title}…")
            return

        if tab.model.state in (ScanState.READY, ScanState.ERROR):
            delete_note = self._deletes.take_note()
            if delete_note is not None:
                self._show_status_note(delete_note)
                return
            transfer_note = self._transfers.take_note()
            if transfer_note is not None:
                self._show_status_note(transfer_note)
                return
            trash_note = self._trash.take_note()
            if trash_note is not None:
                self._show_status_note(trash_note)
                return

        if tab.model.state is ScanState.READY and self._startup_issues:
            note = self._startup_issues[0]
            self._startup_issues = ()
            self._show_status_note(note)
            return

        if keep_note and self._note_timeout is not None:
            # The note owns the label until _clear_status_note puts the state
            # back; a counters patch is not a reason to cut it short.
            return

        self._status_label.set_text(
            _status_text(tab.model.state, trash=is_trash_location(tab.path))
        )

    # -- filter -----------------------------------------------------------

    def _on_filter_changed(self, query: FilterQuery) -> None:
        """A control in the filter bar changed: apply it to the active tab."""
        tab = self._active_tab
        if tab is None:
            return
        if tab.set_filter(
            text=query.text,
            mode=query.mode,
            case_sensitive=query.case_sensitive,
        ):
            # The match count belongs to the next render; the folder counters
            # stay as they are (they describe the directory, not the query).
            self._update_filter_count(tab)

    def _on_tab_filter(self, tab: DirectoryTab) -> None:
        """The tab re-rendered its hits: update only the count label."""
        if tab is self._active_tab:
            self._update_filter_count(tab)
            self._sync_outline()

    def _on_tab_selection(self, tab: DirectoryTab) -> None:
        """The active tab's selection changed: mirror it into the bottom panel."""
        if tab is self._active_tab:
            self._sync_selection_panel()

    def _on_remove_from_selection(self, path: str) -> None:
        """The «Выделение» list's row menu took one object out of the set.

        The tab owns the set, so the listing's outline, the tab label and the
        list follow from that one change.
        """
        tab = self._active_tab
        if tab is not None:
            tab.deselect(path)

    def _sync_selection_panel(self) -> None:
        """Hand the active tab's selected objects to the «Выделение» tab.

        The bottom panel shows one tab at a time and the selection belongs to
        the active tab; a tab switch or a navigation swaps the list with it.
        """
        tab = self._active_tab
        entries = tuple(tab.selected_entries()) if tab is not None else ()
        self._selection_panel.update(
            entries,
            folder_size_enabled=(tab.folder_size_enabled if tab is not None else False),
        )
        self._bottom.update_selection(len(entries))

    def _sync_filter_controls(self, tab: DirectoryTab) -> None:
        """Mirror the tab's query into the toolbar after a switch or navigation."""
        self._filter_bar.set_query(tab.filter)
        self._update_filter_count(tab)

    def _update_filter_count(self, tab: DirectoryTab) -> None:
        counters = tab.model.counters()
        self._filter_bar.set_match_count(
            tab.filter_match_count, counters.folders + counters.files
        )

    def _on_outline_select(self, key: str) -> None:
        """An outline row was clicked: reveal its group in the active tab."""
        tab = self._active_tab
        if tab is not None:
            tab.reveal_group(key)

    def _sync_outline(self) -> None:
        """Rebuild the outline popover from the active tab's last render.

        The rows follow the listing (design/group-outline.md §2): the cache
        lets a status refresh skip a rebuild, and a listing without groups hides
        the trigger through ``set_groups``.
        """
        tab = self._active_tab
        groups = tab.outline_groups() if tab is not None else ()
        if groups == self._outline_groups:
            return

        self._outline_groups = groups
        self._outline.set_groups(groups)

    def _update_status_device(self) -> None:
        """Show the active directory's filesystem: free space and device node."""
        tab = self._active_tab
        if tab is None:
            return

        path = tab.path
        if is_trash_location(path):
            self._status_mount_path = None
            self._status_mount = None
            self._status_free.set_visible(False)
            self._status_device.set_visible(False)
            self._status_sep.set_visible(False)
            return

        changed_path = path != self._status_mount_path
        if changed_path:
            self._status_mount_path = path
            self._status_mount = mount_for(path)

        # A background patch calls this several times a second; statvfs on a
        # hung network mount would block the main loop. The device is cached
        # per path and the free space is re-read at most once per second.
        now = time.monotonic()
        if changed_path or now - self._status_device_at >= _STATUS_DEVICE_SECONDS:
            self._status_device_at = now
            free = free_space(path)
            if free is None:
                self._status_free.set_text("")
                self._status_free.set_visible(False)
            else:
                self._status_free.set_text(
                    _("%(free)s free") % {"free": format_size(free)}
                )
                self._status_free.set_visible(True)

        device = self._status_mount.short_name if self._status_mount else ""
        self._status_device.set_text(device)
        self._status_device.set_visible(bool(device))
        self._status_sep.set_visible(bool(device) and self._status_free.get_visible())

    def _on_close_request(self, *_args: object) -> bool:
        self._closing = True
        self._volumes.close()
        self._trash.close()
        self._left.close()

        if self._note_timeout is not None:
            GLib.source_remove(self._note_timeout)
            self._note_timeout = None
        self._bookmarks.close()
        self._trash.close()
        self._deletes.close()
        self._transfers.close()
        self._creates.close()
        self._renames.close()
        self._view_panel.close()
        if self._thumbnails is not None:
            self._thumbnails.close()
        self._save_settings()

        for tab in self._tabs:
            tab.close()
        return False

    def _save_settings(self) -> None:
        tab = self._active_tab
        if tab is None:
            return

        self._window_geometry = read_geometry(self, self._window_geometry)
        if not self._settings_store.save(
            tab.persisted_view_settings,
            self._column_widths,
            self._panel_state(),
            self._theme,
            self._file_icons,
            self._folder_icons,
            self._low_space_gib,
            self._places_state,
            self._startup_directory,
            self._last_directory,
            window=self._window_geometry,
            folder_size_enabled=self._folder_size_enabled,
            folder_size_depth=self._folder_size_depth,
            language=self._language,
        ):
            _LOG.warning("cannot save the window state; the session keeps it")
            self._journal.record(
                Level.WARNING,
                "settings",
                _("Failed to save settings"),
                _("changes will only stay in memory"),
            )

    def _hairline(self, *, strong: bool = False) -> Gtk.Box:
        line = Gtk.Box()
        line.add_css_class("hairline")
        if strong:
            line.add_css_class("strong")
        line.set_size_request(-1, 1)
        return line
