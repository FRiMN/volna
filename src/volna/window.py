"""GTK4 main window for Volna (design direction C: Dolphin x JetBrains).

The window owns dynamic directory tabs and the toolbar: main menu, navigation,
display mode stub and the path widget (dropdown + inline editing). The right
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
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from enum import Enum
from functools import partial
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")

from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from .appearance import ThemeManager  # noqa: E402
from .bookmarks import BookmarkBook  # noqa: E402
from .bookmarks_store import BookmarkStore, MemoryBookmarkStore  # noqa: E402
from .core import Event, ScanState  # noqa: E402
from .devices import Mount, free_space, mount_for  # noqa: E402
from .devices_watch import DeviceWatcher  # noqa: E402
from .display import (  # noqa: E402
    BOTTOM_MAX_HEIGHT,
    BOTTOM_MIN_HEIGHT,
    BUILTIN_PRESETS,
    DEFAULT_CAPABILITIES,
    DEFAULT_FILE_ICONS,
    DEFAULT_FOLDER_ICONS,
    DEFAULT_LOW_SPACE_THRESHOLD,
    DEFAULT_PRESET_ID,
    DEFAULT_STARTUP_DIRECTORY,
    DEFAULT_THEME,
    LEFT_MAX_WIDTH,
    LEFT_MIN_WIDTH,
    LEFT_SECTIONS,
    ColumnWidths,
    FileIcons,
    FolderIcons,
    MemoryPresetStore,
    PanelState,
    PlacesState,
    Preset,
    PresetBook,
    PresetError,
    PresetStore,
    StartupDirectory,
    Theme,
    ViewCapabilities,
    ViewSettings,
    ViewSettingsStore,
    settings_fields,
)
from .files.delete import (  # noqa: E402
    DeleteKind,
    DeleteResult,
    DeleteTarget,
    delete_summary,
    delete_targets,
    delete_title,
)
from .files.dialog import FileDeleteDialog  # noqa: E402
from .filter_bar import FilterBar  # noqa: E402
from .filtering import FilterQuery  # noqa: E402
from .geometry import edge_at as geometry_edge_at  # noqa: E402
from .glyph import adapt_icon, icon, icon_path  # noqa: E402
from .journal import Journal, Level, MemoryJournalStore  # noqa: E402
from .journal_panel import JournalPanel  # noqa: E402
from .launch import Launcher, LaunchKind  # noqa: E402
from .launch import activate as launch_entry  # noqa: E402
from .operations import Operation, OperationBook, OperationState  # noqa: E402
from .operations_panel import OperationsPanel  # noqa: E402
from .places import Place, read_places  # noqa: E402
from .sections import (  # noqa: E402
    BookmarksSection,
    DevicesSection,
    FilesSection,
    HistorySection,
    LeftAction,
    LeftSection,
    NetworkSection,
    PlacesSection,
)
from .settings_window import SettingsWindow  # noqa: E402
from .size import px, to_base  # noqa: E402
from .splitter import PanelSplitter  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .thumbnails import Thumbnailer  # noqa: E402
from .trash import TRASH_LOCATION, TRASH_URI, is_trash_location  # noqa: E402
from .trash.dialog import EmptyTrashDialog, RestoreDialog  # noqa: E402
from .trash.empty import EmptyResult, empty_summary, empty_trash  # noqa: E402
from .trash.restore import (  # noqa: E402
    RestoreOutcome,
    RestoreResult,
    RestoreTarget,
    original_path,
    restore_summary,
    restore_targets,
    restore_title,
)
from .view_panel import ViewPanel  # noqa: E402
from .view_panel.preset_dialogs import (  # noqa: E402
    DeleteDialog,
    RenameDialog,
    SaveDialog,
)
from .view_panel.presets import PresetsSection  # noqa: E402
from .views.format import format_counters, format_size  # noqa: E402
from .views.item import ListingItem  # noqa: E402
from .volumes import (  # noqa: E402
    MOUNT_CANCELLED,
    STOP_CANCELLED,
    UNMOUNT_CANCELLED,
    find_mounted_volume,
    find_volume,
    mount_volume,
    stop_drive,
    stoppable_drive_mounts,
    unmount_volume,
)
from .watching import WatchFactory  # noqa: E402
from .widgets import (  # noqa: E402
    dismiss_on_outside_click,
    hbox,
    icon_button,
    icon_stub,
    label,
    vbox,
)

_POINTER_CURSOR = Gdk.Cursor.new_from_name("pointer", None)

# Header areas without a control: Gtk.WindowHandle may open the window menu
# there (issue #20). Every other header widget is a control and must not.
_TITLEBAR_FREE = "volna-titlebar-free"

# The status bar's free-space query is a statvfs call; live refresh can invoke
# the status update several times a second, so the device block is refreshed at
# this floor instead. Navigation to another filesystem refreshes immediately.
_STATUS_DEVICE_SECONDS = 1.0

_LOG = logging.getLogger("volna.window")


class _TrashJob(Enum):
    RESTORE = "restore"
    EMPTY = "empty"


@dataclass(frozen=True, slots=True)
class _DeleteRequest:
    """One queued delete: the operation row and the work it stands for."""

    operation_id: int
    targets: tuple[DeleteTarget, ...]
    directory: Path
    permanent: bool


@dataclass(frozen=True, slots=True)
class _RestoreRequest:
    """One queued restore: the operation row and the trash tab that asked."""

    operation_id: int
    targets: tuple[RestoreTarget, ...]
    source_tab: DirectoryTab | None


def _downloads_path() -> Path:
    home = Path.home()
    for name in ("Загрузки", "Downloads"):
        candidate = home / name
        if candidate.is_dir():
            return candidate
    return home / "Downloads"


def _launch_detail(path: Path, reason: str) -> str:
    """The journal's technical field: the full path and the reason, if any."""
    return f"{path}: {reason}" if reason else str(path)


def _status_text(state: ScanState, *, trash: bool = False) -> str:
    if state is ScanState.SCANNING:
        return "Сканирование…"
    if state is ScanState.ERROR:
        return (
            "Не удалось прочитать корзину" if trash else "Не удалось прочитать каталог"
        )
    return "Готово."


def make_clickable(widget: Gtk.Widget, callback: Callable[[], None]) -> None:
    gesture = Gtk.GestureClick()
    gesture.set_button(1)
    gesture.connect("released", lambda *_args: callback())
    widget.add_controller(gesture)
    widget.set_cursor(_POINTER_CURSOR)


def titlebar_free_space(widget: Gtk.Widget) -> Gtk.Widget:
    """Mark an empty part of the header that keeps the window menu (#20)."""
    widget.add_css_class(_TITLEBAR_FREE)
    return widget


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


def vertical_separator() -> Gtk.Box:
    separator = Gtk.Box()
    separator.add_css_class("volna-sep")
    separator.set_size_request(1, px(20))
    separator.set_valign(Gtk.Align.CENTER)
    separator.set_margin_start(px(6))
    separator.set_margin_end(px(6))
    return separator


def nav_button(
    name: str,
    tooltip: str,
    callback: Callable[[], None],
) -> Gtk.Button:
    """Toolbar navigation button: a hit area around one glyph."""
    return icon_button(name, tooltip, callback)


class _PathMenu(Gtk.Popover):
    """The path field's popover shell: a bordered box of menu rows.

    Shared by the left-click navigation dropdown and the right-click context
    menu; each subclass fills the box with its own rows.
    """

    def __init__(self) -> None:
        super().__init__()
        self.add_css_class("volna-menu")
        self.set_has_arrow(False)

        self._items = vbox(px(2))
        self._items.add_css_class("volna-menu-box")
        self.set_child(self._items)

    def _clear(self) -> None:
        child = self._items.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._items.remove(child)
            child = following

    def add(self, item: Gtk.Widget) -> None:
        self._items.append(item)

    @property
    def items(self) -> Gtk.Box:
        return self._items

    def visible(self) -> bool:
        return self.get_visible()


class PathNavMenu(_PathMenu):
    """The path field's left-click dropdown: a list of known locations.

    Owns the chevron trigger; fills the popover on open and navigates the
    active tab when a row is chosen.
    """

    def __init__(
        self,
        *,
        known_paths: Callable[[], list[Path]],
        current_path: Callable[[], Path | None],
        on_select: Callable[[Path], None],
    ) -> None:
        super().__init__()
        self._known_paths = known_paths
        self._current_path = current_path
        self._on_select = on_select

        self._button = Gtk.MenuButton()
        self._button.add_css_class("volna-path-menu")
        self._button.set_valign(Gtk.Align.CENTER)
        self._button.set_tooltip_text("Перейти к пути")
        self._button.set_child(icon("down", px(16), dim=True))
        self._button.set_popover(self)
        self.connect("show", lambda *_args: self.fill())

    @property
    def button(self) -> Gtk.MenuButton:
        return self._button

    def fill(self) -> None:
        self._clear()
        current = self._current_path()
        for path in self._known_paths():
            self.add(self._row(path, path == current))

    def _row(self, path: Path, is_current: bool) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.add_css_class("volna-path-item")
        button.set_tooltip_text(str(path))
        if is_current:
            button.add_css_class("is-current")

        row = hbox(px(8))
        check_slot = Gtk.Box()
        check_slot.set_size_request(px(16), px(16))
        if is_current:
            check_slot.append(icon("check", px(16)))
        row.append(check_slot)
        path_label = label(str(path), "volna-menu-label", ellipsize=True)
        path_label.set_hexpand(True)
        path_label.set_max_width_chars(48)
        row.append(path_label)
        button.set_child(row)
        button.connect(
            "clicked", lambda _button, target=path: self._on_row_clicked(target)
        )
        return button

    def _on_row_clicked(self, path: Path) -> None:
        self.close()
        self._on_select(path)

    def open(self) -> None:
        self._button.set_active(True)

    def close(self) -> None:
        if self._button.get_active():
            self._button.set_active(False)


class PathContextMenu(_PathMenu):
    """The path field's right-click menu: copy the current path.

    Anchored to the location widget; the single row copies the active tab's
    path, not the ellipsized label.
    """

    def __init__(
        self,
        anchor: Gtk.Widget,
        *,
        on_copy: Callable[[], None],
    ) -> None:
        super().__init__()
        self.set_parent(anchor)
        self._on_copy = on_copy

        self.add(self._row())

    def _row(self) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.set_tooltip_text("Скопировать текущий путь")

        row = hbox(px(8))
        row.append(label("Копировать путь", "volna-menu-label"))
        button.set_child(row)
        button.connect("clicked", lambda *_args: self._on_row_clicked())
        return button

    def _on_row_clicked(self) -> None:
        self.popdown()
        self._on_copy()

    def popup_at(self, x: float, y: float) -> None:
        # Point the menu at the press: a popover anchored to a widget floats
        # near that widget, so aim it at the exact cursor rather than the anchor.
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self.set_pointing_to(rect)
        self.popup()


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
    startup_directory: StartupDirectory = DEFAULT_STARTUP_DIRECTORY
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
    bookmark_store: BookmarkStore | None = None
    journal: Journal | None = None
    theme_manager: ThemeManager | None = None
    thumbnails: Thumbnailer | None = None
    watch_factory: WatchFactory | None = None
    launcher: Launcher | None = None
    restorer: Restorer | None = None
    emptier: Emptier | None = None
    deleter: Deleter | None = None
    trash_probe: TrashProbe | None = None
    trash_uri: str = TRASH_URI


class MainWindow(Gtk.ApplicationWindow):
    """Main Volna window: chrome, header band, empty panels."""

    _toolbar_height = px(40)
    _window_button_width = px(40)

    def __init__(
        self,
        *,
        snapshot: WindowSnapshot,
        services: WindowServices,
        application: Gtk.Application | None = None,
    ) -> None:
        super().__init__(application=application)
        self.set_title("Волна")
        self.set_decorated(False)
        self.set_default_size(px(1440), px(900))
        self.set_size_request(px(900), px(600))
        self.set_resizable(True)
        self.add_css_class("volna-window")

        self._tabs: list[DirectoryTab] = []
        self._tab_widgets: dict[DirectoryTab, Gtk.Box] = {}
        self._tab_close_buttons: dict[DirectoryTab, Gtk.Button] = {}
        self._tab_title_labels: dict[DirectoryTab, Gtk.Label] = {}
        self._tab_icons: dict[DirectoryTab, Gtk.Image] = {}
        self._tab_menu: Gtk.Popover | None = None
        self._active_tab: DirectoryTab | None = None
        self._note_timeout: int | None = None
        self._capabilities = snapshot.capabilities
        # Panel layout is window state, not a view setting: it comes from the
        # last run with the last view (D36, D36b). A file without the key opens
        # both panels on «Места» (design/spec 05 §14). The history entries stay
        # session state (D31): the section is restored, not its contents.
        panels = snapshot.panels.normalized()
        self._left_section = panels.left_section
        self._left_open = panels.left_open
        self._rail_buttons: dict[str, Gtk.Button] = {}
        # «Места» is a fixed registry: the rows and their order are policy,
        # the file only names the hidden ones. ``places`` is injectable so a
        # test does not depend on this machine's XDG directories.
        self._places = (
            tuple(snapshot.places) if snapshot.places is not None else read_places()
        )
        self._places_state = snapshot.places_state
        # The reveal animates the editor's width; the active view holds its
        # reflow until the transition settles (see _set_left_open).
        self._reflow_tab: DirectoryTab | None = None
        self._reflow_timeout: int | None = None
        self._bottom_open = panels.bottom_open
        # Panel sizes are device pixels while the window lives and compact-grid
        # px in the file (design/decisions/panels/panel-sizes.md). A drag
        # remembers its starting size, so the pointer offset maps directly.
        self._left_width = px(panels.left_width)
        self._bottom_height = px(panels.bottom_height)
        self._left_drag_start: int | None = None
        self._bottom_drag_start: int | None = None
        self._left_splitter = PanelSplitter(
            Gtk.Orientation.HORIZONTAL,
            on_begin=self._on_left_splitter_begin,
            on_update=self._on_left_splitter_update,
            on_end=self._on_left_splitter_end,
            tooltip="Изменить ширину левой панели",
        )
        self._left_splitter.set_visible(self._left_open)
        self._left_splitter.set_resizable(self._left_open)
        self._bottom_splitter = PanelSplitter(
            Gtk.Orientation.VERTICAL,
            on_begin=self._on_bottom_splitter_begin,
            on_update=self._on_bottom_splitter_update,
            on_end=self._on_bottom_splitter_end,
            tooltip="Изменить высоту нижней панели",
        )
        self._bottom_splitter.set_resizable(self._bottom_open)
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
        # «Папка при запуске» is application-wide: the settings window flips
        # it and the choice is persisted with the window state
        # (product/startup-directory.md).
        self._startup_directory = snapshot.startup_directory
        # «Последняя папка» remembers the last real directory; the virtual
        # trash is not one, so closing there keeps the previous path instead of
        # erasing it (product/startup-directory.md).
        self._last_directory: str | None = None
        self._theme_manager = services.theme_manager
        self._startup_issues = snapshot.issues
        self._launcher = services.launcher or launch_entry
        self._restorer = services.restorer or restore_targets
        self._emptier = services.emptier or empty_trash
        self._deleter = services.deleter or delete_targets
        self._trash_probe = services.trash_probe
        self._trash_uri = services.trash_uri
        # ``None`` disables live refresh (direct window tests); the composition
        # root passes the Gio factory, like it does for the trash probe.
        self._watch_factory = services.watch_factory
        # One generator for the whole application: every tab and both views
        # share its queue and its cached previews (R-COMPOSE).
        self._thumbnails = services.thumbnails
        self._trash_job: _TrashJob | None = None
        # Listing deletes have their own job: a trash restore/empty and a file
        # delete are independent operations with independent status text.
        self._file_job = False
        self._file_note: str | None = None
        self._trash_has_items: bool | None = None
        self._trash_probe_running = False
        self._trash_probe_pending = False
        self._trash_probe_generation = 0
        self._trash_icon_name = "trash"
        self._trash_monitor: Gio.FileMonitor | None = None
        self._trash_refresh_timeout: int | None = None
        self._closing = False
        # The operation owns the credential dialog of a volume being mounted;
        # keep the Python wrapper alive until its callback has run. The mount
        # itself is one row of «Операции», and its cancellable is its stop hook
        # (design/decisions/panels/operations-mount.md).
        self._volume_operation: Gtk.MountOperation | None = None
        self._volume_job: Operation | None = None
        self._volume_cancellable: Gio.Cancellable | None = None
        self._volume_reply_status = ""
        self._volume_unmount_path: Path | None = None
        self._volume_stop_paths: tuple[Path, ...] = ()
        self._trash_note: str | None = None
        self._journal = services.journal or Journal(MemoryJournalStore())
        self._preset_store = services.preset_store or MemoryPresetStore()
        preset_document = self._preset_store.load()
        self._bookmark_store = services.bookmark_store or MemoryBookmarkStore()
        bookmark_document = self._bookmark_store.load()
        self._startup_issues = (
            snapshot.issues + preset_document.issues + bookmark_document.issues
        )
        for issue in self._startup_issues:
            self._journal.record(Level.WARNING, "settings", issue)
        self._presets = PresetBook(preset_document.presets)
        self._bookmarks = BookmarkBook(bookmark_document.bookmarks)
        initial_preset = self._presets.preset_for(
            self._initial_settings, snapshot.capabilities
        )
        self._presets.select(initial_preset.id if initial_preset is not None else None)
        self._presets_section = PresetsSection(self)
        self._save_dialog = SaveDialog(self)
        self._rename_dialog = RenameDialog(self)
        self._delete_dialog = DeleteDialog(self)
        self._file_delete_dialog = FileDeleteDialog(self)
        self._restore_dialog = RestoreDialog(self)
        self._empty_dialog = EmptyTrashDialog(self)
        self._settings_window: SettingsWindow | None = None
        self._guarded_popovers: set[Gtk.Popover] = set()
        self._view_panel = self._create_view_panel()
        self._journal_panel = JournalPanel(
            self._journal, parent=self, on_message=self._show_status_note
        )
        # Operations outlive one status note: the bottom panel lists the
        # delete queue while the status bar keeps its single-line result.
        self._operations = OperationBook()
        self._operations_panel = OperationsPanel(self._operations)
        self._delete_queue: deque[_DeleteRequest] = deque()
        self._restore_queue: deque[_RestoreRequest] = deque()
        self._bottom_view = "ops"

        self._install_actions()
        self.set_child(self._content())
        self._install_popover_guard()
        self.connect("close-request", self._on_close_request)
        self._open_tab(
            Path(snapshot.start_path)
            if snapshot.start_path is not None
            else Path.home()
        )
        self._install_trash_monitor()
        self._start_trash_probe()

    # -- chrome -------------------------------------------------------

    def _toolbar(self) -> Gtk.Box:
        bar = hbox(px(8))
        bar.add_css_class("volna-toolbar")
        # Gaps between the controls are the header's free space (issue #20).
        bar.add_css_class(_TITLEBAR_FREE)
        bar.set_size_request(-1, px(40))

        bar.append(self._main_menu_button())
        bar.append(titlebar_free_space(vertical_separator()))

        navigation = hbox(px(2))
        self._back_button = nav_button("back", "Назад", self._go_back)
        self._fwd_button = nav_button("fwd", "Вперёд", self._go_forward)
        self._up_button = nav_button("up", "В родительскую папку", self._go_up)
        navigation.append(self._back_button)
        navigation.append(self._fwd_button)
        navigation.append(self._up_button)
        bar.append(navigation)
        bar.append(titlebar_free_space(vertical_separator()))

        bar.append(self._view_panel.trigger())
        bar.append(self._path_widget())

        spacer = titlebar_free_space(Gtk.Box())
        spacer.set_size_request(px(8), -1)
        bar.append(spacer)

        bar.append(icon_button("gear", "Настройки", self._open_settings))
        bar.append(titlebar_free_space(vertical_separator()))
        bar.append(self._window_controls())

        return bar

    def _main_menu_button(self) -> Gtk.MenuButton:
        button = Gtk.MenuButton()
        button.add_css_class("volna-icon")
        button.add_css_class("volna-menu-button")
        button.set_size_request(px(32), px(32))
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text("Главное меню")
        button.set_child(icon("menu", px(20)))
        self._menu_button = button
        self._menu_popover = self._main_menu()
        # A tooltip on the trigger would hang over the open menu: drop it while
        # the menu is shown and restore it on close.
        self._menu_popover.connect(
            "show", lambda *_args: self._menu_button.set_tooltip_text(None)
        )
        self._menu_popover.connect(
            "closed", lambda *_args: self._menu_button.set_tooltip_text("Главное меню")
        )
        button.set_popover(self._menu_popover)
        return button

    def _main_menu(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)

        items = vbox(px(2))
        items.add_css_class("volna-menu-box")
        items.append(self._menu_item("Новая вкладка", "win.new-tab", shortcut="Ctrl+T"))
        items.append(
            self._menu_item(
                "Добавить в закладки", "win.bookmark-add", shortcut="Ctrl+B"
            )
        )
        items.append(self._menu_item("Обновить", "win.reload", shortcut="Ctrl+R"))
        items.append(self._menu_separator())
        self._close_menu_item = self._menu_item(
            "Закрыть вкладку", "win.close-tab", shortcut="Ctrl+W"
        )
        items.append(self._close_menu_item)

        popover.set_child(items)
        return popover

    def _menu_item(
        self, text: str, action: str, *, shortcut: str | None = None
    ) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.set_action_name(action)
        button.connect("clicked", lambda *_args: self._menu_popover.popdown())

        row = hbox(px(8))
        row.append(label(text, "volna-menu-label"))
        if shortcut is not None:
            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            row.append(spacer)
            row.append(label(shortcut, "volna-menu-shortcut"))
        button.set_child(row)
        return button

    def _menu_separator(self) -> Gtk.Box:
        separator = Gtk.Box()
        separator.add_css_class("volna-menu-sep")
        separator.set_size_request(-1, 1)
        return separator

    def _create_view_panel(self) -> ViewPanel:
        return ViewPanel(
            settings=self._current_view_settings,
            update=self._update_view_settings,
            capabilities=self._capabilities,
            presets=self._presets_section,
        )

    # -- presets (PresetActions) ------------------------------------------

    def visible_presets(self) -> tuple[Preset, ...]:
        return self._presets.presets()

    def active_preset(self) -> Preset | None:
        """The preset the field names: the selection first, then any match.

        Two presets can hold the same snapshot (a custom copy of a built-in);
        the one the user picked must win over the first one in the list.
        """
        settings = self._current_view_settings()
        applied = self._presets.applied(settings, self._capabilities)
        if applied is not None:
            return applied

        return self._presets.preset_for(settings, self._capabilities)

    def apply_preset(self, preset_id: str) -> None:
        preset = self._presets.find(preset_id)
        tab = self._active_tab
        if preset is None or tab is None:
            return

        self._update_view_settings(**settings_fields(preset.settings))
        self._presets.select(preset_id)
        self._view_panel.sync()

    def open_rename_dialog(self, preset_id: str) -> None:
        preset = self._presets.find(preset_id)
        if preset is None or preset.builtin:
            return

        self._rename_dialog.open(
            preset.name,
            on_save=lambda name: self._rename_preset(preset_id, name),
            on_done=self._panel_restore(),
        )

    def close_panel(self) -> None:
        self._view_panel.close()

    def _rename_preset(self, preset_id: str, name: str) -> str | None:
        try:
            renamed = self._presets.rename(preset_id, name)
        except PresetError as exc:
            return str(exc)

        self._view_panel.sync()
        self._report_preset_saved(f"Пресет переименован: {renamed.name}")
        return None

    def open_save_dialog(self) -> None:
        current = self._current_view_settings()
        active = self._presets.preset_for(current, self._capabilities)
        suggested = f"{active.name} (копия)" if active is not None else "Мой вид"
        existing = [preset.name for preset in self._presets.presets()]
        self._save_dialog.open(
            suggested,
            existing,
            on_save=lambda name: self._save_preset(name, current),
            on_done=self._panel_restore(),
        )

    def _save_preset(self, name: str, settings: ViewSettings) -> str | None:
        try:
            saved = self._presets.save(name, settings)
        except PresetError as exc:
            return str(exc)

        self._view_panel.sync()
        self._report_preset_saved(f"Пресет сохранён: {saved.name}")
        return None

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
            if popover is not self._view_panel.popover:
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
                startup_directory=self._startup_directory,
                on_startup_directory_change=self._apply_startup_directory,
                places=self._places,
                places_state=self._places_state,
                on_place_change=self._apply_place_visibility,
                on_place_group_change=self._apply_place_group,
            )
        else:
            self._settings_window.sync(
                self._theme,
                self._file_icons,
                self._folder_icons,
                self._places_state,
                low_space_gib=self._low_space_gib,
                startup_directory=self._startup_directory,
            )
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
        section = self._sections.get("devices")
        if isinstance(section, DevicesSection):
            section.panel.set_low_space_threshold(gib)
            section.refresh(self._active_tab)
        if self._active_tab is not None:
            self._save_settings()

    def _apply_startup_directory(self, mode: StartupDirectory) -> None:
        """Remember the startup choice and persist it immediately."""
        if mode == self._startup_directory:
            return

        self._startup_directory = mode
        _LOG.info("startup directory: %s", mode.value)
        if self._active_tab is not None:
            self._save_settings()

    def _apply_place_visibility(self, place_id: str, visible: bool) -> None:
        """Show or hide one «Места» row and persist the choice immediately."""
        state = self._places_state.with_visible(place_id, visible)
        if state == self._places_state:
            return

        self._places_state = state
        _LOG.info("place %s: %s", place_id, "shown" if visible else "hidden")
        self._places_section.set_state(state)
        if self._active_tab is not None:
            self._save_settings()

    def _apply_place_group(self, group_id: str, enabled: bool) -> None:
        """Switch an optional «Места» group and persist the choice immediately."""
        state = self._places_state.with_group(group_id, enabled)
        if state == self._places_state:
            return

        self._places_state = state
        _LOG.info("place group %s: %s", group_id, "shown" if enabled else "hidden")
        self._places_section.set_state(state)
        if self._active_tab is not None:
            self._save_settings()

    def open_delete_dialog(self, preset_id: str) -> None:
        preset = self._presets.find(preset_id)
        if preset is None or preset.builtin:
            return

        self._delete_dialog.open(
            preset.name,
            on_confirm=lambda: self._delete_preset(preset_id),
            on_done=self._panel_restore(),
        )

    def _delete_preset(self, preset_id: str) -> None:
        preset = self._presets.find(preset_id)
        if preset is None:
            return

        was_selected = self._presets.delete(preset_id)
        if was_selected:
            self._presets.select(DEFAULT_PRESET_ID)
            default = BUILTIN_PRESETS[0]
            self._update_view_settings(**settings_fields(default.settings))

        self._view_panel.sync()
        self._report_preset_saved(f"Пресет удалён: {preset.name}")

    def _panel_restore(self) -> Callable[[], None]:
        """Close the panel for a dialog and hand it back when the dialog ends.

        The popover holds a grab, so an open dialog could not take keyboard
        focus. The preset menu is restored too: the action came from a row in
        it. The menu is a child popover, so it waits for the panel to be shown.
        """
        menu_was_open = self._presets_section.menu_open
        self._view_panel.close()

        def restore() -> None:
            self._view_panel.open()
            if menu_was_open:
                GLib.idle_add(self._reopen_preset_menu)

        return restore

    def _reopen_preset_menu(self) -> bool:
        self._presets_section.open_menu()
        return False

    def _persist_presets(self) -> bool:
        saved = self._preset_store.save(self._presets.custom)
        if not saved:
            _LOG.warning("cannot save presets; they stay in memory")
            self._journal.record(
                Level.WARNING,
                "settings",
                "Не удалось сохранить пресеты",
                "изменения останутся только в памяти",
            )
        return saved

    def _report_preset_saved(self, done: str) -> None:
        """Announce the change, but never claim a write that did not happen."""
        if self._persist_presets():
            self._show_status_note(done)
            return

        self._show_status_note(f"{done} (не сохранено: изменения только в памяти)")

    def _current_view_settings(self) -> ViewSettings:
        tab = self._active_tab
        return tab.view_settings if tab is not None else self._initial_settings

    def _update_view_settings(self, **changes: object) -> bool:
        tab = self._active_tab
        if tab is None:
            return False

        applied = tab.update_view_settings(**changes)
        if applied:
            self._forget_selection_if_manual()
        return applied

    def _on_column_widths(self, widths: ColumnWidths) -> None:
        """A tab dragged a table divider: every tab shares the new layout (D30)."""
        widths = widths.normalized()
        if widths == self._column_widths:
            return

        self._column_widths = widths
        for tab in self._tabs:
            tab.apply_column_widths(widths)

    def _forget_selection_if_manual(self) -> None:
        """A manual change to the snapshot ends the selection (design §18.3)."""
        if self._presets.selected() is None:
            return

        if (
            self._presets.applied(self._current_view_settings(), self._capabilities)
            is None
        ):
            self._presets.clear_selection()

    def _path_widget(self) -> Gtk.Box:
        wrapper = hbox(0)
        wrapper.add_css_class("volna-path")
        wrapper.set_hexpand(True)
        wrapper.set_size_request(-1, px(28))
        wrapper.set_valign(Gtk.Align.CENTER)
        self._path_wrapper = wrapper

        display = hbox(0)
        display.set_hexpand(True)

        location = hbox(px(6))
        location.add_css_class("volna-path-btn")
        location.set_hexpand(True)
        location.set_tooltip_text("Перейти к пути")
        location.append(icon("folder", px(16)))
        self._path_label = label(str(Path.home()), "volna-path-label", ellipsize=True)
        self._path_label.set_hexpand(True)
        location.append(self._path_label)
        self._path_location = location
        self._path_nav_menu = PathNavMenu(
            known_paths=self._nav_known_paths,
            current_path=self._nav_current_path,
            on_select=self._on_path_menu_selected,
        )
        self._path_context_menu = PathContextMenu(
            location, on_copy=self._copy_active_path
        )
        context_gesture = Gtk.GestureClick()
        context_gesture.set_button(3)
        context_gesture.connect("pressed", self._on_path_right_click)
        location.add_controller(context_gesture)
        make_clickable(location, self._open_path_menu)
        display.append(location)
        display.append(self._path_nav_menu.button)

        self._path_edit_button = icon_stub("pencil", tooltip="Изменить путь")
        make_clickable(self._path_edit_button, self._start_path_edit)
        display.append(self._path_edit_button)

        self._path_entry = Gtk.Entry()
        self._path_entry.add_css_class("volna-path-entry")
        self._path_entry.set_hexpand(True)
        self._path_entry.set_tooltip_text("Введите путь и нажмите Enter")
        self._path_entry.connect("activate", self._commit_path_edit)
        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_path_key_pressed)
        self._path_entry.add_controller(key_controller)
        focus_controller = Gtk.EventControllerFocus()
        focus_controller.connect("leave", self._on_path_focus_leave)
        self._path_entry.add_controller(focus_controller)

        self._path_stack = Gtk.Stack()
        self._path_stack.set_hexpand(True)
        self._path_stack.add_named(display, "display")
        self._path_stack.add_named(self._path_entry, "edit")
        wrapper.append(self._path_stack)

        return wrapper

    def _open_path_menu(self) -> None:
        self._set_path_invalid(False)
        self._path_nav_menu.open()

    def _close_path_menu(self) -> None:
        self._path_nav_menu.close()

    def _on_path_right_click(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
    ) -> None:
        del n_press
        # Claim the press: Gtk.WindowHandle would otherwise turn it into the
        # titlebar menu (#20) — the path field is a header control.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

        self._path_context_menu.popup_at(x, y)

    def _copy_active_path(self) -> None:
        """Copy the active tab's path (issue #21), not the ellipsized label."""
        tab = self._active_tab
        if tab is None:
            return

        display = Gdk.Display.get_default()
        if display is None:
            return

        display.get_clipboard().set(tab.location_label)
        self._show_status_note("Путь скопирован")

    def _nav_known_paths(self) -> list[Path]:
        home = Path.home()
        candidates: list[Path] = []
        if self._active_tab is not None:
            candidates.append(self._active_tab.path)
        candidates.extend(
            [home, home / ".cache", _downloads_path(), Path("/home"), Path("/")]
        )

        paths: list[Path] = []
        for path in candidates:
            if is_trash_location(path) or path in paths or not path.is_dir():
                continue
            paths.append(path)
        return paths

    def _nav_current_path(self) -> Path | None:
        tab = self._active_tab
        return tab.path if tab is not None else None

    def _on_path_menu_selected(self, path: Path) -> None:
        self._navigate_active_tab(path)

    def _start_path_edit(self) -> None:
        tab = self._active_tab
        if tab is None:
            return
        self._set_path_invalid(False)
        self._close_path_menu()
        self._path_entry.set_text(tab.location_label)
        self._path_stack.set_visible_child_name("edit")
        if self.get_visible():
            GLib.idle_add(self._focus_path_entry)

    def _focus_path_entry(self) -> bool:
        self._path_entry.grab_focus()
        self._path_entry.select_region(0, -1)
        return False

    def _cancel_path_edit(self) -> None:
        self._path_stack.set_visible_child_name("display")
        if self._active_tab is not None:
            self._path_label.set_text(self._active_tab.location_label)

    def _on_path_key_pressed(
        self,
        _controller: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        _state: Gdk.ModifierType,
    ) -> bool:
        if keyval == Gdk.KEY_Escape:
            self._cancel_path_edit()
            return True
        return False

    def _on_path_focus_leave(self, *_args: object) -> None:
        if self._path_stack.get_visible_child_name() == "edit":
            self._cancel_path_edit()

    def _commit_path_edit(self, entry: Gtk.Entry) -> None:
        # Leave edit mode even if parsing raises: an exception must not strand
        # the path field in a half-open state with the pasted text still active.
        try:
            path = self._parse_path(entry.get_text())
        finally:
            self._cancel_path_edit()
        if path is None:
            self._set_path_invalid(True)
            self._show_status_note("Путь недоступен")
            return
        self._navigate_active_tab(path)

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
        self._set_path_invalid(False)
        if not tab.navigate(path):
            self._path_label.set_text(tab.location_label)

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
            self._show_status_note(f"Запущен: {path.name}")
        elif result.kind is LaunchKind.OPEN_FAILED:
            self._journal.record(
                Level.ERROR,
                "launch",
                f"Не удалось открыть: {path.name}",
                _launch_detail(path, result.detail),
            )
            self._show_status_note(f"Не удалось открыть: {path.name}")
        elif result.kind is LaunchKind.RUN_FAILED:
            self._journal.record(
                Level.ERROR,
                "launch",
                f"Не удалось запустить: {path.name}",
                _launch_detail(path, result.detail),
            )
            self._show_status_note(f"Не удалось запустить: {path.name}")

    def _request_delete(
        self,
        items: Sequence[ListingItem],
        permanent: bool,
    ) -> None:
        """A tab's item menu asks to delete; confirm the irreversible path."""
        source = self._active_tab
        if source is None or not items:
            return
        if is_trash_location(source.path):
            return

        targets = tuple(
            DeleteTarget(Path(item.path), item.name, item.is_dir) for item in items
        )
        # The menu belongs to this listing; a stale row must not delete a path
        # outside the directory the user was looking at.
        if any(target.path.parent != source.path for target in targets):
            return

        if permanent:
            self._file_delete_dialog.open_single(
                name=targets[0].name,
                is_dir=targets[0].is_dir,
                on_confirm=partial(
                    self._start_delete,
                    targets,
                    source.path,
                    permanent,
                ),
            )
            return

        self._start_delete(targets, source.path, permanent)

    def _start_delete(
        self,
        targets: Sequence[DeleteTarget],
        directory: Path,
        permanent: bool,
    ) -> None:
        """Queue one delete as an operation; a second request waits its turn."""
        if self._closing or not targets:
            return

        queued = tuple(targets)
        operation = self._operations.add(
            "trash",
            delete_title(queued),
            total=len(queued),
            detail=os.fspath(directory),
        )
        self._delete_queue.append(
            _DeleteRequest(operation.id, queued, directory, permanent)
        )
        self._pump_delete_queue()

    def _pump_delete_queue(self) -> None:
        if self._file_job or self._closing or not self._delete_queue:
            return

        request = self._delete_queue.popleft()
        self._file_job = True
        self._operations.start(request.operation_id)
        self._update_active_status()
        threading.Thread(
            target=self._run_delete,
            args=(request,),
            name="volna-delete",
            daemon=True,
        ).start()

    def _run_delete(self, request: _DeleteRequest) -> None:
        """Delete one target at a time so the row's counter can move."""
        results: list[DeleteResult] = []
        for index, target in enumerate(request.targets, start=1):
            try:
                results.extend(
                    self._deleter(
                        (target,),
                        request.directory,
                        request.permanent,
                    )
                )
            except Exception as exc:  # noqa: BLE001 — one target, not the batch
                _LOG.exception("delete failed")
                results.append(DeleteResult(target, DeleteKind.FAILED, str(exc)))
            GLib.idle_add(self._on_operation_progress, request.operation_id, index)

        GLib.idle_add(
            self._on_delete_done,
            request.operation_id,
            tuple(results),
            request.directory,
            request.permanent,
        )

    def _on_operation_progress(self, operation_id: int, done: int) -> bool:
        if not self._closing:
            self._operations.progress(operation_id, done)
        return False

    def _on_delete_done(
        self,
        operation_id: int,
        results: Sequence[DeleteResult],
        directory: Path,
        permanent: bool,
    ) -> bool:
        if self._closing:
            return False

        self._file_job = False
        removed = {os.fspath(result.target.path) for result in results if result.done}
        for tab in self._tabs:
            if tab.path == directory:
                tab.forget_entries(removed)

        failures = [result for result in results if not result.done]
        if not failures:
            level = Level.INFO
        elif len(failures) < len(results):
            level = Level.WARNING
        else:
            level = Level.ERROR
        detail = (failures[0].error or "") if len(results) == 1 and failures else ""
        note = delete_summary(results, permanent)
        self._journal.record(level, "files", note, detail)
        if len(results) > 1:
            for result in failures:
                self._journal.record(
                    Level.ERROR,
                    "files",
                    f"Не удалось удалить: {result.target.name}",
                    result.error or "",
                )

        self._finish_delete_operation(operation_id, results, permanent)
        if not permanent:
            self._start_trash_probe()
        self._file_note = note
        self._pump_delete_queue()
        self._update_active_status()
        return False

    def _finish_delete_operation(
        self,
        operation_id: int,
        results: Sequence[DeleteResult],
        permanent: bool,
    ) -> None:
        failures = [result for result in results if not result.done]
        if not results:
            state = OperationState.FAILED
            status = "Не удалось"
        elif not failures:
            state = OperationState.DONE
            status = "Удалено" if permanent else "В корзину"
        elif len(failures) < len(results):
            state = OperationState.PARTIAL
            status = "Частично"
        else:
            state = OperationState.FAILED
            status = "Не удалось"

        detail = "\n".join(result.error or "" for result in failures if result.error)
        self._operations.finish(operation_id, state, status=status, detail=detail)

    def _record_scan_error(self, tab: DirectoryTab, error: BaseException) -> None:
        """One failed read is one journal row; the status bar stays generic."""
        if is_trash_location(tab.path):
            message = "Не удалось прочитать корзину"
        else:
            message = f"Не удалось прочитать каталог: {tab.location_label}"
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

    def _network_error(self, text: str) -> None:
        self._journal.record(Level.ERROR, "network", text)
        self._show_status_note(text)

    def _bookmark_error(self, text: str) -> None:
        """A bookmark change that only reached memory: say so and keep the trace."""
        self._journal.record(
            Level.WARNING,
            "bookmarks",
            text,
            "изменения останутся только в памяти",
        )
        self._show_status_note(text)

    def _on_volumes_changed(self) -> None:
        """The mount table changed: rebuild the rows that show volumes."""
        self._places_section.refresh_devices()
        self._sections["devices"].refresh(self._active_tab)

    def _device_error(self, message: str) -> None:
        """The mount table is unreadable: the page is empty, the journal says why."""
        self._journal.record(
            Level.WARNING, "devices", message, "/proc/mounts недоступен для чтения"
        )

    def _mount_volume(self, volume_id: str) -> None:
        """Start mounting a volume as one row of «Операции», not a silent click.

        ``GVolume.mount`` is asynchronous, but a slow udisks response used to
        look like a dead click: the row now says what the mount waits for and
        its ✕ cancels it through a ``Gio.Cancellable``. The click already chose
        the volume, so an encrypted one only asks for its password in the
        operation dialog. One mount or unmount runs at a time.
        """
        if self._volume_job_busy():
            return

        volume = find_volume(volume_id)
        if volume is None:
            self._show_status_note("Том больше не подключён")
            return

        detail = " · ".join(part for part in (volume.drive, volume.device) if part)
        self._start_volume_job(
            f"Подключение: {volume.label}", detail, reply_status="Монтирование…"
        )
        mount_volume(
            volume_id,
            self._volume_operation,
            self._on_volume_mounted,
            cancellable=self._volume_cancellable,
        )
        self._update_active_status()

    def _unmount_volume(self, path: Path) -> None:
        """Unmount the volume at ``path`` as a cancellable operation.

        The context menu chose the row; a busy mount may still refuse or show
        the operation's own dialog. The tab that sat inside the mount is moved
        to the nearest existing parent afterwards, so it does not point into a
        directory that no longer exists.
        """
        if self._volume_job_busy():
            return

        volume = find_mounted_volume(path)
        if volume is None:
            self._show_status_note("Том уже отключён")
            return

        detail = " · ".join(part for part in (volume.drive, volume.device) if part)
        self._volume_unmount_path = volume.path
        self._start_volume_job(
            f"Отмонтирование: {volume.label}",
            detail,
            reply_status="Отмонтирование…",
        )
        unmount_volume(
            volume.id,
            self._volume_operation,
            self._on_volume_unmounted,
            cancellable=self._volume_cancellable,
        )
        self._update_active_status()

    def _stop_drive(self, path: Path) -> None:
        """Unmount every volume of the drive at ``path`` and cut its power.

        This is what a USB drive needs before the cable is pulled; ``stop``
        also fails on a busy drive, and there is no force. The operation row
        and the status bar work exactly like the mount and unmount ones.
        """
        if self._volume_job_busy():
            return

        target = stoppable_drive_mounts(path)
        if target is None:
            self._show_status_note("Диск не поддерживает безопасное извлечение")
            return

        drive_name, mount_paths = target
        self._start_volume_job(
            f"Извлечение: {drive_name or Path(path).name}",
            "Все тома привода",
            reply_status="Извлечение…",
        )
        self._volume_stop_paths = mount_paths
        stop_drive(
            path,
            self._volume_operation,
            self._on_drive_stopped,
            cancellable=self._volume_cancellable,
        )
        self._update_active_status()

    def _volume_job_busy(self) -> bool:
        if self._volume_job is None:
            return False

        self._show_status_note("Дождитесь завершения операции с томом")
        return True

    def _start_volume_job(self, title: str, detail: str, *, reply_status: str) -> None:
        operation = self._operations.add(
            "drive",
            title,
            total=0,
            detail=detail,
            cancel=self._cancel_volume_job,
        )
        self._operations.start(operation.id)
        self._operations.status(operation.id, "Ожидание ответа")
        self._volume_job = operation
        self._volume_reply_status = reply_status
        self._volume_stop_paths = ()
        self._volume_cancellable = Gio.Cancellable()
        self._volume_operation = Gtk.MountOperation(parent=self)
        self._volume_operation.connect("reply", self._on_mount_reply)

    def _on_mount_reply(
        self, _operation: Gtk.MountOperation, reply: Gio.MountOperationResult
    ) -> None:
        """The credential dialog was answered: the volume work itself starts."""
        if self._volume_job is None or reply != Gio.MountOperationResult.HANDLED:
            return

        self._operations.status(self._volume_job.id, self._volume_reply_status)
        self._update_active_status()

    def _cancel_volume_job(self) -> None:
        """Stop a mount or unmount that waits too long; the callback says so."""
        if self._volume_job is None:
            return

        self._operations.status(self._volume_job.id, "Отмена…")
        if self._volume_cancellable is not None:
            self._volume_cancellable.cancel()
        self._update_active_status()

    def _on_volume_mounted(self, path: Path | None, error: str) -> None:
        operation = self._volume_job
        self._volume_job = None
        self._volume_cancellable = None
        self._volume_operation = None
        if self._closing:
            return

        if operation is not None:
            self._finish_mount_operation(operation, path, error)

        if error:
            self._show_status_note(error)
            if error != MOUNT_CANCELLED:
                self._journal.record(Level.ERROR, "devices", error)
            return

        if path is None or not path.is_dir():
            self._journal.record(Level.ERROR, "devices", "Подключённый том недоступен")
            self._show_status_note("Подключённый том недоступен")
            return

        self._navigate_active_tab(path)
        self._on_volumes_changed()

    def _on_drive_stopped(self, error: str) -> None:
        operation = self._volume_job
        mount_paths = self._volume_stop_paths
        self._volume_job = None
        self._volume_cancellable = None
        self._volume_operation = None
        self._volume_stop_paths = ()
        if self._closing:
            return

        if operation is not None:
            if error == STOP_CANCELLED:
                self._operations.finish(
                    operation.id, OperationState.CANCELLED, status="Отменено"
                )
            elif error:
                self._operations.finish(
                    operation.id,
                    OperationState.FAILED,
                    status="Не удалось",
                    detail=error,
                )
            else:
                self._operations.finish(
                    operation.id,
                    OperationState.DONE,
                    status="Извлечено",
                    detail=", ".join(str(path) for path in mount_paths),
                )

        if error:
            self._show_status_note(error)
            if error != STOP_CANCELLED:
                self._journal.record(Level.ERROR, "devices", error)
            return

        for mount_path in mount_paths:
            self._leave_unmounted(mount_path)
        self._on_volumes_changed()
        self._update_active_status()

    def _on_volume_unmounted(self, error: str) -> None:
        operation = self._volume_job
        mount_path = self._volume_unmount_path
        self._volume_job = None
        self._volume_cancellable = None
        self._volume_operation = None
        self._volume_unmount_path = None
        self._volume_stop_paths = ()
        if self._closing:
            return

        if operation is not None:
            self._finish_unmount_operation(operation, mount_path, error)

        if error:
            self._show_status_note(error)
            if error != UNMOUNT_CANCELLED:
                self._journal.record(Level.ERROR, "devices", error)
            return

        self._leave_unmounted(mount_path)
        self._on_volumes_changed()
        self._update_active_status()

    def _leave_unmounted(self, mount_path: Path | None) -> None:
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

    def _finish_mount_operation(
        self, operation: Operation, path: Path | None, error: str
    ) -> None:
        if error == MOUNT_CANCELLED:
            self._operations.finish(
                operation.id, OperationState.CANCELLED, status="Отменено"
            )
        elif error:
            self._operations.finish(
                operation.id, OperationState.FAILED, status="Не удалось", detail=error
            )
        elif path is None or not path.is_dir():
            self._operations.finish(
                operation.id,
                OperationState.FAILED,
                status="Не удалось",
                detail="Том подключён, но локального пути нет",
            )
        else:
            self._operations.finish(
                operation.id,
                OperationState.DONE,
                status="Подключено",
                detail=str(path),
            )

    def _finish_unmount_operation(
        self, operation: Operation, mount_path: Path | None, error: str
    ) -> None:
        if error == UNMOUNT_CANCELLED:
            self._operations.finish(
                operation.id, OperationState.CANCELLED, status="Отменено"
            )
        elif error:
            self._operations.finish(
                operation.id, OperationState.FAILED, status="Не удалось", detail=error
            )
        else:
            self._operations.finish(
                operation.id,
                OperationState.DONE,
                status="Отмонтировано",
                detail=str(mount_path) if mount_path is not None else "",
            )

    def _remember_directory(self, tab: DirectoryTab) -> None:
        """Keep the last real directory the active tab shows."""
        if tab.path.is_absolute() and not is_trash_location(tab.path):
            self._last_directory = tab.path.as_posix()

    def _on_tab_navigated(self, tab: DirectoryTab) -> None:
        """Mirror a tab's new location in the toolbar (back/forward/up too)."""
        if tab is not self._active_tab:
            return
        self._remember_directory(tab)
        if self._path_stack.get_visible_child_name() == "edit":
            self._cancel_path_edit()
        self._set_path_invalid(False)
        self._path_label.set_text(tab.location_label)
        self._refresh_tab_widget(tab)
        self._sync_filter_controls(tab)
        self._update_editor_bookmark()
        self._update_nav_buttons()
        self._update_active_status()
        # The tree marks the active tab's directory on every switch and
        # navigation, but never expands or scrolls to it (design/decisions/panels/files-active-mark.md).
        self._files_section.set_active(tab)
        section = self._sections[self._left_section]
        if section.follows_tab:
            section.refresh(tab)

    def _update_nav_buttons(self) -> None:
        tab = self._active_tab
        self._back_button.set_sensitive(tab is not None and tab.can_go_back)
        self._fwd_button.set_sensitive(tab is not None and tab.can_go_forward)
        self._up_button.set_sensitive(tab is not None and tab.can_go_up)
        self._files_focus_button.set_sensitive(
            tab is not None and not is_trash_location(tab.path)
        )

    def _refresh_tab_widget(self, tab: DirectoryTab) -> None:
        title = self._tab_title_labels.get(tab)
        if title is not None:
            self._configure_tab_title(title, tab.title)

        tab_icon = self._tab_icons.get(tab)
        if tab_icon is not None:
            tab_icon.set_from_file(str(self._tab_icon_file(tab)))
            tab_icon.set_pixel_size(px(16))
            adapt_icon(tab_icon, tab.icon_name)

        widget = self._tab_widgets.get(tab)
        if widget is not None:
            widget.set_tooltip_text(tab.location_label)

    def _show_status_note(self, text: str) -> None:
        self._status_label.set_text(text)
        if self._note_timeout is not None:
            GLib.source_remove(self._note_timeout)
        self._note_timeout = GLib.timeout_add(2000, self._clear_status_note)

    def _clear_status_note(self) -> bool:
        self._note_timeout = None
        self._set_path_invalid(False)
        self._update_active_status()
        return False

    def _set_path_invalid(self, invalid: bool) -> None:
        if invalid:
            self._path_wrapper.add_css_class("is-invalid")
        else:
            self._path_wrapper.remove_css_class("is-invalid")

    def _window_controls(self) -> Gtk.Box:
        controls = hbox(0)

        minimize = icon_stub(
            "min",
            size=px(40),
            tooltip="Свернуть",
            extra_class="volna-win",
        )
        make_clickable(minimize, self.minimize)

        maximize = icon_stub(
            "max",
            size=px(40),
            tooltip="Развернуть на весь экран",
            extra_class="volna-win",
        )
        make_clickable(maximize, self._toggle_maximize)

        close = icon_stub(
            "close",
            size=px(40),
            tooltip="Закрыть",
            extra_class="volna-win",
        )
        close.add_css_class("volna-win-close")
        make_clickable(close, self.close)

        for button in (minimize, maximize, close):
            controls.append(button)
        return controls

    def _toggle_maximize(self) -> None:
        if self.is_maximized():
            self.unmaximize()
        else:
            self.maximize()

    def _add_resize_handles(self, overlay: Gtk.Overlay) -> None:
        self._resize_overlay = overlay
        self._resize_handles = []
        handles = (
            (
                "nw",
                Gdk.SurfaceEdge.NORTH_WEST,
                "nw-resize",
                Gtk.Align.START,
                Gtk.Align.START,
            ),
            ("n", Gdk.SurfaceEdge.NORTH, "n-resize", Gtk.Align.FILL, Gtk.Align.START),
            (
                "ne",
                Gdk.SurfaceEdge.NORTH_EAST,
                "ne-resize",
                Gtk.Align.END,
                Gtk.Align.START,
            ),
            ("w", Gdk.SurfaceEdge.WEST, "w-resize", Gtk.Align.START, Gtk.Align.FILL),
            ("e", Gdk.SurfaceEdge.EAST, "e-resize", Gtk.Align.END, Gtk.Align.FILL),
            (
                "sw",
                Gdk.SurfaceEdge.SOUTH_WEST,
                "sw-resize",
                Gtk.Align.START,
                Gtk.Align.END,
            ),
            ("s", Gdk.SurfaceEdge.SOUTH, "s-resize", Gtk.Align.FILL, Gtk.Align.END),
            (
                "se",
                Gdk.SurfaceEdge.SOUTH_EAST,
                "se-resize",
                Gtk.Align.END,
                Gtk.Align.END,
            ),
        )
        for name, edge, cursor_name, halign, valign in handles:
            handle = Gtk.Box()
            handle.add_css_class("volna-resize")
            handle.add_css_class(f"volna-resize-{name}")
            handle.set_halign(halign)
            handle.set_valign(valign)
            if halign == Gtk.Align.FILL:
                handle.set_hexpand(True)
                handle.set_size_request(-1, px(6))
            elif valign == Gtk.Align.FILL:
                handle.set_vexpand(True)
                handle.set_size_request(px(6), -1)
            else:
                handle.set_size_request(px(12), px(12))
            cursor = Gdk.Cursor.new_from_name(cursor_name, None)
            if cursor is not None:
                handle.set_cursor(cursor)
            gesture = Gtk.GestureDrag()
            gesture.set_button(1)
            gesture.connect(
                "drag-begin",
                lambda _gesture, px, py, e=edge, h=handle: self._on_resize_drag_begin(
                    e, _gesture, h, px, py
                ),
            )
            handle.add_controller(gesture)
            overlay.add_overlay(handle)
            self._resize_handles.append(handle)

    def _on_resize_drag_begin(
        self,
        edge: Gdk.SurfaceEdge,
        gesture: Gtk.GestureDrag,
        handle: Gtk.Widget,
        press_x: float,
        press_y: float,
    ) -> None:
        # The WM takes the pointer grab for the whole resize operation and GTK
        # never sees the button release. The gesture on the pressed handle can
        # therefore keep the implicit grab and receive the *next* press at
        # coordinates outside its own allocation; route those events instead
        # of starting a bogus resize.
        allocation = handle.get_allocation()
        inside = 0 <= press_x < allocation.width and 0 <= press_y < allocation.height
        if inside:
            self._begin_resize(edge, gesture, handle, press_x, press_y)
            return

        window_x = allocation.x + int(press_x)
        window_y = allocation.y + int(press_y)
        # Keep the handles: the stuck gesture on the handle keeps receiving
        # presses, and routing them here is what makes the window usable again
        # without waiting for a grab release GTK will never see.
        self._dispatch_stuck_press(window_x, window_y, gesture)

    def _dispatch_stuck_press(self, x: int, y: int, gesture: Gtk.GestureDrag) -> None:
        surface = self.get_surface()
        device = gesture.get_current_event_device()
        if surface is None or device is None:
            return
        edge = self._edge_at(x, y)
        if edge is not None:
            surface.begin_resize(
                edge, device, 1, x, y, gesture.get_current_event_time()
            )
            return

        if y >= self._toolbar_height:
            return

        width = self.get_width()
        controls_left = width - 3 * self._window_button_width
        if x >= controls_left:
            index = min(2, (x - controls_left) // self._window_button_width)
            action = (self.minimize, self._toggle_maximize, self.close)[index]
            action()
            return

        surface.begin_move(device, 1, x, y, gesture.get_current_event_time())

    _EDGES = {
        "nw": Gdk.SurfaceEdge.NORTH_WEST,
        "n": Gdk.SurfaceEdge.NORTH,
        "ne": Gdk.SurfaceEdge.NORTH_EAST,
        "w": Gdk.SurfaceEdge.WEST,
        "e": Gdk.SurfaceEdge.EAST,
        "sw": Gdk.SurfaceEdge.SOUTH_WEST,
        "s": Gdk.SurfaceEdge.SOUTH,
        "se": Gdk.SurfaceEdge.SOUTH_EAST,
    }

    def _edge_at(self, x: int, y: int) -> Gdk.SurfaceEdge | None:
        name = geometry_edge_at(x, y, self.get_width(), self.get_height())
        if name is None:
            return None
        return self._EDGES[name]

    def _begin_resize(
        self,
        edge: Gdk.SurfaceEdge,
        gesture: Gtk.GestureDrag,
        handle: Gtk.Widget,
        press_x: float,
        press_y: float,
    ) -> None:
        surface = self.get_surface()
        device = gesture.get_current_event_device()
        if surface is None or device is None:
            return
        allocation = handle.get_allocation()
        surface.begin_resize(
            edge,
            device,
            1,
            allocation.x + int(press_x),
            allocation.y + int(press_y),
            gesture.get_current_event_time(),
        )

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
        if target.has_css_class(_TITLEBAR_FREE):
            return

        # An entry opens its own context menu and claims the press itself;
        # claiming here would hide that menu instead of showing it.
        if _inside_entry(target):
            return

        # The path field shows its own context menu (issue #21) for the same
        # reason: the location widget claims the press in its bubble handler.
        if _inside(target, self._path_location):
            return

        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    # -- body ---------------------------------------------------------

    def _content(self) -> Gtk.Overlay:
        root = vbox(0)
        window_handle = Gtk.WindowHandle()
        window_handle.set_child(self._toolbar())
        self._install_titlebar_right_click(window_handle)
        root.append(window_handle)
        root.append(self._hairline())
        root.append(self._app_body())
        root.append(self._hairline())
        root.append(self._statusbar())

        overlay = Gtk.Overlay()
        overlay.set_child(root)
        self._add_resize_handles(overlay)
        return overlay

    def _app_body(self) -> Gtk.Box:
        body = hbox(0)
        body.set_vexpand(True)

        body.append(self._rail())

        center = vbox(0)
        center.set_hexpand(True)
        center.set_vexpand(True)
        center.append(self._header_band())
        center.append(self._hairline(strong=True))
        center.append(self._workspace())
        center.append(self._bottom_window())
        self._bottom_splitter.attach(center)
        body.append(center)

        return body

    def _header_band(self) -> Gtk.Box:
        band = hbox(0)
        band.add_css_class("volna-band")
        band.set_size_request(-1, px(40))

        left = Gtk.CenterBox()
        left.add_css_class("volna-panel-header")
        left.set_size_request(self._left_width, -1)

        # The title only names the section: collapsing the panel is the job of
        # the rail and the hide button, so the title carries no action and no
        # chevron promising one.
        self._left_title_label = label(
            LEFT_SECTIONS[self._left_section], "volna-panel-title-label"
        )
        left.set_start_widget(self._left_title_label)

        left_actions = hbox(px(8))
        self._files_focus_button = icon_button(
            "locate",
            "Показать активный каталог в дереве",
            self._focus_active_directory,
        )
        left_actions.append(self._files_focus_button)
        self._left_hide_button = icon_button(
            "min", "Скрыть панель", self._hide_left_panel
        )
        left_actions.append(self._left_hide_button)
        # Section actions belong to the sections, which are built later; they
        # are created by _build_left_actions and placed before «скрыть».
        self._left_actions_box = left_actions
        self._left_buttons: dict[str, Gtk.Button] = {}
        self._left_button_sections: dict[str, str] = {}
        left.set_end_widget(left_actions)

        self._left_header = left
        self._left_header_revealer = Gtk.Revealer()
        self._left_header_revealer.set_transition_type(
            Gtk.RevealerTransitionType.SLIDE_LEFT
        )
        self._left_header_revealer.set_transition_duration(120)
        self._left_header_revealer.set_child(left)
        self._left_header_revealer.set_reveal_child(self._left_open)

        tabs = hbox(0)
        tabs.add_css_class("volna-tab-strip")
        tabs.set_hexpand(True)
        self._tab_strip = tabs

        # Unbounded tabs must not widen the window: scroll the strip
        # horizontally instead of clipping the last tabs.
        tab_scroll = Gtk.ScrolledWindow()
        tab_scroll.add_css_class("volna-tab-scroll")
        tab_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        tab_scroll.set_propagate_natural_height(True)
        tab_scroll.set_hexpand(True)
        tab_scroll.set_child(tabs)
        self._tab_scroll = tab_scroll

        band.append(self._left_header_revealer)
        band.append(tab_scroll)
        return band

    def _tab_widget(self, tab: DirectoryTab) -> Gtk.Box:
        widget = hbox(px(6))
        widget.add_css_class("volna-tab")
        widget.set_tooltip_text(tab.location_label)

        tab_icon = icon(tab.icon_name, px(16))
        self._tab_icons[tab] = tab_icon
        widget.append(tab_icon)

        title = label(tab.title, "volna-tab-label", ellipsize=True)
        self._configure_tab_title(title, tab.title)
        self._tab_title_labels[tab] = title
        widget.append(title)

        close = Gtk.Button()
        close.add_css_class("volna-tab-close")
        close.set_child(icon("close", px(12)))
        close.set_valign(Gtk.Align.CENTER)
        close.set_tooltip_text("Закрыть вкладку")
        close.connect("clicked", lambda _button, current=tab: self._close_tab(current))
        self._tab_close_buttons[tab] = close
        widget.append(close)

        menu = Gtk.GestureClick()
        menu.set_button(3)
        menu.connect("pressed", self._on_tab_right_click, tab, widget)
        widget.add_controller(menu)

        make_clickable(widget, lambda: self._activate(tab))
        return widget

    def _tab_icon_file(self, tab: DirectoryTab) -> Path:
        return icon_path(tab.icon_name, px(16))

    def _configure_tab_title(self, title: Gtk.Label, text: str) -> None:
        title.set_text(text)
        # width-chars keeps the label from collapsing to its "…" minimum when
        # many tabs compete for space; that minimum is what makes the scrolled
        # tab strip show its horizontal scrollbar instead of squeezing tabs.
        title.set_width_chars(min(len(text), 18))
        title.set_max_width_chars(18)

    # -- bookmarks (editor star and the tab menu) --------------------------

    def _toggle_bookmark(self, path: Path) -> None:
        """Add or remove ``path``; the section refreshes the panel and the star."""
        self._bookmarks_section.toggle(path)

    def _is_path_bookmarked(self, path: Path) -> bool:
        return self._bookmarks.find(path) is not None

    def _sync_bookmark_state(self) -> None:
        """Repaint the editor star and the bookmark group after a change."""
        self._update_editor_bookmark()
        self._places_section.refresh_bookmarks()

    def _update_editor_bookmark(self) -> None:
        """Paint the active directory's star; the trash has no local path."""
        tab = self._active_tab
        button = self._editor_bookmark
        if tab is None or is_trash_location(tab.path):
            button.set_visible(False)
            return

        button.set_visible(True)
        marked = self._is_path_bookmarked(tab.path)
        button.set_child(icon("star-filled" if marked else "star", px(16)))
        text = "Удалить из закладок" if marked else "Добавить в закладки"
        button.set_tooltip_text(text)
        button.update_property([Gtk.AccessibleProperty.LABEL], [text])
        if marked:
            button.add_css_class("is-marked")
        else:
            button.remove_css_class("is-marked")

    def _toggle_active_bookmark(self) -> None:
        tab = self._active_tab
        if tab is not None and not is_trash_location(tab.path):
            self._toggle_bookmark(tab.path)

    def _on_tab_right_click(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
        tab: DirectoryTab,
        widget: Gtk.Widget,
    ) -> None:
        del n_press
        # Claim the press: the tab is clickable and must not activate.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._open_tab_menu(tab, widget, x, y)

    def _open_tab_menu(
        self, tab: DirectoryTab, widget: Gtk.Widget, x: float, y: float
    ) -> None:
        self._close_tab_menu()
        # The trash has no local path to keep, so its menu would have no action.
        if is_trash_location(tab.path):
            return

        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)
        dismiss_on_outside_click(popover)
        popover.set_parent(widget)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)

        menu = vbox(px(2))
        menu.add_css_class("volna-menu-box")
        marked = self._is_path_bookmarked(tab.path)
        text = "Удалить из закладок" if marked else "Добавить в закладки"
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.set_child(label(text, "volna-menu-label"))
        button.connect("clicked", lambda _button: self._activate_tab_menu(tab))
        menu.append(button)
        popover.set_child(menu)
        popover.connect("closed", self._on_tab_menu_closed)

        self._tab_menu = popover
        popover.popup()

    def _activate_tab_menu(self, tab: DirectoryTab) -> None:
        self._close_tab_menu()
        self._toggle_bookmark(tab.path)

    def _on_tab_menu_closed(self, popover: Gtk.Popover) -> None:
        if popover is self._tab_menu:
            self._tab_menu = None
        if popover.get_parent() is not None:
            popover.unparent()

    def _close_tab_menu(self) -> None:
        popover = self._tab_menu
        if popover is None:
            return

        self._tab_menu = None
        popover.popdown()
        if popover.get_parent() is not None:
            popover.unparent()

    def _workspace(self) -> Gtk.Box:
        workspace = hbox(0)
        workspace.set_vexpand(True)
        workspace.set_size_request(-1, px(200))

        left_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        left_panel.add_css_class("volna-panel")
        left_panel.add_css_class("volna-panel-left")
        left_panel.set_size_request(self._left_width, -1)
        left_panel.set_vexpand(True)
        # The history rows expand inside the panel; without this explicit
        # hexpand=False (hexpand-set) that expand would propagate up to the
        # workspace, and the panel would take width from the editor.
        left_panel.set_hexpand(False)

        # The body is a stack of sections. Each section owns its page and its
        # fill policy; the window only registers them under the ids stored in
        # ``settings.json`` (design/decisions/panels/network.md).
        self._places_section = PlacesSection(
            self._places,
            self._places_state,
            self._navigate_active_tab,
            self._bookmarks,
            on_mount=self._mount_volume,
        )
        self._files_section = FilesSection(self._on_file_select)
        self._bookmarks_section = BookmarksSection(
            self._bookmarks,
            self._bookmark_store,
            self._nav_current_path,
            self._navigate_active_tab,
            self._show_status_note,
            self._bookmark_error,
            self,
            on_change=self._sync_bookmark_state,
        )
        self._network_section = NetworkSection(
            self._navigate_active_tab,
            self._show_status_note,
            self,
            on_error=self._network_error,
        )
        self._sections: dict[str, LeftSection] = {
            section.id: section
            for section in (
                self._places_section,
                self._files_section,
                self._bookmarks_section,
                HistorySection(self._on_history_select),
                DevicesSection(
                    self._on_device_select,
                    self._low_space_gib,
                    on_mount=self._mount_volume,
                    on_unmount=self._unmount_volume,
                    on_stop=self._stop_drive,
                    on_error=self._device_error,
                ),
                self._network_section,
            )
        }

        # A volume that appears or goes away refreshes the rows that show the
        # mount table (design/decisions/panels/devices-live-update.md). The
        # watcher owns the event and coalesces the burst; the window refreshes
        # the section and the «Места» group, including hidden ones, so opening
        # the panel never shows a stale list.
        self._devices_watch = DeviceWatcher(self._on_volumes_changed)
        if not self._devices_watch.available:
            self._journal.record(
                Level.WARNING,
                "devices",
                "Живое обновление томов недоступно",
                self._devices_watch.problem,
            )
        if not self._devices_watch.volumes_available:
            self._journal.record(
                Level.WARNING,
                "devices",
                "Список несмонтированных томов недоступен",
                self._devices_watch.volumes_problem,
            )

        self._left_stack = Gtk.Stack()
        self._left_stack.set_vexpand(True)
        for section in self._sections.values():
            self._left_stack.add_named(section.widget, section.id)
        self._left_stack.set_visible_child_name(self._left_section)
        self._build_left_actions()
        self._on_left_section_changed(self._left_section)
        left_panel.append(self._left_stack)

        self._left_panel = left_panel
        self._left_revealer = Gtk.Revealer()
        self._left_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        self._left_revealer.set_transition_duration(120)
        self._left_revealer.set_child(left_panel)
        self._left_revealer.set_reveal_child(self._left_open)
        self._left_revealer.connect("notify::child-revealed", self._on_left_revealed)

        editor = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        editor.add_css_class("volna-editor")
        editor.set_hexpand(True)
        editor.set_size_request(px(200), -1)

        editor_header = hbox(0)
        editor_header.add_css_class("volna-editor-header")
        editor_header.set_size_request(-1, px(32))

        self._counts_label = label("", "volna-editor-counts", ellipsize=True)
        self._counts_label.set_hexpand(True)
        self._counts_label.set_margin_start(px(12))
        editor_header.append(self._counts_label)

        self._restore_all_button = Gtk.Button(label="Восстановить всё")
        self._restore_all_button.add_css_class("volna-trash-action")
        self._restore_all_button.set_valign(Gtk.Align.CENTER)
        self._restore_all_button.set_margin_end(px(8))
        self._restore_all_button.set_tooltip_text("Восстановить все объекты из корзины")
        self._restore_all_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            ["Восстановить все объекты из корзины"],
        )
        self._restore_all_button.set_visible(False)
        self._restore_all_button.connect("clicked", lambda _button: self._restore_all())
        editor_header.append(self._restore_all_button)

        self._empty_trash_button = Gtk.Button(label="Очистить корзину")
        self._empty_trash_button.add_css_class("volna-trash-action")
        self._empty_trash_button.add_css_class("is-danger")
        self._empty_trash_button.set_valign(Gtk.Align.CENTER)
        self._empty_trash_button.set_margin_end(px(8))
        self._empty_trash_button.set_tooltip_text(
            "Удалить все объекты из корзины безвозвратно"
        )
        self._empty_trash_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            ["Удалить все объекты из корзины безвозвратно"],
        )
        self._empty_trash_button.set_visible(False)
        self._empty_trash_button.connect("clicked", lambda _button: self._empty_all())
        editor_header.append(self._empty_trash_button)

        # The filter takes the free width; counts and the trash actions keep
        # the left side, and the bookmark star finishes the row at the edge.
        self._filter_bar = FilterBar(self._on_filter_changed)
        editor_header.append(self._filter_bar)

        # The star is the toolbar's last control: the filter keeps the free
        # width, and the bookmark action finishes the row at the window edge.
        self._editor_bookmark = Gtk.Button()
        self._editor_bookmark.add_css_class("volna-editor-bookmark")
        self._editor_bookmark.set_valign(Gtk.Align.CENTER)
        self._editor_bookmark.set_margin_end(px(8))
        self._editor_bookmark.connect(
            "clicked", lambda _button: self._toggle_active_bookmark()
        )
        editor_header.append(self._editor_bookmark)

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_hexpand(True)

        editor.append(editor_header)
        editor.append(self._stack)
        # The bottom grip belongs to the editor column, not to the whole
        # centre: the bottom window spans the full width under the left panel
        # (spec 03 §3), so a full-width grip band would read as an empty gap
        # between the panel and the bottom header (issue #61).
        editor.append(self._bottom_splitter)

        workspace.append(self._left_revealer)
        workspace.append(self._left_splitter)
        workspace.append(editor)
        self._left_splitter.attach(workspace)
        return workspace

    # -- panels ---------------------------------------------------------

    def _hide_left_panel(self) -> None:
        self._set_left_open(False)

    def _set_left_open(self, open_: bool) -> None:
        if open_ == self._left_open:
            return

        self._hold_left_reflow()
        self._left_open = open_
        self._left_splitter.set_resizable(open_)
        if open_:
            # The grip slides in with the panel; closing hides it only after the
            # reveal has settled, so the boundary does not jump.
            self._left_splitter.set_visible(True)
        self._left_revealer.set_reveal_child(open_)
        self._left_header_revealer.set_reveal_child(open_)
        self._sync_rail()

        if not open_:
            # Focus was on a control in the header that is going away.
            self._rail_buttons[self._left_section].grab_focus()

    def _on_left_splitter_begin(self) -> None:
        self._left_drag_start = self._left_width
        # A drag has an explicit end, so it holds the reflow without the
        # reveal's safety timer: a slow drag must not re-chunk mid-way. A
        # reveal that is still settling hands its timer over to the drag.
        if self._reflow_timeout is not None:
            GLib.source_remove(self._reflow_timeout)
            self._reflow_timeout = None
        self._hold_left_reflow(timeout=False)

    def _on_left_splitter_update(self, offset_x: float, _offset_y: float) -> None:
        if self._left_drag_start is None:
            return

        self._set_left_width(self._left_drag_start + round(offset_x))

    def _on_left_splitter_end(self) -> None:
        self._left_drag_start = None
        self._release_left_reflow()

    def _set_left_width(self, width: int) -> None:
        """Apply a device width to the panel and the header that sits above it."""
        width = max(px(LEFT_MIN_WIDTH), min(px(LEFT_MAX_WIDTH), width))
        if width == self._left_width:
            return

        self._left_width = width
        self._left_panel.set_size_request(width, -1)
        self._left_header.set_size_request(width, -1)

    def _hold_left_reflow(self, *, timeout: bool = True) -> None:
        """Defer the editor's reflow until the panel reveal has settled.

        The reveal resizes the editor over a handful of frames; re-chunking on
        each intermediate column count made the slide miss its frame deadline.
        The view re-chunks once at the final width instead. A splitter drag
        passes ``timeout=False``: it ends on the pointer release, and a slow
        drag must keep holding rather than re-chunk every 500 ms.
        """
        if self._reflow_tab is not None or self._active_tab is None:
            return

        self._reflow_tab = self._active_tab
        self._active_tab.hold_reflow()
        # A revealer that is not mapped, or a transition interrupted by another
        # toggle, may never report the settled state: release on a timer.
        if timeout:
            self._reflow_timeout = GLib.timeout_add(500, self._release_left_reflow)

    def _on_left_revealed(
        self, revealer: Gtk.Revealer, _pspec: object | None = None
    ) -> None:
        if revealer.get_child_revealed() != self._left_open:
            return

        self._release_left_reflow()

    def _release_left_reflow(self) -> bool:
        timeout = self._reflow_timeout
        self._reflow_timeout = None
        if timeout is not None:
            GLib.source_remove(timeout)

        # The slide is over (or its timeout fired): a hidden panel also hides
        # the grip, an open one keeps it on the boundary.
        self._left_splitter.set_visible(self._left_open)

        tab = self._reflow_tab
        self._reflow_tab = None
        if tab is not None:
            tab.release_reflow()

        return False

    def _on_trash_clicked(self) -> None:
        """Open the virtual trash location in the active tab.

        A window always has an active tab after construction: ``__init__``
        opens the first one and ``_close_tab`` refuses to close the last one;
        ``_navigate_active_tab`` is the shared guard for the rest.
        """
        self._navigate_active_tab(TRASH_LOCATION)

    def _build_trash_menu(self) -> None:
        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)
        popover.set_parent(self._trash_rail_button)

        items = vbox(px(2))
        items.add_css_class("volna-menu-box")
        items.append(self._trash_menu_item("Открыть корзину", self._on_trash_clicked))
        self._trash_empty_menu_item = self._trash_menu_item(
            "Очистить корзину", self._confirm_empty
        )
        items.append(self._trash_empty_menu_item)
        popover.set_child(items)
        self._trash_menu = popover

    def _trash_menu_item(
        self,
        text: str,
        callback: Callable[[], None],
    ) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.set_child(label(text, "volna-menu-label"))
        button.connect(
            "clicked",
            lambda _button: self._activate_trash_menu(callback),
        )
        return button

    def _activate_trash_menu(self, callback: Callable[[], None]) -> None:
        self._trash_menu.popdown()
        callback()

    def _on_trash_right_click(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
    ) -> None:
        del n_press, x, y
        # Claim the press so the rail button does not also treat it as a click.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._open_trash_menu()

    def _open_trash_menu(self) -> None:
        if not self._trash_menu.get_visible():
            self._trash_menu.popup()

    def _install_trash_monitor(self) -> None:
        """Watch ``trash:///`` so the rail icon follows external changes.

        The monitor only schedules the same cheap probe used at startup; the
        probe owns the state transition and the generation counter. If GVfs
        does not support monitoring, the icon still refreshes on startup and
        after our own operations.
        """
        if self._trash_probe is None:
            return

        try:
            monitor = Gio.File.new_for_uri(self._trash_uri).monitor_directory(
                Gio.FileMonitorFlags.NONE,
                None,
            )
        except GLib.Error as exc:
            _LOG.warning("cannot monitor the trash: %r", exc.message)
            self._journal.record(
                Level.WARNING,
                "app",
                "Не удалось следить за корзиной",
                exc.message,
            )
            return

        monitor.connect("changed", self._on_trash_monitor_changed)
        self._trash_monitor = monitor

    def _on_trash_monitor_changed(self, *_args: object) -> None:
        if self._closing or self._trash_refresh_timeout is not None:
            return
        self._trash_refresh_timeout = GLib.timeout_add(
            250,
            self._refresh_trash_from_monitor,
        )

    def _refresh_trash_from_monitor(self) -> bool:
        self._trash_refresh_timeout = None
        if not self._closing:
            self._start_trash_probe()
        return False

    def _start_trash_probe(self) -> None:
        """Refresh the rail icon from ``trash:///`` without blocking the UI."""
        probe = self._trash_probe
        if probe is None or self._closing:
            return

        self._trash_probe_generation += 1
        generation = self._trash_probe_generation
        if self._trash_probe_running:
            # The running probe may have read the trash before the action that
            # asked for this refresh; start again when it finishes.
            self._trash_probe_pending = True
            return

        self._trash_probe_running = True
        threading.Thread(
            target=self._run_trash_probe,
            args=(probe, generation),
            name="volna-trash-presence",
            daemon=True,
        ).start()

    def _run_trash_probe(
        self,
        probe: Callable[[str], bool],
        generation: int,
    ) -> None:
        try:
            has_items: bool | None = probe(self._trash_uri)
        except Exception:  # noqa: BLE001 — the icon keeps its last known state
            _LOG.debug("trash presence check failed", exc_info=True)
            has_items = None

        GLib.idle_add(self._on_trash_presence, has_items, generation)

    def _on_trash_presence(
        self,
        has_items: bool | None,
        generation: int,
    ) -> bool:
        self._trash_probe_running = False
        if (
            not self._closing
            and generation == self._trash_probe_generation
            and has_items is not None
        ):
            # A ready trash tab is fresher than a probe started before it
            # opened.
            tab = self._active_tab
            if not (
                tab is not None
                and is_trash_location(tab.path)
                and tab.model.state is ScanState.READY
            ):
                self._set_trash_has_items(has_items)

        if self._trash_probe_pending:
            self._trash_probe_pending = False
            self._start_trash_probe()
        return False

    def _set_trash_has_items(self, has_items: bool) -> None:
        if self._trash_has_items is has_items:
            return

        self._trash_has_items = has_items
        self._sync_trash_icon()

    def _sync_trash_icon(self) -> None:
        """Use the filled glyph when the trash has at least one object."""
        name = "trash-full" if self._trash_has_items is True else "trash"
        if name == self._trash_icon_name:
            return

        self._trash_icon_name = name
        self._trash_icon.set_from_file(str(icon_path(name, px(20))))
        self._trash_icon.set_pixel_size(px(20))
        adapt_icon(self._trash_icon, name)

    def _on_rail_clicked(self, section: str) -> None:
        """A rail button: show its section, or hide the panel already showing it."""
        if section == self._left_section and self._left_open:
            self._set_left_open(False)
            return

        self._set_left_section(section)
        self._set_left_open(True)
        self._sections[section].on_open(self._active_tab)
        self._sync_left_action_states()

    def _build_left_actions(self) -> None:
        """Create one header button per section action, hidden until its section.

        The row order is focus button, the section's own actions, «скрыть»:
        actions are appended after «скрыть» and moved back in front of it, so
        creating one never disturbs another and «скрыть» stays last.
        ``Gtk.Widget.insert_before``/``insert_after`` misread their parent
        argument in this PyGObject build (they dispatch to the widget's own
        parent), so ordering sticks to the box's own API.
        """
        for section in self._sections.values():
            for action in section.actions:
                button = icon_button(
                    action.glyph, action.tooltip, partial(self._on_left_action, action)
                )
                button.set_visible(False)
                self._left_actions_box.append(button)
                self._left_actions_box.reorder_child_after(
                    button, self._left_hide_button.get_prev_sibling()
                )
                self._left_buttons[action.id] = button
                self._left_button_sections[action.id] = section.id
                self._apply_action_state(action, button)

    def _on_left_action(self, action: LeftAction) -> None:
        action.activate()
        self._sync_left_action_states()

    def _sync_left_action_states(self) -> None:
        """Re-apply every section action's state to its header button."""
        for section in self._sections.values():
            for action in section.actions:
                button = self._left_buttons.get(action.id)
                if button is not None:
                    self._apply_action_state(action, button)

    def _apply_action_state(self, action: LeftAction, button: Gtk.Button) -> None:
        """Show a stateful action's current state on its header button."""
        if action.state is None:
            return

        glyph, tooltip = action.state()
        if getattr(button, "_volna_glyph", None) != glyph:
            button._volna_glyph = glyph
            button.set_child(icon(glyph, px(16)))
        if button.get_tooltip_text() != tooltip:
            button.set_tooltip_text(tooltip)
            button.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])

    def _on_left_section_changed(self, section: str) -> None:
        """Show the actions of ``section`` and only those."""
        shows_locate = self._sections[section].shows_locate
        for button_id, button in self._left_buttons.items():
            button.set_visible(self._left_button_sections[button_id] == section)
        self._files_focus_button.set_visible(shows_locate)

    def _set_left_section(self, section: str) -> None:
        if section == self._left_section:
            return

        self._left_section = section
        self._left_stack.set_visible_child_name(section)
        self._left_title_label.set_text(LEFT_SECTIONS[section])
        self._on_left_section_changed(section)
        self._sync_rail()

    def _sync_rail(self) -> None:
        """Name every section in the rail after the panel's section and state."""
        for section, button in self._rail_buttons.items():
            label = self._rail_tooltip(section)
            button.set_tooltip_text(label)
            button.update_property([Gtk.AccessibleProperty.LABEL], [label])
            # The section keeps its page in the hidden stack, but a hidden panel
            # has nothing selected: the icon is active only while it is open.
            if section == self._left_section and self._left_open:
                button.add_css_class("is-active")
            else:
                button.remove_css_class("is-active")

    def _rail_tooltip(self, section: str) -> str:
        title = LEFT_SECTIONS[section]
        if section != self._left_section:
            return f"Открыть панель «{title}»"

        action = "Скрыть" if self._left_open else "Показать"

        return f"{action} панель «{title}»"

    def _focus_active_directory(self, *, focus: bool = True) -> None:
        """Reveal the active tab's directory in the files tree (D34)."""
        tab = self._active_tab
        if tab is None or is_trash_location(tab.path):
            return

        self._files_section.reveal(tab.path, focus=focus)
        self._sync_left_action_states()

    def _on_file_select(self, path: Path) -> None:
        """A tree row: browse that directory in the active tab."""
        self._navigate_active_tab(path)

    def _on_device_select(self, path: Path) -> None:
        """A device row: browse it in the active tab."""
        self._navigate_active_tab(path)

    def _on_history_select(self, index: int) -> None:
        tab = self._active_tab
        if tab is None:
            return

        entries = tab.history_entries
        if not 0 <= index < len(entries) or entries[index] == tab.path:
            return

        tab.go_to_history(index)

    def _toggle_bottom_panel(self) -> None:
        self._set_bottom_open(not self._bottom_open)

    def _set_bottom_open(self, open_: bool) -> None:
        if open_ == self._bottom_open:
            return

        self._bottom_open = open_
        self._bottom_revealer.set_reveal_child(open_)
        self._bottom_splitter.set_resizable(open_)
        self._sync_bottom_actions()

        glyph, text = self._bottom_toggle_state()
        self._bottom_toggle.set_child(icon(glyph, px(16)))
        self._bottom_toggle.set_tooltip_text(text)
        self._bottom_toggle.update_property([Gtk.AccessibleProperty.LABEL], [text])

    def _on_bottom_splitter_begin(self) -> None:
        self._bottom_drag_start = self._bottom_height

    def _on_bottom_splitter_update(self, _offset_x: float, offset_y: float) -> None:
        if self._bottom_drag_start is None:
            return

        # Dragging the divider up grows the panel, so the offset is inverted.
        self._set_bottom_height(self._bottom_drag_start - round(offset_y))

    def _on_bottom_splitter_end(self) -> None:
        self._bottom_drag_start = None

    def _set_bottom_height(self, height: int) -> None:
        height = max(px(BOTTOM_MIN_HEIGHT), min(px(BOTTOM_MAX_HEIGHT), height))
        if height == self._bottom_height:
            return

        self._bottom_height = height
        self._bottom_content.set_size_request(-1, height)

    def _bottom_toggle_state(self) -> tuple[str, str]:
        """Glyph and label of the bottom panel's toggle for the current state."""
        if self._bottom_open:
            return "min", "Свернуть панель"

        return "max", "Развернуть панель"

    def _panel_state(self) -> PanelState:
        """The panel layout the store writes with the last view (D36, D36b)."""
        return PanelState(
            left_open=self._left_open,
            left_section=self._left_section,
            bottom_open=self._bottom_open,
            left_width=to_base(self._left_width),
            bottom_height=to_base(self._bottom_height),
        )

    def _rail(self) -> Gtk.Box:
        rail = vbox(0)
        rail.add_css_class("volna-rail")
        rail.set_size_request(px(40), -1)
        rail.set_vexpand(True)

        # («glyph», left panel section or None, tooltip). Every rail button
        # with a section owns a page in the left stack; «Корзина» is the one
        # place shortcut and is added separately below.
        items = [
            ("home", "places", "Места"),
            ("folder", "files", "Файлы"),
            ("star", "bookmarks", "Закладки"),
            ("clock", "history", "История"),
            ("drive", "devices", "Устройства"),
            ("network", "network", "Сеть"),
            ("separator", None, ""),
        ]

        for name, section, tooltip in items:
            if name == "separator":
                separator = Gtk.Box()
                separator.add_css_class("volna-rail-sep")
                separator.set_size_request(px(20), 1)
                separator.set_halign(Gtk.Align.CENTER)
                rail.append(separator)
                continue

            if section is not None:
                button = icon_button(
                    name,
                    tooltip,
                    partial(self._on_rail_clicked, section),
                    size=px(32),
                    icon_size=px(20),
                    extra_class="volna-rail-btn",
                    active=section == self._left_section,
                )
                self._rail_buttons[section] = button
                rail.append(button)
                continue

            stub = icon_stub(
                name,
                size=px(32),
                icon_size=px(20),
                tooltip=tooltip,
                extra_class="volna-rail-btn",
            )
            rail.append(stub)

        # «Корзина» is a place, not a panel section: it navigates the active
        # tab instead of switching the left stack, so it is not in
        # ``_rail_buttons`` and never gets ``is-active``.
        self._trash_rail_button = icon_button(
            "trash",
            "Открыть корзину",
            self._on_trash_clicked,
            size=px(32),
            icon_size=px(20),
            extra_class="volna-rail-btn",
        )
        rail.append(self._trash_rail_button)
        trash_icon = self._trash_rail_button.get_child()
        assert isinstance(trash_icon, Gtk.Image)
        self._trash_icon = trash_icon
        self._build_trash_menu()

        # A right click on «Корзина» is the place for the trash actions; the
        # left click stays the quick way to open the location.
        gesture = Gtk.GestureClick()
        gesture.set_button(3)
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect("pressed", self._on_trash_right_click)
        self._trash_rail_button.add_controller(gesture)

        # Keep the named buttons the tests and the panel header reach for.
        self._places_rail_button = self._rail_buttons["places"]
        self._files_rail_button = self._rail_buttons["files"]
        self._bookmarks_rail_button = self._rail_buttons["bookmarks"]
        self._history_rail_button = self._rail_buttons["history"]
        self._devices_rail_button = self._rail_buttons["devices"]
        self._network_rail_button = self._rail_buttons["network"]
        self._sync_rail()

        return rail

    def _bottom_window(self) -> Gtk.Box:
        bottom = vbox(0)
        bottom.add_css_class("volna-bottom")

        header = Gtk.CenterBox()
        header.add_css_class("volna-bottom-header")
        header.set_size_request(-1, px(40))

        self._bottom_tab_buttons: dict[str, Gtk.Button] = {}
        tabs = hbox(0)
        self._operations_tab = self._bottom_tab("Операции", "ops", active=True)
        tabs.append(self._operations_tab)
        tabs.append(self._bottom_tab("Журнал", "journal"))
        header.set_start_widget(tabs)

        controls = self._journal_panel.controls
        controls.set_visible(False)

        actions = hbox(px(8))
        actions.set_margin_end(px(6))
        actions.append(controls)
        self._clear_ops_button = icon_button(
            "trash",
            "Очистить завершённые",
            self._on_clear_operations,
            size=px(28),
            icon_size=px(16),
            extra_class="volna-op-clear",
        )
        actions.append(self._clear_ops_button)
        glyph, text = self._bottom_toggle_state()
        self._bottom_toggle = icon_button(glyph, text, self._toggle_bottom_panel)
        actions.append(self._bottom_toggle)
        header.set_end_widget(actions)
        self._sync_bottom_actions()

        content = Gtk.Stack()
        content.add_css_class("volna-bottom-content")
        content.set_size_request(-1, self._bottom_height)
        content.add_named(self._operations_pane(), "ops")
        content.add_named(self._journal_panel.widget, "journal")
        content.set_visible_child_name(self._bottom_view)
        self._operations.subscribe(self._on_operations_changed)
        self._on_operations_changed("", None)

        self._bottom_stack = content
        self._bottom_content = content
        self._bottom_revealer = Gtk.Revealer()
        self._bottom_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self._bottom_revealer.set_transition_duration(120)
        self._bottom_revealer.set_child(content)
        self._bottom_revealer.set_reveal_child(self._bottom_open)

        bottom.append(header)
        bottom.append(self._bottom_revealer)
        return bottom

    def _bottom_tab(self, text: str, view: str, *, active: bool = False) -> Gtk.Button:
        tab = Gtk.Button(label=text)
        tab.set_has_frame(False)
        tab.add_css_class("volna-bottom-tab")
        if active:
            tab.add_css_class("is-active")
        tab.connect("clicked", lambda _button: self._select_bottom_tab(view))
        self._bottom_tab_buttons[view] = tab
        return tab

    def _select_bottom_tab(self, view: str) -> None:
        if view != self._bottom_view:
            self._bottom_view = view
            for key, button in self._bottom_tab_buttons.items():
                if key == view:
                    button.add_css_class("is-active")
                else:
                    button.remove_css_class("is-active")
            self._bottom_stack.set_visible_child_name(view)

        if not self._bottom_open:
            # Choosing a tab is a request for its content, not just a label:
            # a collapsed panel opens instead of switching invisibly.
            self._set_bottom_open(True)
        else:
            self._sync_bottom_actions()
        if self._bottom_view == "journal":
            self._journal_panel.activate()

    def _sync_bottom_actions(self) -> None:
        """Show each tab's own header actions; a collapsed panel shows neither."""
        journal = self._bottom_open and self._bottom_view == "journal"
        self._journal_panel.controls.set_visible(journal)
        self._clear_ops_button.set_visible(self._bottom_open and not journal)

    def _on_clear_operations(self) -> None:
        self._operations.clear_finished()

    def _on_operations_changed(self, _kind: str, _operation: Operation | None) -> None:
        self._clear_ops_button.set_sensitive(self._operations.has_finished)
        active = sum(
            not operation.finished for operation in self._operations.operations()
        )
        self._operations_tab.set_label(f"Операции ({active})" if active else "Операции")

    def _operations_pane(self) -> Gtk.Widget:
        return self._operations_panel.widget

    def _statusbar(self) -> Gtk.Box:
        status = hbox(px(12))
        status.add_css_class("volna-statusbar")
        status.set_size_request(-1, px(28))

        status_text = label("Готово.", "volna-status", ellipsize=True)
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

        self._bookmark_action = Gio.SimpleAction.new("bookmark-add", None)
        self._bookmark_action.connect("activate", self._on_bookmark_add_action)
        self.add_action(self._bookmark_action)

        reload_action = Gio.SimpleAction.new("reload", None)
        reload_action.connect("activate", self._on_reload_action)
        self.add_action(reload_action)

    def _on_new_tab_action(self, *_args: object) -> None:
        self._open_tab(self._new_tab_path())

    def _on_close_tab_action(self, *_args: object) -> None:
        self._close_active_tab()

    def _on_focus_filter_action(self, *_args: object) -> None:
        self._filter_bar.focus()

    def _on_bookmark_add_action(self, *_args: object) -> None:
        path = self._nav_current_path()
        if path is not None:
            self._bookmarks_section.add(path)

    def _on_reload_action(self, *_args: object) -> None:
        """Re-read the active directory in place, without a scan or a flash.

        The watcher normally keeps the listing current; this is the manual
        fallback for a network filesystem or a missed event, and the reason the
        action exists rather than a header button (design/spec 04 §4).
        """
        tab = self._active_tab
        if tab is not None:
            tab.refresh_now()

    def _new_tab_path(self) -> Path:
        if self._active_tab is not None:
            return self._active_tab.path
        return Path.home()

    def _open_tab(self, path: Path) -> DirectoryTab:
        parent = self._active_tab
        view_settings = (
            parent.view_settings if parent is not None else self._initial_settings
        )
        tab = DirectoryTab(
            path,
            on_change=self._on_tab_change,
            on_navigate=self._on_tab_navigated,
            on_filter=self._on_tab_filter,
            view_settings=view_settings,
            capabilities=self._capabilities,
            column_widths=self._column_widths,
            on_column_widths=self._on_column_widths,
            on_file_activated=self._on_file_activated,
            on_restore=self._request_restore,
            on_delete=self._request_delete,
            on_bookmark_toggle=self._toggle_bookmark,
            is_bookmarked=self._is_path_bookmarked,
            trash_uri=self._trash_uri,
            thumbnails=self._thumbnails,
            file_icons=self._file_icons,
            folder_icons=self._folder_icons,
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

        widget = self._tab_widget(tab)
        self._tab_widgets[tab] = widget
        self._tab_strip.append(widget)

        self._activate(tab, initial=initial)
        self._refresh_tab_controls()
        return tab

    def _activate(self, tab: DirectoryTab, *, initial: bool = False) -> None:
        if tab not in self._tab_widgets:
            return

        # The outgoing tab captures its reading position while it is still
        # mapped; the incoming one renders what it collected while hidden.
        previous = self._active_tab
        if previous is not None and previous is not tab:
            previous.set_active(False)
        self._active_tab = tab
        self._remember_directory(tab)
        self._stack.set_visible_child(tab.widget)
        tab.set_active(True)
        self._update_editor_bookmark()
        if self._path_stack.get_visible_child_name() == "edit":
            self._cancel_path_edit()
        self._path_label.set_text(tab.location_label)
        for current, widget in self._tab_widgets.items():
            if current is tab:
                widget.add_css_class("is-active")
            else:
                widget.remove_css_class("is-active")
        tab.ensure_loaded()
        self._sync_filter_controls(tab)
        self._update_active_status()
        self._update_nav_buttons()
        self._view_panel.sync()
        self._files_section.set_active(tab)
        section = self._sections[self._left_section]
        if initial or section.follows_tab:
            section.refresh(tab)
            self._sync_left_action_states()
        self._reveal_tab(tab)

    def _reveal_tab(self, tab: DirectoryTab) -> None:
        if not self.get_visible():
            return
        # The tab is laid out only after this turn: scroll on the next idle so
        # its allocation is known.
        GLib.idle_add(self._scroll_tab_into_view, tab, 0)

    def _scroll_tab_into_view(self, tab: DirectoryTab, attempts: int) -> bool:
        widget = self._tab_widgets.get(tab)
        if widget is None or widget.get_root() is not self or widget.get_width() == 0:
            if attempts < 5:
                GLib.idle_add(self._scroll_tab_into_view, tab, attempts + 1)
            return False

        ok, bounds = widget.compute_bounds(self._tab_strip)
        if not ok:
            return False

        adjustment = self._tab_scroll.get_hadjustment()
        if adjustment is None:
            return False
        value = adjustment.get_value()
        page = adjustment.get_page_size()
        left = bounds.get_x()
        right = left + bounds.get_width()
        if left < value:
            adjustment.set_value(left)
        elif right > value + page:
            adjustment.set_value(min(right - page, adjustment.get_upper() - page))
        return False

    def _close_active_tab(self) -> None:
        if self._active_tab is not None:
            self._close_tab(self._active_tab)

    def _close_tab(self, tab: DirectoryTab) -> None:
        if len(self._tabs) <= 1 or tab not in self._tabs:
            return

        index = self._tabs.index(tab)
        was_active = tab is self._active_tab
        self._close_tab_menu()
        self._tabs.pop(index)
        self._stack.remove(tab.widget)
        self._tab_strip.remove(self._tab_widgets.pop(tab))
        self._tab_close_buttons.pop(tab)
        self._tab_title_labels.pop(tab)
        self._tab_icons.pop(tab)
        tab.close()

        if was_active:
            self._activate(self._tabs[max(0, index - 1)])
        self._refresh_tab_controls()

    def _refresh_tab_controls(self) -> None:
        can_close = len(self._tabs) > 1
        for button in self._tab_close_buttons.values():
            button.set_visible(can_close)
        self._close_action.set_enabled(can_close)
        self._close_menu_item.set_sensitive(can_close)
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
        self._update_status_device()
        self._sync_trash_buttons()
        if is_trash_location(tab.path) and tab.model.state is ScanState.READY:
            self._set_trash_has_items(bool(tab.model.all_entries()))

        if self._file_job:
            self._status_label.set_text("Удаление…")
            return
        if self._trash_job is _TrashJob.RESTORE:
            self._status_label.set_text("Восстановление…")
            return
        if self._trash_job is _TrashJob.EMPTY:
            self._status_label.set_text("Очистка…")
            return
        if self._volume_job is not None:
            self._status_label.set_text(f"{self._volume_job.title}…")
            return

        if tab.model.state in (ScanState.READY, ScanState.ERROR):
            if self._file_note is not None:
                note = self._file_note
                self._file_note = None
                self._show_status_note(note)
                return
            if self._trash_note is not None:
                note = self._trash_note
                self._trash_note = None
                self._show_status_note(note)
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

    def _sync_filter_controls(self, tab: DirectoryTab) -> None:
        """Mirror the tab's query into the toolbar after a switch or navigation."""
        self._filter_bar.set_query(tab.filter)
        self._update_filter_count(tab)

    def _update_filter_count(self, tab: DirectoryTab) -> None:
        counters = tab.model.counters()
        self._filter_bar.set_match_count(
            tab.filter_match_count, counters.folders + counters.files
        )

    def _sync_trash_buttons(self) -> None:
        """Show the trash actions only while the active tab is the trash."""
        tab = self._active_tab
        trash = tab is not None and is_trash_location(tab.path)
        self._restore_all_button.set_visible(trash)
        self._empty_trash_button.set_visible(trash)
        self._trash_empty_menu_item.set_sensitive(self._trash_job is None)
        if tab is None or not trash:
            return

        enabled = (
            self._trash_job is None
            and tab.model.state is ScanState.READY
            and bool(tab.model.all_entries())
        )
        self._restore_all_button.set_sensitive(enabled)
        self._empty_trash_button.set_sensitive(enabled)

    def _restore_all(self) -> None:
        """The editor-header action: every item in the trash, hidden included."""
        tab = self._active_tab
        if tab is None or not is_trash_location(tab.path) or self._closing:
            return
        if tab.model.state is not ScanState.READY:
            return

        entries = tab.model.all_entries()
        if not entries:
            return

        targets = tuple(
            RestoreTarget(
                uri=entry.path,
                name=entry.name,
                origin=entry.origin,
                is_dir=entry.is_dir,
            )
            for entry in entries
        )
        hidden = len(entries) - len(tab.model.entries())
        self._confirm_restore(targets, hidden=hidden, bulk=True)

    def _request_restore(self, items: Sequence[ListingItem]) -> None:
        """A tab's item context menu asks for a restore; confirm first."""
        if self._closing or not items:
            return

        targets = tuple(
            RestoreTarget(
                uri=item.path,
                name=item.name,
                origin=item.origin,
                is_dir=item.is_dir,
            )
            for item in items
        )
        self._confirm_restore(targets)

    def _confirm_restore(
        self,
        targets: Sequence[RestoreTarget],
        *,
        hidden: int = 0,
        bulk: bool = False,
    ) -> None:
        if self._closing or not targets:
            return

        invalid = sum(1 for target in targets if original_path(target.origin) is None)

        if not bulk and len(targets) == 1:
            target = targets[0]
            origin = original_path(target.origin)
            self._restore_dialog.open_single(
                name=target.name,
                origin=str(origin) if origin is not None else None,
                is_dir=target.is_dir,
                on_confirm=partial(self._start_restore, targets),
            )
            return

        self._restore_dialog.open_all(
            count=len(targets),
            hidden=hidden,
            invalid=invalid,
            on_confirm=partial(self._start_restore, targets),
        )

    def _start_restore(self, targets: Sequence[RestoreTarget]) -> None:
        """Queue one restore; a second request waits its turn."""
        if self._closing or not targets:
            return

        queued = tuple(targets)
        operation = self._operations.add(
            "back",
            restore_title(queued),
            total=len(queued),
        )
        self._restore_queue.append(
            _RestoreRequest(operation.id, queued, self._active_tab)
        )
        self._pump_restore_queue()

    def _pump_restore_queue(self) -> None:
        if self._trash_job is not None or self._closing or not self._restore_queue:
            return

        request = self._restore_queue.popleft()
        self._trash_job = _TrashJob.RESTORE
        self._operations.start(request.operation_id)
        self._update_active_status()
        threading.Thread(
            target=self._run_restore,
            args=(request,),
            name="volna-restore",
            daemon=True,
        ).start()

    def _run_restore(self, request: _RestoreRequest) -> None:
        """Restore one target at a time so the row's counter can move."""
        results: list[RestoreResult] = []
        for index, target in enumerate(request.targets, start=1):
            try:
                results.extend(self._restorer((target,)))
            except Exception as exc:  # noqa: BLE001 — one target, not the batch
                _LOG.exception("restore failed")
                results.append(RestoreResult(target, RestoreOutcome.FAILED, str(exc)))
            GLib.idle_add(self._on_operation_progress, request.operation_id, index)

        GLib.idle_add(
            self._on_restore_done,
            request.operation_id,
            tuple(results),
            request.source_tab,
        )

    def _on_restore_done(
        self,
        operation_id: int,
        results: Sequence[RestoreResult],
        source_tab: DirectoryTab | None,
    ) -> bool:
        if self._closing:
            return False

        self._trash_job = None
        if source_tab is not None and is_trash_location(source_tab.path):
            source_tab.reload()

        for result in results:
            if result.restored:
                continue
            _LOG.warning(
                "restore %r -> %r failed: %r",
                result.target.name,
                result.target.origin,
                result.error,
            )

        failures = [result for result in results if not result.restored]
        if not failures:
            level = Level.INFO
        elif len(failures) < len(results):
            level = Level.WARNING
        else:
            level = Level.ERROR
        detail = ""
        if len(results) == 1 and failures:
            detail = failures[0].error or ""
        note = restore_summary(results)
        self._journal.record(level, "trash", note, detail)
        if len(results) > 1:
            for result in failures:
                self._journal.record(
                    Level.ERROR,
                    "trash",
                    f"Не удалось восстановить: {result.target.name}",
                    result.error or "",
                )

        self._finish_restore_operation(operation_id, results, note)
        self._trash_note = note
        self._pump_restore_queue()
        self._update_active_status()
        self._start_trash_probe()
        return False

    def _finish_restore_operation(
        self,
        operation_id: int,
        results: Sequence[RestoreResult],
        note: str,
    ) -> None:
        failures = [result for result in results if not result.restored]
        if not results:
            state = OperationState.FAILED
            status = "Не удалось"
        elif not failures:
            state = OperationState.DONE
            status = "Готово"
        elif len(failures) < len(results):
            state = OperationState.PARTIAL
            status = "Частично"
        else:
            state = OperationState.FAILED
            status = "Не удалось"

        detail = note
        reasons = "\n".join(result.error or "" for result in failures if result.error)
        if reasons:
            detail = f"{detail}\n{reasons}"
        self._operations.finish(operation_id, state, status=status, detail=detail)

    def _empty_all(self) -> None:
        """The editor-header action: delete every trashed object permanently."""
        tab = self._active_tab
        if tab is None or not is_trash_location(tab.path):
            return
        if self._trash_job is not None:
            return
        if tab.model.state is not ScanState.READY:
            return
        if not tab.model.all_entries():
            return

        self._confirm_empty()

    def _confirm_empty(self) -> None:
        if self._trash_job is not None or self._empty_dialog.is_open:
            return

        tab = self._active_tab
        if (
            tab is not None
            and is_trash_location(tab.path)
            and tab.model.state is ScanState.READY
            and not tab.model.all_entries()
        ):
            self._show_status_note("Корзина уже пуста")
            return

        self._empty_dialog.open(on_confirm=self._start_empty)

    def _start_empty(self) -> None:
        if self._trash_job is not None or self._closing:
            return

        operation = self._operations.add("trash", "Очистка корзины", total=1)
        self._trash_job = _TrashJob.EMPTY
        self._operations.start(operation.id)
        self._update_active_status()
        threading.Thread(
            target=self._run_empty,
            args=(operation.id,),
            name="volna-empty-trash",
            daemon=True,
        ).start()

    def _run_empty(self, operation_id: int) -> None:
        results: tuple[EmptyResult, ...] | None
        failure = ""
        try:
            results = tuple(self._emptier(self._trash_uri))
        except Exception as exc:  # noqa: BLE001 — surfaced as a status note
            _LOG.exception("empty trash failed")
            note = "Не удалось очистить корзину"
            results = None
            failure = str(exc)
        else:
            for result in results:
                if result.removed:
                    continue
                _LOG.warning(
                    "empty trash %r failed: %r",
                    result.target.name,
                    result.error,
                )
            note = empty_summary(results)

        GLib.idle_add(self._on_empty_done, operation_id, note, results, failure)

    def _on_empty_done(
        self,
        operation_id: int,
        note: str,
        results: Sequence[EmptyResult] | None,
        failure: str = "",
    ) -> bool:
        if self._closing:
            return False

        self._trash_job = None
        for tab in self._tabs:
            if is_trash_location(tab.path):
                tab.reload()

        if results is None:
            self._journal.record(Level.ERROR, "trash", note, failure)
        else:
            failures = [result for result in results if not result.removed]
            if not failures:
                level = Level.INFO
            elif len(failures) < len(results):
                level = Level.WARNING
            else:
                level = Level.ERROR
            detail = ""
            if len(results) == 1 and failures:
                detail = failures[0].error or ""
            self._journal.record(level, "trash", note, detail)
            if len(results) > 1:
                for result in failures:
                    self._journal.record(
                        Level.ERROR,
                        "trash",
                        f"Не удалось удалить: {result.target.name}",
                        result.error or "",
                    )

        self._finish_empty_operation(operation_id, note, results, failure)
        self._trash_note = note
        self._pump_restore_queue()
        self._update_active_status()
        self._start_trash_probe()
        return False

    def _finish_empty_operation(
        self,
        operation_id: int,
        note: str,
        results: Sequence[EmptyResult] | None,
        failure: str,
    ) -> None:
        if results is None:
            self._operations.finish(
                operation_id,
                OperationState.FAILED,
                status="Не удалось",
                detail=failure or note,
            )
            return

        failures = [result for result in results if not result.removed]
        if not failures:
            state = OperationState.DONE
            status = "Готово"
        elif len(failures) < len(results):
            state = OperationState.PARTIAL
            status = "Частично"
        else:
            state = OperationState.FAILED
            status = "Не удалось"

        detail = note
        reasons = "\n".join(result.error or "" for result in failures if result.error)
        if reasons:
            detail = f"{detail}\n{reasons}"
        self._operations.finish(operation_id, state, status=status, detail=detail)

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
                self._status_free.set_text(f"свободно {format_size(free)}")
                self._status_free.set_visible(True)

        device = self._status_mount.short_name if self._status_mount else ""
        self._status_device.set_text(device)
        self._status_device.set_visible(bool(device))
        self._status_sep.set_visible(bool(device) and self._status_free.get_visible())

    def _on_close_request(self, *_args: object) -> bool:
        self._closing = True
        if self._volume_cancellable is not None:
            # A mount that outlives the window is a child of nothing: stop it
            # instead of leaving a D-Bus call running behind a dead UI.
            self._volume_cancellable.cancel()
        self._volume_cancellable = None
        self._volume_job = None
        self._volume_unmount_path = None
        self._volume_stop_paths = ()
        self._volume_operation = None
        self._devices_watch.close()
        for section in self._sections.values():
            section.close()

        if self._note_timeout is not None:
            GLib.source_remove(self._note_timeout)
            self._note_timeout = None
        if self._reflow_timeout is not None:
            GLib.source_remove(self._reflow_timeout)
            self._reflow_timeout = None
        self._reflow_tab = None
        if self._trash_refresh_timeout is not None:
            GLib.source_remove(self._trash_refresh_timeout)
            self._trash_refresh_timeout = None
        if self._trash_monitor is not None:
            self._trash_monitor.cancel()
            self._trash_monitor = None

        self._close_tab_menu()
        self._restore_dialog.close()
        self._empty_dialog.close()
        self._file_delete_dialog.close()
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

        if not self._settings_store.save(
            tab.view_settings,
            self._column_widths,
            self._panel_state(),
            self._theme,
            self._file_icons,
            self._folder_icons,
            self._low_space_gib,
            self._places_state,
            self._startup_directory,
            self._last_directory,
        ):
            _LOG.warning("cannot save the window state; the session keeps it")
            self._journal.record(
                Level.WARNING,
                "settings",
                "Не удалось сохранить настройки",
                "изменения останутся только в памяти",
            )

    def _hairline(self, *, strong: bool = False) -> Gtk.Box:
        line = Gtk.Box()
        line.add_css_class("hairline")
        if strong:
            line.add_css_class("strong")
        line.set_size_request(-1, 1)
        return line
