"""Left panel «Файлы»: the directory tree renderer and its reveal action.

The panel needs a display, so the module runs under the private Xvfb from
``conftest`` and skips when Xvfb or GTK4 is unavailable.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("gi")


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


def _tree(tmp_path: Path) -> Path:
    (tmp_path / "b").mkdir()
    (tmp_path / "a").mkdir()
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")
    (tmp_path / "a" / "deep").mkdir()
    return tmp_path


def _panel(on_activate=None):
    from volna.files_panel import FilesPanel

    return FilesPanel(on_activate or (lambda _path: None))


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
