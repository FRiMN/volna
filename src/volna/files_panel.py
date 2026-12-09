"""Left panel section «Файлы»: a lazily expanded directory tree.

Directories only, rooted at the filesystem root so the focus action can reveal
any directory an active tab can visit. Children are read when a node is
expanded, never recursively; a node caches its children for the session, and a
reveal re-reads an already expanded level only when the wanted child is missing
(the directory may have been created after the level was first read).

The section does not follow tab switches (design/decisions/panels/files-tree.md):
the window asks for a reveal when the section opens and when the focus button
is pressed. Clicking a row (or Enter on it) opens that directory in the active
tab; expanding a row with the arrow does not navigate.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from .glyph import adapt_icon, icon_path  # noqa: E402
from .naming import tab_title  # noqa: E402
from .size import px  # noqa: E402
from .trash import is_trash_location  # noqa: E402
from .tree import subdirectories  # noqa: E402


class DirectoryNode(GObject.Object):
    """One directory row: its path and the children read on demand."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.children = Gio.ListStore(item_type=DirectoryNode)
        self.loaded = False
        self.error: str | None = None

    def load(self) -> None:
        """Read the children once; keep an unreadable directory empty."""
        if self.loaded:
            return

        self._fill()

    def reload(self) -> None:
        """Read the children again, replacing the cached list."""
        self._fill()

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
            paths = subdirectories(self.path)
        except OSError as exc:
            self.error = str(exc)
            self.children.splice(0, self.children.get_n_items(), [])
            return

        # One splice, not an append per child: every append is a separate
        # items-changed, and the tree model rebinds rows on each one. Expanding
        # a home directory with a few hundred subdirectories turned that into a
        # freeze; one batch keeps the bind count proportional to what is shown
        # (R-GTK-FACTORY).
        children = [DirectoryNode(path) for path in paths]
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
        self._view.update_property([Gtk.AccessibleProperty.LABEL], ["Дерево каталогов"])
        self._view.connect("activate", self._on_activated)
        # One notify::expanded handler per bound row: TreeListRow has no
        # expansion signal on the model, and a row object may be re-bound to
        # other items while the list scrolls.
        self._expanded_handlers: dict[Gtk.ListItem, int] = {}
        self._pending_scroll: int | None = None

        self.widget = Gtk.ScrolledWindow()
        self.widget.add_css_class("volna-files")
        self.widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.widget.set_vexpand(True)
        self.widget.set_child(self._view)
        self.widget.connect("map", lambda *_args: self._schedule_scroll())

    # -- public ---------------------------------------------------------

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

    # -- model and rows -------------------------------------------------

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
        expander = Gtk.TreeExpander()
        expander.add_css_class("volna-files-expander")
        expander.set_hexpand(True)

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
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_hexpand(True)
        content.append(name)

        expander.set_child(content)
        # Row widgets are recycled: keep the parts reachable from the binding.
        expander._volna_glyph = glyph
        expander._volna_name = name
        item.set_child(expander)

    def _bind_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        row = item.get_item()
        if not isinstance(row, Gtk.TreeListRow):
            return

        node = row.get_item()
        if not isinstance(node, DirectoryNode):
            return

        expander = item.get_child()
        if not isinstance(expander, Gtk.TreeExpander):
            return

        expander.set_list_row(row)
        glyph: Gtk.Image = expander._volna_glyph
        name: Gtk.Label = expander._volna_name
        name.set_text(tab_title(node.path))
        glyph_name = "home" if node.path == Path.home() else "folder-filled"
        glyph.set_from_file(str(icon_path(glyph_name, px(16))))
        glyph.set_pixel_size(px(16))
        adapt_icon(glyph, glyph_name)

        tooltip = str(node.path)
        expander.set_tooltip_text(tooltip)
        expander.update_property([Gtk.AccessibleProperty.DESCRIPTION], [tooltip])

        handler = row.connect("notify::expanded", self._on_expanded)
        self._expanded_handlers[item] = handler

    def _unbind_row(
        self, _factory: Gtk.SignalListItemFactory, item: Gtk.ListItem
    ) -> None:
        handler = self._expanded_handlers.pop(item, None)
        row = item.get_item()
        if handler is not None and isinstance(row, Gtk.TreeListRow):
            row.disconnect(handler)

        expander = item.get_child()
        if isinstance(expander, Gtk.TreeExpander):
            expander.set_list_row(None)

    def _on_expanded(self, row: Gtk.TreeListRow, _pspec: GObject.ParamSpec) -> None:
        if not row.get_expanded():
            return

        node = row.get_item()
        if isinstance(node, DirectoryNode):
            # Fill the child store after the expansion signal, not inside it:
            # the tree model is walking its rows while the arrow toggles, and
            # mutating the store re-enters that walk.
            GLib.idle_add(self._load_node, node)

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
