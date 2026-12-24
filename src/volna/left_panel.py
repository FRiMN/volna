"""The left panel: the section stack, its header, the divider and the reflow hold.

The panel owns everything about itself: the stack of sections, the header that
names the visible one and carries its actions, the reveal that collapses it,
the divider that resizes it and the hold that keeps the editor from re-chunking
while the panel slides. The rail stays window chrome: the window builds it and
hands it over with :meth:`attach_rail`, and from then on the panel tells the
rail which section is active and whether the panel is open.

What the window keeps is the tab policy. The panel asks for the active tab
through :class:`LeftPanelHost` when a section follows it, when a history row
is chosen and when the editor must hold its reflow; it never reaches into the
tab list or the status bar.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Protocol

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from .bookmarks.section import BookmarksSection  # noqa: E402
from .devices.section import DevicesSection  # noqa: E402
from .devices.watch import DeviceWatcher  # noqa: E402
from .display import (  # noqa: E402
    LEFT_MAX_WIDTH,
    LEFT_MIN_WIDTH,
    LEFT_SECTIONS,
    PlacesState,
)
from .glyph import icon  # noqa: E402
from .history.section import HistorySection  # noqa: E402
from .journal import Journal, Level  # noqa: E402
from .network.section import NetworkSection  # noqa: E402
from .places import Place  # noqa: E402
from .rail import Rail  # noqa: E402
from .sections import FilesSection, PlacesSection  # noqa: E402
from .sections_base import LeftAction, LeftSection  # noqa: E402
from .size import px  # noqa: E402
from .splitter import PanelSplitter  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .trash import is_trash_location  # noqa: E402
from .widgets import hbox, icon_button, label  # noqa: E402


class LeftPanelHost(Protocol):
    """What the left panel needs from the window that owns it."""

    def active_tab(self) -> DirectoryTab | None:
        """The tab the user is looking at; a section follows it."""
        ...

    def navigate(self, path: Path) -> None:
        """Open a directory chosen in a section row in the active tab."""
        ...

    def note(self, text: str) -> None:
        """Show a short status-bar note."""
        ...


class LeftPanel:
    """The collapsible left panel with its header and divider."""

    def __init__(
        self,
        host: LeftPanelHost,
        *,
        parent: Gtk.Window,
        places: Sequence[Place],
        places_state: PlacesState,
        bookmarks_section: BookmarksSection,
        journal: Journal,
        low_space_gib: int,
        on_mount: Callable[[str], None],
        on_unmount: Callable[[Path], None],
        on_stop: Callable[[Path], None],
        open_: bool,
        section: str,
        width: int,
    ) -> None:
        self._host = host
        self._journal = journal
        self._open = open_
        self._section = section
        self._width = width
        self._rail: Rail | None = None

        self._splitter = PanelSplitter(
            Gtk.Orientation.HORIZONTAL,
            on_begin=self._on_splitter_begin,
            on_update=self._on_splitter_update,
            on_end=self._on_splitter_end,
            tooltip=_("Изменить ширину левой панели"),
        )
        self._splitter.set_visible(open_)
        self._splitter.set_resizable(open_)

        # The reveal animates the editor's width; the active view holds its
        # reflow until the transition settles (see set_open).
        self.reflow_tab: DirectoryTab | None = None
        self._reflow_timeout: int | None = None
        self._drag_start: int | None = None

        self.header = self._build_header()
        self._header_revealer = Gtk.Revealer()
        self._header_revealer.set_hexpand(False)
        self._header_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        self._header_revealer.set_transition_duration(120)
        self._header_revealer.set_child(self.header)
        self._header_revealer.set_reveal_child(open_)

        self.widget = self._build_panel(
            parent,
            places,
            places_state,
            bookmarks_section,
            low_space_gib,
            on_mount,
            on_unmount,
            on_stop,
        )

    # -- what the window reads -------------------------------------------

    @property
    def open(self) -> bool:
        """Whether the panel is expanded; the layout the store persists."""
        return self._open

    @property
    def section(self) -> str:
        """The visible section's id; the layout the store persists."""
        return self._section

    @property
    def width(self) -> int:
        """The panel width in device pixels; the layout the store persists."""
        return self._width

    @property
    def splitter(self) -> PanelSplitter:
        """The grip on the panel's edge; the window places it in the workspace."""
        return self._splitter

    @property
    def header_widget(self) -> Gtk.Widget:
        """The header revealer; the window puts it above the workspace."""
        return self._header_revealer

    def attach(self, parent: Gtk.Widget) -> None:
        """Watch drags on ``parent`` and start when the press lands on the grip."""
        self._splitter.attach(parent)

    def attach_rail(self, rail: Rail) -> None:
        """Take the rail the window built and show the panel's current state."""
        self._rail = rail
        self._rail.set_state(self._section, self._open)

    # -- chrome -----------------------------------------------------------

    def _build_header(self) -> Gtk.Box:
        header = hbox(0)
        header.add_css_class("volna-panel-header")
        header.set_size_request(self._width, -1)
        # The spacer inside expands; the header must not: the tab strip takes
        # the free width of the band, not the panel header.
        header.set_hexpand(False)

        # The title only names the section: collapsing the panel is the job of
        # the rail and the hide button, so the title carries no action and no
        # chevron promising one. A plain box, not Gtk.CenterBox: the centre box
        # asks for twice the widest side, so a section with several header
        # actions (Файлы) grew the header past the panel and pushed the tabs.
        self.title_label = label(
            LEFT_SECTIONS[self._section],
            "volna-panel-title-label",
            ellipsize=True,
        )
        header.append(self.title_label)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        header.append(spacer)

        self.actions_box = hbox(px(8))
        self.locate_button = icon_button(
            "locate",
            _("Показать активный каталог в дереве"),
            self.focus_active_directory,
        )
        self.actions_box.append(self.locate_button)
        self.hide_button = icon_button("min", _("Скрыть панель"), self.hide)
        self.actions_box.append(self.hide_button)
        # Section actions belong to the sections, which are built later; they
        # are created by _build_actions and placed before «скрыть».
        self.buttons: dict[str, Gtk.Button] = {}
        self._button_sections: dict[str, str] = {}
        header.append(self.actions_box)
        return header

    def _build_panel(
        self,
        parent: Gtk.Window,
        places: Sequence[Place],
        places_state: PlacesState,
        bookmarks_section: BookmarksSection,
        low_space_gib: int,
        on_mount: Callable[[str], None],
        on_unmount: Callable[[Path], None],
        on_stop: Callable[[Path], None],
    ) -> Gtk.Revealer:
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        panel.add_css_class("volna-panel")
        panel.add_css_class("volna-panel-left")
        panel.set_size_request(self._width, -1)
        panel.set_vexpand(True)
        # The history rows expand inside the panel; without this explicit
        # hexpand=False (hexpand-set) that expand would propagate up to the
        # workspace, and the panel would take width from the editor.
        panel.set_hexpand(False)

        # The body is a stack of sections. Each section owns its page and its
        # fill policy; the panel only registers them under the ids stored in
        # ``settings.json`` (design/decisions/panels/network.md).
        self.places_section = PlacesSection(
            places,
            places_state,
            self._host.navigate,
            bookmarks_section.book,
            on_mount=on_mount,
        )
        self.files_section = FilesSection(self._host.navigate)
        self.network_section = NetworkSection(
            self._host.navigate,
            self._host.note,
            parent,
            on_error=self._network_error,
        )
        self.sections: dict[str, LeftSection] = {
            section.id: section
            for section in (
                self.places_section,
                self.files_section,
                bookmarks_section,
                HistorySection(self._on_history_select),
                DevicesSection(
                    self._host.navigate,
                    low_space_gib,
                    on_mount=on_mount,
                    on_unmount=on_unmount,
                    on_stop=on_stop,
                    on_error=self._device_error,
                ),
                self.network_section,
            )
        }

        # A volume that appears or goes away refreshes the rows that show the
        # mount table (design/decisions/panels/devices-live-update.md). The
        # watcher owns the event and coalesces the burst; the panel refreshes
        # the section and the «Места» group, including hidden ones, so opening
        # it never shows a stale list.
        self._devices_watch = DeviceWatcher(self.volumes_changed)
        if not self._devices_watch.available:
            self._journal.record(
                Level.WARNING,
                "devices",
                _("Живое обновление томов недоступно"),
                self._devices_watch.problem,
            )
        if not self._devices_watch.volumes_available:
            self._journal.record(
                Level.WARNING,
                "devices",
                _("Список несмонтированных томов недоступен"),
                self._devices_watch.volumes_problem,
            )

        self.stack = Gtk.Stack()
        self.stack.set_vexpand(True)
        for section in self.sections.values():
            self.stack.add_named(section.widget, section.id)
        self.stack.set_visible_child_name(self._section)
        self._build_actions()
        self._on_section_changed(self._section)
        panel.append(self.stack)

        self.panel = panel
        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        revealer.set_transition_duration(120)
        revealer.set_child(panel)
        revealer.set_reveal_child(self._open)
        revealer.connect("notify::child-revealed", self._on_revealed)
        return revealer

    # -- visibility -------------------------------------------------------

    def hide(self) -> None:
        self.set_open(False)

    def set_open(self, open_: bool) -> None:
        if open_ == self._open:
            return

        self._hold_reflow()
        self._open = open_
        self._splitter.set_resizable(open_)
        if open_:
            # The grip slides in with the panel; closing hides it only after the
            # reveal has settled, so the boundary does not jump.
            self._splitter.set_visible(True)
        self.widget.set_reveal_child(open_)
        self._header_revealer.set_reveal_child(open_)
        self._sync_rail()

        if not open_ and self._rail is not None:
            # Focus was on a control in the header that is going away.
            self._rail.focus(self._section)

    def on_rail_clicked(self, section: str) -> None:
        """A rail button: show its section, or hide the panel already showing it."""
        if section == self._section and self._open:
            self.set_open(False)
            return

        self._set_section(section)
        self.set_open(True)
        self.sections[section].on_open(self._host.active_tab())
        self.sync_action_states()

    def _set_section(self, section: str) -> None:
        if section == self._section:
            return

        self._section = section
        self.stack.set_visible_child_name(section)
        self.title_label.set_text(LEFT_SECTIONS[section])
        self._on_section_changed(section)
        self._sync_rail()

    def _sync_rail(self) -> None:
        if self._rail is not None:
            self._rail.set_state(self._section, self._open)

    # -- size -------------------------------------------------------------

    def _on_splitter_begin(self) -> None:
        self._drag_start = self._width
        # A drag has an explicit end, so it holds the reflow without the
        # reveal's safety timer: a slow drag must not re-chunk mid-way. A
        # reveal that is still settling hands its timer over to the drag.
        if self._reflow_timeout is not None:
            GLib.source_remove(self._reflow_timeout)
            self._reflow_timeout = None
        self._hold_reflow(timeout=False)

    def _on_splitter_update(self, offset_x: float, _offset_y: float) -> None:
        if self._drag_start is None:
            return

        self._set_width(self._drag_start + round(offset_x))

    def _on_splitter_end(self) -> None:
        self._drag_start = None
        self._release_reflow()

    def _set_width(self, width: int) -> None:
        """Apply a device width to the panel and the header that sits above it."""
        width = max(px(LEFT_MIN_WIDTH), min(px(LEFT_MAX_WIDTH), width))
        if width == self._width:
            return

        self._width = width
        self.panel.set_size_request(width, -1)
        self.header.set_size_request(width, -1)

    def _hold_reflow(self, *, timeout: bool = True) -> None:
        """Defer the editor's reflow until the panel reveal has settled.

        The reveal resizes the editor over a handful of frames; re-chunking on
        each intermediate column count made the slide miss its frame deadline.
        The view re-chunks once at the final width instead. A splitter drag
        passes ``timeout=False``: it ends on the pointer release, and a slow
        drag must keep holding rather than re-chunk every 500 ms.
        """
        tab = self._host.active_tab()
        if self.reflow_tab is not None or tab is None:
            return

        self.reflow_tab = tab
        tab.hold_reflow()
        # A revealer that is not mapped, or a transition interrupted by another
        # toggle, may never report the settled state: release on a timer.
        if timeout:
            self._reflow_timeout = GLib.timeout_add(500, self._release_reflow)

    def _on_revealed(
        self, revealer: Gtk.Revealer, _pspec: object | None = None
    ) -> None:
        if revealer.get_child_revealed() != self._open:
            return

        self._release_reflow()

    def _release_reflow(self) -> bool:
        timeout = self._reflow_timeout
        self._reflow_timeout = None
        if timeout is not None:
            GLib.source_remove(timeout)

        # The slide is over (or its timeout fired): a hidden panel also hides
        # the grip, an open one keeps it on the boundary.
        self._splitter.set_visible(self._open)

        tab = self.reflow_tab
        self.reflow_tab = None
        if tab is not None:
            tab.release_reflow()

        return False

    # -- header actions ---------------------------------------------------

    def _build_actions(self) -> None:
        """Create one header button per section action, hidden until its section.

        The row order is focus button, the section's own actions, «скрыть»:
        actions are appended after «скрыть» and moved back in front of it, so
        creating one never disturbs another and «скрыть» stays last.
        ``Gtk.Widget.insert_before``/``insert_after`` misread their parent
        argument in this PyGObject build (they dispatch to the widget's own
        parent), so ordering sticks to the box's own API.
        """
        for section in self.sections.values():
            for action in section.actions:
                button = icon_button(
                    action.glyph, action.tooltip, partial(self._on_action, action)
                )
                button.set_visible(False)
                self.actions_box.append(button)
                self.actions_box.reorder_child_after(
                    button, self.hide_button.get_prev_sibling()
                )
                self.buttons[action.id] = button
                self._button_sections[action.id] = section.id
                self._apply_action_state(action, button)

    def _on_action(self, action: LeftAction) -> None:
        action.activate()
        self.sync_action_states()

    def sync_action_states(self) -> None:
        """Re-apply every section action's state to its header button."""
        for section in self.sections.values():
            for action in section.actions:
                button = self.buttons.get(action.id)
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

    def _on_section_changed(self, section: str) -> None:
        """Show the actions of ``section`` and only those."""
        shows_locate = self.sections[section].shows_locate
        for button_id, button in self.buttons.items():
            button.set_visible(self._button_sections[button_id] == section)
        self.locate_button.set_visible(shows_locate)

    def set_locate_sensitive(self, sensitive: bool) -> None:
        """The locate action needs a real directory; the virtual trash has none."""
        self.locate_button.set_sensitive(sensitive)

    # -- tabs and sections ------------------------------------------------

    def focus_active_directory(self, *, focus: bool = True) -> None:
        """Reveal the active tab's directory in the files tree (D34)."""
        tab = self._host.active_tab()
        if tab is None or is_trash_location(tab.path):
            return

        self.files_section.reveal(tab.path, focus=focus)
        self.sync_action_states()

    def tab_activated(self, tab: DirectoryTab, *, initial: bool = False) -> None:
        """The window switched tabs: mark the directory and refill what follows."""
        self.files_section.set_active(tab)
        section = self.sections[self._section]
        if initial or section.follows_tab:
            section.refresh(tab)
            self.sync_action_states()

    def tab_navigated(self, tab: DirectoryTab) -> None:
        """The active tab moved: mark the directory and refill what follows.

        The tree marks the active tab's directory on every switch and
        navigation, but never expands or scrolls to it
        (design/decisions/panels/files-active-mark.md).
        """
        self.files_section.set_active(tab)
        section = self.sections[self._section]
        if section.follows_tab:
            section.refresh(tab)

    def _on_history_select(self, index: int) -> None:
        tab = self._host.active_tab()
        if tab is None:
            return

        entries = tab.history_entries
        if not 0 <= index < len(entries) or entries[index] == tab.path:
            return

        tab.go_to_history(index)

    # -- what the window asks for -----------------------------------------

    def volumes_changed(self) -> None:
        """The mount table changed: rebuild the rows that show volumes."""
        self.places_section.refresh_devices()
        self.sections["devices"].refresh(self._host.active_tab())

    def refresh_bookmarks(self) -> None:
        """A bookmark was added, renamed or removed."""
        self.places_section.refresh_bookmarks()

    def set_places_state(self, state: PlacesState) -> None:
        """The settings window hid a «Места» row or switched one of its groups."""
        self.places_section.set_state(state)

    def set_low_space(self, gib: int) -> None:
        """Apply a new red threshold to the device list."""
        section = self.sections.get("devices")
        if isinstance(section, DevicesSection):
            section.panel.set_low_space_threshold(gib)
            section.refresh(self._host.active_tab())

    def _device_error(self, message: str) -> None:
        """The mount table is unreadable: the page is empty, the journal says why."""
        self._journal.record(
            Level.WARNING, "devices", message, _("/proc/mounts недоступен для чтения")
        )

    def _network_error(self, text: str) -> None:
        self._journal.record(Level.ERROR, "network", text)
        self._host.note(text)

    def close(self) -> None:
        """Release the watcher, the sections and the reflow hold with the window."""
        self._devices_watch.close()
        for section in self.sections.values():
            section.close()

        if self._reflow_timeout is not None:
            GLib.source_remove(self._reflow_timeout)
            self._reflow_timeout = None
        self.reflow_tab = None
