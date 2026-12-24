"""Left panel section «Файлы»: a lazily expanded directory tree.

Directories only, rooted at the filesystem root so the focus action can reveal
any directory an active tab can visit. Children are read when a node is
expanded, never recursively; a node caches its children for the session, and a
reveal re-reads an already expanded level only when the wanted child is missing
(the directory may have been created after the level was first read).

The section does not follow tab switches (design/decisions/panels/files-tree.md):
the window asks for a reveal when the section opens and when the focus button
is pressed. It does mark the active tab's directory in place
(design/decisions/panels/files-active-mark.md), without expanding or scrolling.
Clicking a row (or Enter on it) opens that directory in the active tab;
expanding a row with the arrow does not navigate.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GLib, GObject, Gtk  # noqa: E402

from .glyph import adapt_icon, icon, texture  # noqa: E402
from .naming import tab_title  # noqa: E402
from .size import px  # noqa: E402
from .transfer_dnd import DragSession, install_fixed_zone  # noqa: E402
from .trash import is_trash_location  # noqa: E402
from .tree import has_subdirectories, subdirectories  # noqa: E402


def _runs(indices: list[int]) -> list[tuple[int, int]]:
    """Consecutive runs of ascending indices as ``(start, count)`` pairs."""
    if not indices:
        return []

    runs: list[tuple[int, int]] = []
    start = previous = indices[0]
    for index in indices[1:]:
        if index == previous + 1:
            previous = index
            continue

        runs.append((start, previous - start + 1))
        start = previous = index

    runs.append((start, previous - start + 1))
    return runs


class DirectoryNode(GObject.Object):
    """One directory row: its path and the children read on demand."""

    def __init__(self, path: Path, *, show_hidden: bool = True) -> None:
        super().__init__()
        self.path = path
        self.show_hidden = show_hidden
        self.children = Gio.ListStore(item_type=DirectoryNode)
        self.loaded = False
        self.error: str | None = None
        self._has_subdirectories: bool | None = None

    def set_show_hidden(self, show_hidden: bool) -> None:
        """Apply the dot-directory filter to this subtree.

        The cached twisty answer was computed under the old filter, so it is
        forgotten here: a row bound under one filter would otherwise keep a
        dead or unearned arrow after the filter flips
        (R-STATE-CONTRAST, R-PREDICT).
        """
        self.show_hidden = show_hidden
        self._has_subdirectories = None
        for child in self.children:
            if isinstance(child, DirectoryNode):
                child.set_show_hidden(show_hidden)

    def has_subdirectories(self) -> bool:
        """Whether the row gets a twisty; reads one entry, then caches.

        The full child list is only read on expansion, so an empty directory
        must answer without that read; otherwise every leaf would show a
        twisty that expands to nothing.
        """
        if self.loaded:
            return self.children.get_n_items() > 0

        if self._has_subdirectories is None:
            self._has_subdirectories = has_subdirectories(
                self.path, show_hidden=self.show_hidden
            )

        return self._has_subdirectories

    def load(self) -> None:
        """Read the children once; keep an unreadable directory empty."""
        if self.loaded:
            return

        self._fill()

    def reload(self) -> None:
        """Read the children again, replacing the cached list."""
        self._has_subdirectories = None
        self._fill()

    def refresh(self) -> None:
        """Apply the current listing to the cached children in place.

        Existing nodes stay, so their rows keep the expansion the user set;
        only vanished paths are removed and new ones inserted in sorted
        position. Replacing the whole list would collapse every level that
        the refresh was asked to keep. Each contiguous run is one splice, so
        a large change does not rebind rows once per child (R-GTK-FACTORY).
        """
        if not self.loaded:
            return

        try:
            paths = subdirectories(self.path, show_hidden=self.show_hidden)
        except OSError as exc:
            self.error = str(exc)
            self._has_subdirectories = False
            self.children.splice(0, self.children.get_n_items(), [])
            return

        self.error = None
        self._has_subdirectories = bool(paths)
        wanted = set(paths)
        present = {
            child.path for child in self.children if isinstance(child, DirectoryNode)
        }

        removed = [
            index
            for index, child in enumerate(self.children)
            if isinstance(child, DirectoryNode) and child.path not in wanted
        ]
        for start, count in reversed(_runs(removed)):
            self.children.splice(start, count, [])

        run: list[DirectoryNode] = []
        position = 0
        for path in paths:
            if path in present:
                if run:
                    self.children.splice(position, 0, run)
                    position += len(run)
                    run = []

                position += 1
                continue

            run.append(DirectoryNode(path, show_hidden=self.show_hidden))

        if run:
            self.children.splice(position, 0, run)

    def search(self, path: Path) -> int | None:
        """Position of the child at ``path``, or ``None`` when it is absent."""
        for index in range(self.children.get_n_items()):
            child = self.children.get_item(index)
            if isinstance(child, DirectoryNode) and child.path == path:
                return index
        return None

    def _fill(self) -> None:
        self.loaded = True
        self.error = None
        try:
            paths = subdirectories(self.path, show_hidden=self.show_hidden)
        except OSError as exc:
            self.error = str(exc)
            self._has_subdirectories = False
            self.children.splice(0, self.children.get_n_items(), [])
            return

        self._has_subdirectories = bool(paths)
        # One splice, not an append per child: every append is a separate
        # items-changed, and the tree model rebinds rows on each one. Expanding
        # a home directory with a few hundred subdirectories turned that into a
        # freeze; one batch keeps the bind count proportional to what is shown
        # (R-GTK-FACTORY).
        children = [DirectoryNode(path, show_hidden=self.show_hidden) for path in paths]
        self.children.splice(0, self.children.get_n_items(), children)


class FilesPanel:
    """A directory tree with reveal-on-request and click-to-navigate.

    ``on_activate`` receives the directory of the activated row; the window
    navigates the active tab there. The panel owns no navigation policy.
    """

    def __init__(self, on_activate: Callable[[Path], None]) -> None:
        self._on_activate = on_activate

        self._root = DirectoryNode(Path("/"))
        roots = Gio.ListStore(item_type=DirectoryNode)
        roots.append(self._root)
        self._model = Gtk.TreeListModel.new(roots, False, False, self._children_of)
        self._selection = Gtk.SingleSelection()
        # Construct properties run after the model is attached, which selects
        # the first item; set the policy first and attach the model last.
        self._selection.set_autoselect(False)
        self._selection.set_can_unselect(True)
        self._selection.set_model(self._model)
        self._view = Gtk.ListView(model=self._selection, factory=self._factory())
        self._view.add_css_class("volna-files-list")
        self._view.set_single_click_activate(True)
        self._view.update_property(
            [Gtk.AccessibleProperty.LABEL], [_("Дерево каталогов")]
        )
        self._view.connect("activate", self._on_activated)
        self._pending_scroll: int | None = None
        # The current location of the active tab is marked, not revealed: the
        # tree keeps the expansion and selection the user set (design/decisions/
        # panels/files-active-mark.md). Bound rows are tracked so a tab switch
        # only restyles what is on screen instead of rebinding the list.
        self._active_path: Path | None = None
        self._bound_rows: dict[Gtk.Box, Path] = {}
        self._dnd: DragSession | None = None

        self.widget = Gtk.ScrolledWindow()
        self.widget.add_css_class("volna-files")
        # Long names are laid out in full and the tree pans sideways instead of
        # ellipsizing them: the panel can be narrow, the name still readable.
        self.widget.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.widget.set_vexpand(True)
        self.widget.set_child(self._view)
        self.widget.connect("map", lambda *_args: self._schedule_scroll())

    # -- public ---------------------------------------------------------

    def accept_drops(self, session: DragSession) -> None:
        """Let listing drags be dropped on directory rows.

        Set before the first row is built: a row installs its zone once, when
        it is created, and reads the path it shows at event time (R-REBIND).
        """
        self._dnd = session

    def set_show_hidden(self, show_hidden: bool) -> None:
        """Switch visibility of dot-directories and refresh the loaded tree."""
        if show_hidden == self._root.show_hidden:
            return

        self._root.set_show_hidden(show_hidden)
        self.reload_loaded()

    def show_hidden(self) -> bool:
        """Whether dot-directories are included in the tree."""
        return self._root.show_hidden

    def set_active_path(self, path: Path | None) -> None:
        """Mark ``path`` as the active tab's directory; ``None`` clears it.

        The tree is not expanded or scrolled: D34 keeps following out of the
        panel. Only bound rows are restyled, so switching tabs costs no model
        walk and no bind.
        """
        target = None
        if path is not None and not is_trash_location(path):
            candidate = Path(os.path.abspath(path))
            if candidate.is_absolute() and candidate.parts[0] == "/":
                target = candidate

        if target == self._active_path:
            return

        self._active_path = target
        for node_row, row_path in self._bound_rows.items():
            self._apply_marker(node_row, row_path == target)

    def active_path(self) -> Path | None:
        """Directory marked as the active tab's current location."""
        return self._active_path

    def reveal(self, path: Path, *, focus: bool = False) -> bool:
        """Expand the ancestors of ``path``, select and scroll to its row.

        ``focus`` moves keyboard focus into the tree, for the focus button.
        Returns ``False`` when the path is not on the filesystem root or a
        directory on the way is gone.
        """
        if is_trash_location(path):
            return False
        target = Path(os.path.abspath(path))
        if not target.is_absolute() or target.parts[0] != "/":
            return False

        row = self._model.get_row(0)
        if row is None:
            return False

        node = row.get_item()
        if not isinstance(node, DirectoryNode):
            return False

        current = Path("/")
        for name in target.parts[1:]:
            current = current / name
            index = self._child_index(node, current)
            if index is None:
                return False

            if not row.get_expanded():
                row.set_expanded(True)
                node_row = getattr(row, "_volna_node_row", None)
                if isinstance(node_row, Gtk.Box):
                    self._sync_twisty(node_row, row)

            child = row.get_child_row(index)
            if child is None:
                return False

            row = child
            node = row.get_item()
            if not isinstance(node, DirectoryNode):
                return False

        position = self._position_of(node)
        if position is None:
            return False

        self._selection.set_selected(position)
        self._pending_scroll = position
        self._schedule_scroll()
        if focus and self.widget.get_mapped():
            self._view.grab_focus()

        return True

    def selected_path(self) -> Path | None:
        """Path of the selected row, or ``None`` while nothing is selected."""
        row = self._selection.get_selected_item()
        if not isinstance(row, Gtk.TreeListRow):
            return None

        node = row.get_item()
        if not isinstance(node, DirectoryNode):
            return None

        return node.path

    def reload_loaded(self) -> None:
        """Read every loaded level again, keeping the expansion and selection.

        Reveal can only correct the levels on its way to the active directory;
        a level expanded elsewhere keeps what it read the first time. The
        children lists are updated in place (see :meth:`DirectoryNode.refresh`),
        so rows survive and nothing collapses.
        """
        if not self._root.loaded:
            return

        self._refresh_tree(self._root)
        self._sync_bound_twisties()

    # -- model and rows -------------------------------------------------

    def _sync_bound_twisties(self) -> None:
        """Re-ask the twisty of every visible row after the tree changed.

        ``reload_loaded`` only refreshes levels that were read; a row whose
        children are all filtered out was never loaded, so only the bound row
        can notice that its arrow no longer leads anywhere. Bound rows are the
        visible ones, so this costs a read per visible node, not a tree walk.
        """
        for node_row in self._bound_rows:
            twisty = getattr(node_row, "_volna_twisty", None)
            row = getattr(twisty, "_volna_row", None)
            if isinstance(row, Gtk.TreeListRow):
                self._sync_twisty(node_row, row)

    def _refresh_tree(self, node: DirectoryNode) -> None:
        children = [
            child for child in node.children if isinstance(child, DirectoryNode)
        ]
        for child in children:
            self._refresh_tree(child)

        node.refresh()

    def _children_of(self, item: GObject.Object) -> Gio.ListModel | None:
        return item.children if isinstance(item, DirectoryNode) else None

    def _factory(self) -> Gtk.SignalListItemFactory:
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        factory.connect("unbind", self._unbind_row)
        return factory

    def _setup_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        node_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(2))
        node_row.add_css_class("volna-files-node")
        node_row.set_hexpand(True)
        if self._dnd is not None:
            install_fixed_zone(node_row, self._dnd, self._row_path(node_row))

        # Indentation and the twisty are ours, not Gtk.TreeExpander's: the
        # builtin arrow takes its icon from the GTK theme (Breeze has no
        # `expander` rule at all), and hovering it makes GTK log a
        # gtk_widget_compute_point critical (R-GTK-AFFORDANCE).
        indent = Gtk.Box()
        indent.add_css_class("volna-files-indent")
        node_row.append(indent)

        twisty = Gtk.Button()
        twisty.add_css_class("volna-files-twisty")
        twisty.set_valign(Gtk.Align.CENTER)
        twisty.set_child(icon("down", px(12)))
        twisty.connect("clicked", self._on_twisty_clicked)
        node_row.append(twisty)

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        content.add_css_class("volna-files-row")
        content.set_hexpand(True)

        glyph = Gtk.Image()
        glyph.set_pixel_size(px(16))
        glyph.set_halign(Gtk.Align.CENTER)
        glyph.set_valign(Gtk.Align.CENTER)
        content.append(glyph)

        name = Gtk.Label(xalign=0.0)
        name.add_css_class("volna-files-name")
        name.set_hexpand(True)
        content.append(name)

        # The marker slot is always reserved, so showing the dot never changes
        # the row's measured width or height (R-GTK-GEOMETRY). An accent dot
        # plus a bold name reads without colour, unlike a fill alone.
        marker_slot = Gtk.Box()
        marker_slot.add_css_class("volna-files-marker-slot")
        marker_slot.set_size_request(px(10), -1)
        marker_slot.set_valign(Gtk.Align.CENTER)
        marker = Gtk.Box()
        marker.add_css_class("volna-files-marker")
        marker.set_size_request(px(6), px(6))
        marker.set_halign(Gtk.Align.CENTER)
        marker.set_valign(Gtk.Align.CENTER)
        marker.set_visible(False)
        marker_slot.append(marker)
        content.append(marker_slot)

        node_row.append(content)
        # A path tooltip is asked for only while the pointer is over the row:
        # set_tooltip_text() per bind makes GTK create an accessible tooltip
        # object for every new row, and 500 children then spent 2.8 s in the
        # bind of 178 visible rows alone (R-GTK-FACTORY).
        content.set_has_tooltip(True)
        content.connect("query-tooltip", self._on_row_tooltip)

        # Row widgets are recycled: keep the parts reachable from the binding.
        node_row._volna_indent = indent
        node_row._volna_twisty = twisty
        node_row._volna_glyph = glyph
        node_row._volna_name = name
        node_row._volna_content = content
        node_row._volna_marker = marker
        item.set_child(node_row)

    def _row_path(self, node_row: Gtk.Box) -> Callable[[], Path | None]:
        """The directory a recycled row shows now, read when a drop asks."""

        def path() -> Path | None:
            return self._bound_rows.get(node_row)

        return path

    def _bind_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        row = item.get_item()
        if not isinstance(row, Gtk.TreeListRow):
            return

        node = row.get_item()
        if not isinstance(node, DirectoryNode):
            return

        node_row = item.get_child()
        if not isinstance(node_row, Gtk.Box):
            return

        indent: Gtk.Box = node_row._volna_indent
        depth = row.get_depth()
        # Re-setting the same request on every bind invalidates the ListView's
        # layout and makes it re-bind every row; only a depth change needs a
        # new request (R-GTK-FACTORY).
        if getattr(node_row, "_volna_depth", None) != depth:
            node_row._volna_depth = depth
            indent.set_size_request(depth * px(16), -1)

        twisty: Gtk.Button = node_row._volna_twisty
        twisty._volna_row = row

        glyph: Gtk.Image = node_row._volna_glyph
        name: Gtk.Label = node_row._volna_name
        title = tab_title(node.path)
        if name.get_text() != title:
            name.set_text(title)

        # «Файлы» и «Места» — соседние разделы одного рейла, поэтому дерево
        # рисует каталог тем же нейтральным контуром, что и строки «Мест»,
        # а не синим глифом содержимого (design/spec/02-design-tokens.md §6).
        glyph_name = "home" if node.path == Path.home() else "folder"
        # Setting the same paintable again invalidates the row's measure; the
        # ListView then re-binds every row, and an expansion of 500 children
        # turned into 232 000 binds (R-GTK-FACTORY, R-REBIND).
        if getattr(glyph, "_volna_glyph", None) != glyph_name:
            glyph._volna_glyph = glyph_name
            glyph.set_from_paintable(texture(glyph_name, px(16)))
            glyph.set_pixel_size(px(16))
            adapt_icon(glyph, glyph_name)

        row._volna_node_row = node_row
        self._bound_rows[node_row] = node.path
        self._apply_marker(node_row, node.path == self._active_path)
        self._sync_twisty(node_row, row)

    def _apply_marker(self, node_row: Gtk.Box, active: bool) -> None:
        """Reflect the active-tab state on one bound row."""
        marker: Gtk.Box = node_row._volna_marker
        if marker.get_visible() != active:
            marker.set_visible(active)

        content: Gtk.Box = node_row._volna_content
        if content.has_css_class("is-current") != active:
            if active:
                content.add_css_class("is-current")
            else:
                content.remove_css_class("is-current")

        name: Gtk.Label = node_row._volna_name
        accessible = (
            _("%(name)s (активный каталог)") % {"name": name.get_text()}
            if active
            else name.get_text()
        )
        if getattr(node_row, "_volna_accessible", None) != accessible:
            node_row._volna_accessible = accessible
            name.update_property([Gtk.AccessibleProperty.LABEL], [accessible])

    def _on_row_tooltip(
        self,
        widget: Gtk.Widget,
        _x: int,
        _y: int,
        _keyboard: bool,
        tooltip: Gtk.Tooltip,
    ) -> bool:
        path = self._tooltip_path(widget)
        if path is None:
            return False

        tooltip.set_text(path)
        return True

    def _tooltip_path(self, widget: Gtk.Widget) -> str | None:
        """The path of the row whose content is ``widget``, if any."""
        node_row = widget.get_parent()
        if not isinstance(node_row, Gtk.Box):
            return None

        twisty = getattr(node_row, "_volna_twisty", None)
        row = getattr(twisty, "_volna_row", None)
        if not isinstance(row, Gtk.TreeListRow):
            return None

        node = row.get_item()
        return str(node.path) if isinstance(node, DirectoryNode) else None

    def _unbind_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        node_row = item.get_child()
        if isinstance(node_row, Gtk.Box):
            self._bound_rows.pop(node_row, None)
            twisty: Gtk.Button = node_row._volna_twisty
            twisty._volna_row = None

    def _on_twisty_clicked(self, button: Gtk.Button) -> None:
        row = getattr(button, "_volna_row", None)
        node_row = button.get_parent()
        if not isinstance(row, Gtk.TreeListRow) or not isinstance(node_row, Gtk.Box):
            return

        expanded = not row.get_expanded()
        node = row.get_item()
        row.set_expanded(expanded)
        if expanded and isinstance(node, DirectoryNode):
            # Fill the child store after the expansion signal, not inside it:
            # the tree model is walking its rows while the row toggles, and
            # mutating the store re-enters that walk.
            GLib.idle_add(self._load_node, node)

        self._sync_twisty(node_row, row)

    def _sync_twisty(self, node_row: Gtk.Box, row: Gtk.TreeListRow) -> None:
        twisty: Gtk.Button = node_row._volna_twisty

        node = row.get_item()
        expandable = isinstance(node, DirectoryNode) and node.has_subdirectories()
        if twisty.get_sensitive() != expandable:
            twisty.set_sensitive(expandable)
        opacity = 1.0 if expandable else 0.0
        if twisty.get_opacity() != opacity:
            twisty.set_opacity(opacity)

        collapsed = not row.get_expanded()
        if twisty.has_css_class("is-collapsed") != collapsed:
            if collapsed:
                twisty.add_css_class("is-collapsed")
            else:
                twisty.remove_css_class("is-collapsed")

        label = _("Развернуть") if collapsed else _("Свернуть")
        if getattr(twisty, "_volna_label", None) != label:
            twisty._volna_label = label
            twisty.update_property([Gtk.AccessibleProperty.LABEL], [label])

    @staticmethod
    def _load_node(node: DirectoryNode) -> bool:
        node.load()
        return False

    def _on_activated(self, _view: Gtk.ListView, position: int) -> None:
        row = self._model.get_row(position)
        if row is None:
            return

        node = row.get_item()
        if isinstance(node, DirectoryNode):
            self._on_activate(node.path)

    # -- reveal helpers -------------------------------------------------

    def _child_index(self, node: DirectoryNode, path: Path) -> int | None:
        """Index of ``path`` under ``node``; re-read a level that changed."""
        was_loaded = node.loaded
        node.load()
        index = node.search(path)
        if index is None and was_loaded and node.error is None:
            node.reload()
            index = node.search(path)

        return index

    def _position_of(self, node: DirectoryNode) -> int | None:
        """Flat position of ``node`` in the expanded model."""
        for position in range(self._model.get_n_items()):
            row = self._model.get_row(position)
            if row is not None and row.get_item() is node:
                return position

        return None

    def _schedule_scroll(self) -> None:
        GLib.idle_add(self._scroll_pending)

    def _scroll_pending(self) -> bool:
        position = self._pending_scroll
        if position is None or not self.widget.get_mapped():
            # The map handler retries once the panel is on screen.
            return False

        self._pending_scroll = None
        self._view.scroll_to(position, Gtk.ListScrollFlags.NONE)
        return False
