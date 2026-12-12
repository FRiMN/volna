"""Left panel «Файлы»: the directory tree renderer and its reveal action.

The panel needs a display, so the module runs under the private Xvfb from
``conftest`` and skips when Xvfb or GTK4 is unavailable.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("gi")


def _walk(widget: object):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _twisties(widget: object) -> list[object]:
    return [
        child for child in _walk(widget) if child.has_css_class("volna-files-twisty")
    ]


def _twisty_for(panel: object, path: Path) -> object:
    return next(
        twisty
        for twisty in _twisties(panel.widget)
        if twisty.get_sensitive() and twisty._volna_row.get_item().path == path
    )


def _node_row_for(panel: object, path: Path) -> object:
    return next(
        twisty.get_parent()
        for twisty in _twisties(panel.widget)
        if twisty._volna_row.get_item().path == path
    )


def _marked(panel: object, path: Path) -> bool:
    node_row = _node_row_for(panel, path)
    assert node_row._volna_content.has_css_class("is-current") == bool(
        node_row._volna_marker.get_visible()
    )
    return bool(node_row._volna_marker.get_visible())


def _present(panel: object) -> object:
    from gi.repository import Gtk

    window = Gtk.Window()
    window.set_default_size(320, 480)
    window.set_child(panel.widget)
    window.present()

    return window


def _pump(seconds: float = 0.2) -> None:
    import time

    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)


def _wait_for(predicate, seconds: float = 1.0) -> bool:
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        _pump(0.02)

    return predicate()


def _tree(tmp_path: Path) -> Path:
    (tmp_path / "b").mkdir()
    (tmp_path / "a").mkdir()
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")
    (tmp_path / "a" / "deep").mkdir()
    return tmp_path


def _panel(on_activate=None):
    from volna.files_panel import FilesPanel

    return FilesPanel(on_activate or (lambda _path: None))


def test_the_tree_draws_its_twisty_with_a_shipped_glyph(
    gtk_display, tmp_path: Path
) -> None:
    """The twisty must not come from Gtk.TreeExpander's theme icon.

    Gtk.TreeExpander paints a builtin icon whose source comes from the GTK
    theme's `expander` rule. Breeze ships none, so the arrow was blank, and
    hovering it logged a gtk_widget_compute_point critical. The row owns its
    twisty now (R-GTK-AFFORDANCE).
    """
    from gi.repository import Gtk

    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a") is True
        _pump()

        assert not any(
            isinstance(widget, Gtk.TreeExpander) for widget in _walk(panel.widget)
        )
        twisty = _twisty_for(panel, tree / "a")
        glyph = twisty.get_child()
        assert isinstance(glyph, Gtk.Image)
        assert glyph.get_paintable() is not None
    finally:
        window.destroy()


def test_a_directory_row_uses_the_neutral_folder_of_the_places_panel(
    gtk_display, tmp_path: Path
) -> None:
    """The tree is chrome: its folder matches «Места», not the blue content glyph."""
    from volna.glyph import texture
    from volna.size import px

    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a") is True
        _pump()

        glyph = _node_row_for(panel, tree / "a")._volna_glyph
        assert glyph.get_property("paintable") is texture("folder", px(16))
        # The neutral glyph is filtered on light palettes; the blue folder is not.
        assert glyph.has_css_class("volna-icon-on-light")
    finally:
        window.destroy()


def test_hidden_directories_can_be_hidden_from_the_tree(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "visible").mkdir()
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tmp_path / "visible") is True
        _pump()
        assert _node_row_for(panel, tmp_path / ".hidden")

        panel.set_show_hidden(False)
        _pump()

        assert panel.show_hidden() is False
        paths = {
            twisty._volna_row.get_item().path for twisty in _twisties(panel.widget)
        }
        assert tmp_path / ".hidden" not in paths
        assert tmp_path / "visible" in paths
    finally:
        window.destroy()


def _twisties_by_path(panel: object) -> dict[Path, object]:
    return {
        twisty._volna_row.get_item().path: twisty for twisty in _twisties(panel.widget)
    }


def test_a_folder_with_only_hidden_children_loses_its_twisty_when_they_hide(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "only_hidden" / ".git").mkdir(parents=True)
    (tmp_path / "plain").mkdir()
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tmp_path / "plain") is True
        _pump()
        assert _twisties_by_path(panel)[tmp_path / "only_hidden"].get_sensitive()

        panel.set_show_hidden(False)
        _pump()

        assert not _twisties_by_path(panel)[tmp_path / "only_hidden"].get_sensitive()
    finally:
        window.destroy()


def test_the_twisty_returns_when_hidden_children_come_back(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "only_hidden" / ".git").mkdir(parents=True)
    (tmp_path / "plain").mkdir()
    panel = _panel()
    window = _present(panel)
    try:
        panel.set_show_hidden(False)
        assert panel.reveal(tmp_path / "plain") is True
        _pump()
        assert not _twisties_by_path(panel)[tmp_path / "only_hidden"].get_sensitive()

        panel.set_show_hidden(True)
        _pump()

        assert _twisties_by_path(panel)[tmp_path / "only_hidden"].get_sensitive()
    finally:
        window.destroy()


def test_only_directories_with_children_get_a_visible_twisty(
    gtk_display, tmp_path: Path
) -> None:
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a") is True
        _pump()

        by_path = {
            twisty._volna_row.get_item().path: twisty
            for twisty in _twisties(panel.widget)
        }
        empty = by_path[tree / "b"]
        assert not empty.get_sensitive()
        assert empty.get_opacity() == 0.0

        with_children = by_path[tree / "a"]
        assert with_children.get_sensitive()
        assert with_children.get_opacity() == 1.0
    finally:
        window.destroy()


def test_the_path_tooltip_does_not_cover_the_twisty(
    gtk_display, tmp_path: Path
) -> None:
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a") is True
        _pump()

        target = tree / "a"
        twisty = _twisty_for(panel, target)
        content = twisty.get_parent()._volna_content

        assert twisty.get_tooltip_text() is None
        assert content.get_has_tooltip()
        assert content.get_tooltip_text() is None
        assert panel._tooltip_path(content) == str(target)
    finally:
        window.destroy()


def test_a_real_click_on_the_twisty_expands_without_navigating(
    gtk_display, pointer, tmp_path: Path
) -> None:
    tree = _tree(tmp_path)
    activated: list[Path] = []
    panel = _panel(activated.append)
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a") is True
        _pump()

        twisty = _twisty_for(panel, tree / "a")
        row = twisty._volna_row
        was_expanded = row.get_expanded()
        assert _wait_for(lambda: twisty.get_mapped() and twisty.get_width() > 0)

        # The click goes through XTest on a live display, where a lingering
        # window can cover the row for one attempt; retry with fresh bounds.
        for _attempt in range(3):
            x, y = pointer.origin(twisty)
            pointer.move(x + twisty.get_width() // 2, y + twisty.get_height() // 2)
            pointer.press()
            pointer.release()
            if _wait_for(lambda: row.get_expanded() is not was_expanded, 0.5):
                break

        assert row.get_expanded() is not was_expanded
        assert twisty.has_css_class("is-collapsed") == (not row.get_expanded())
        assert activated == []
    finally:
        window.destroy()


def test_the_active_tab_directory_is_marked_without_moving_the_tree(
    gtk_display, tmp_path: Path
) -> None:
    """A tab switch restyles its row; the user's selection stays put."""
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a") is True
        _pump()

        panel.set_active_path(tree / "b")
        _pump()

        assert panel.active_path() == tree / "b"
        assert _marked(panel, tree / "b")
        assert not _marked(panel, tree / "a")
        assert panel.selected_path() == tree / "a"
    finally:
        window.destroy()


def test_switching_the_marked_directory_does_not_rebind_the_tree(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    """The marker restyles bound rows; it must not make the list re-bind."""
    for index in range(120):
        (tmp_path / f"dir-{index:03d}").mkdir()

    counts = {"bind": 0}
    from volna.files_panel import FilesPanel

    original = FilesPanel._bind_row

    def counting(self, factory, item):
        counts["bind"] += 1
        return original(self, factory, item)

    monkeypatch.setattr(FilesPanel, "_bind_row", counting)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tmp_path) is True
        _pump(0.3)
        counts["bind"] = 0

        panel.set_active_path(tmp_path / "dir-000")
        _pump(0.3)

        assert counts["bind"] == 0
    finally:
        window.destroy()


def test_the_marker_is_applied_when_a_collapsed_row_is_bound_later(
    gtk_display, tmp_path: Path
) -> None:
    """The active path may point into a branch the tree had not loaded yet."""
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        panel.set_active_path(tree / "a" / "deep")
        assert panel.reveal(tree / "a" / "deep") is True
        _pump()

        assert _marked(panel, tree / "a" / "deep")
    finally:
        window.destroy()


def test_clearing_the_active_path_removes_the_marker(
    gtk_display, tmp_path: Path
) -> None:
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        panel.set_active_path(tree)
        assert panel.reveal(tree) is True
        _pump()
        assert _marked(panel, tree)

        panel.set_active_path(None)
        _pump()

        assert panel.active_path() is None
        assert not _marked(panel, tree)
    finally:
        window.destroy()


def test_nothing_is_selected_before_a_reveal(gtk_display) -> None:
    panel = _panel()

    assert panel.selected_path() is None


def test_reveal_expands_the_ancestors_and_selects_the_target(
    gtk_display, tmp_path: Path
) -> None:
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree) is True
        _pump()

        assert panel.selected_path() == tree
    finally:
        window.destroy()


def test_reveal_selects_a_deep_directory(gtk_display, tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a" / "deep") is True
        _pump()

        assert panel.selected_path() == tree / "a" / "deep"
    finally:
        window.destroy()


def test_reveal_reports_a_missing_directory(gtk_display, tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree / "missing") is False
        assert panel.selected_path() is None
    finally:
        window.destroy()


def test_reveal_re_reads_a_level_that_gained_a_child(
    gtk_display, tmp_path: Path
) -> None:
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a") is True
        created = tree / "a" / "created-later"
        created.mkdir()

        assert panel.reveal(created) is True
        _pump()

        assert panel.selected_path() == created
    finally:
        window.destroy()


def test_reloading_reads_an_expanded_level_off_the_active_path(
    gtk_display, tmp_path: Path
) -> None:
    """The manual refresh re-reads every expanded level, not only the revealed one.

    A reveal corrects the levels on its way to the wanted directory; a branch
    opened by hand elsewhere would otherwise keep what it read the first time.
    """
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a") is True
        _pump()

        # Expand the other branch by hand, the way the twisty does.
        sibling = next(
            row
            for row in panel._selection.get_model()
            if row.get_item().path == tree / "b"
        )
        sibling.set_expanded(True)
        panel._load_node(sibling.get_item())
        _pump()
        (tree / "b" / "fresh").mkdir()

        panel.reload_loaded()
        _pump()

        row = next(row for row in panel._model if row.get_item().path == tree / "b")
        assert row.get_expanded()
        children = row.get_item().children
        assert [children.get_item(i).path for i in range(children.get_n_items())] == [
            tree / "b" / "fresh"
        ]

        (tree / "b" / "fresh").rmdir()
        panel.reload_loaded()
        _pump()

        assert children.get_n_items() == 0
    finally:
        window.destroy()


def test_activation_reports_the_selected_directory(gtk_display, tmp_path: Path) -> None:
    tree = _tree(tmp_path)
    calls: list[Path] = []
    panel = _panel(calls.append)
    window = _present(panel)
    try:
        assert panel.reveal(tree / "a") is True
        _pump()

        position = panel._selection.get_selected()
        assert position is not None
        panel._view.emit("activate", position)

        assert calls == [tree / "a"]
    finally:
        window.destroy()


def test_a_level_with_many_subdirectories_is_filled_in_one_batch(
    gtk_display, tmp_path: Path
) -> None:
    """One splice per level, not one items-changed per child.

    Every append makes the tree model rebind rows; expanding a home directory
    with a few hundred children froze the window that way.
    """
    from volna.files_panel import DirectoryNode

    for index in range(300):
        (tmp_path / f"dir-{index:03d}").mkdir()

    node = DirectoryNode(tmp_path)
    changes: list[tuple[int, int]] = []
    node.children.connect(
        "items-changed",
        lambda _store, _position, removed, added: changes.append((removed, added)),
    )

    node.load()

    assert node.children.get_n_items() == 300
    assert changes == [(0, 300)]


def test_reloading_a_level_replaces_it_in_one_batch(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files_panel import DirectoryNode

    (tmp_path / "first").mkdir()
    node = DirectoryNode(tmp_path)
    node.load()
    (tmp_path / "second").mkdir()
    changes: list[tuple[int, int]] = []
    node.children.connect(
        "items-changed",
        lambda _store, _position, removed, added: changes.append((removed, added)),
    )

    node.reload()

    assert node.children.get_n_items() == 2
    assert changes == [(1, 2)]


def test_refreshing_a_level_batches_contiguous_adds_and_removals(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files_panel import DirectoryNode

    for name in ("a", "b", "c", "d", "e"):
        (tmp_path / name).mkdir()

    node = DirectoryNode(tmp_path)
    node.load()
    changes: list[tuple[int, int]] = []
    node.children.connect(
        "items-changed",
        lambda _store, _position, removed, added: changes.append((removed, added)),
    )

    for name in ("b", "c", "d"):
        (tmp_path / name).rmdir()
    for name in ("f", "g", "h"):
        (tmp_path / name).mkdir()

    node.refresh()

    assert [child.path.name for child in node.children] == [
        "a",
        "e",
        "f",
        "g",
        "h",
    ]
    assert changes == [(3, 0), (0, 3)]
    assert node.children.get_item(0).path.name == "a"


def test_expanding_a_row_loads_children_after_the_signal(
    gtk_display, tmp_path: Path
) -> None:
    """The child store is filled on idle, not inside the twisty click."""
    tree = _tree(tmp_path)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tree) is True
        _pump()

        row = next(
            panel._model.get_row(position)
            for position in range(panel._model.get_n_items())
            if str(panel._model.get_row(position).get_item().path) == str(tree)
        )
        node = row.get_item()
        assert not node.loaded

        _twisty_for(panel, tree).emit("clicked")
        assert row.get_expanded()
        assert not node.loaded, "loading inside the signal re-enters the tree walk"
        _pump()
        assert node.loaded
    finally:
        window.destroy()


def test_expanding_a_big_directory_does_not_rebind_every_row_many_times(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    """One expansion must not cascade into a full re-bind per row per pass.

    The old row connected a notify::expanded handler on every bind and changed
    the twisty's CSS class from that handler; each change re-laid out the list,
    which re-bound every row and added more handlers. The twisty state is
    driven by the click, reveal and bind instead (R-GTK-FACTORY, R-REBIND).
    """
    for index in range(120):
        (tmp_path / f"dir-{index:03d}").mkdir()

    counts = {"bind": 0}
    from volna.files_panel import FilesPanel

    original = FilesPanel._bind_row

    def counting(self, factory, item):
        counts["bind"] += 1
        return original(self, factory, item)

    monkeypatch.setattr(FilesPanel, "_bind_row", counting)
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tmp_path) is True
        _pump(0.2)

        twisty = _twisty_for(panel, tmp_path)
        node = twisty._volna_row.get_item()
        counts["bind"] = 0
        twisty.emit("clicked")
        assert node.loaded is False
        _pump(0.6)

        assert node.loaded
        assert counts["bind"] < 6 * panel._model.get_n_items()
    finally:
        window.destroy()


def test_a_long_directory_name_is_reachable_with_horizontal_scrolling(
    gtk_display, tmp_path: Path
) -> None:
    """A name wider than the panel is laid out in full, not ellipsized away.

    The tree pans horizontally instead: the row requests its full width, the
    scroller exposes that width, and moving the adjustment shifts the row.
    """
    long_name = "long-" + "x" * 120
    (tmp_path / long_name).mkdir()
    panel = _panel()
    window = _present(panel)
    try:
        assert panel.reveal(tmp_path / long_name) is True
        _pump()

        row = _node_row_for(panel, tmp_path / long_name)
        name = row._volna_name
        assert name.get_text() == long_name
        assert name.get_layout() is not None
        assert not name.get_layout().is_ellipsized()

        adjustment = panel.widget.get_hadjustment()
        assert _wait_for(lambda: adjustment.get_upper() > adjustment.get_page_size()), (
            "the full name did not widen the scrolled area"
        )

        found, before = name.compute_bounds(panel.widget)
        assert found
        adjustment.set_value(adjustment.get_upper())
        _pump()

        found, after = name.compute_bounds(panel.widget)
        assert found
        assert after.origin.x < before.origin.x
    finally:
        window.destroy()
