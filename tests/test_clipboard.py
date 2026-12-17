"""System clipboard behavior of the file manager.

The tests drive the real GDK clipboard under the private Xvfb, so what another
application can read from the clipboard is checked without mocks.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("gi")

from test_window import (  # noqa: E402
    _clipboard_text,
    _close,
    _entry_item,
    _item_menu_button,
    _main_window,
    _press_ctrl,
    _pump_seconds,
    _pump_until,
    _ready_tab,
    _select_items,
)


def _clipboard():
    import gi

    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk

    display = Gdk.Display.get_default()
    assert display is not None
    return display.get_clipboard()


def _clear_clipboard() -> None:
    _clipboard().set_content(None)
    _pump_seconds(0.1)


def _set_clipboard(parts: dict[str, bytes]) -> None:
    import gi

    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib

    providers = [
        Gdk.ContentProvider.new_for_bytes(mime, GLib.Bytes.new(data))
        for mime, data in parts.items()
    ]
    provider = (
        providers[0]
        if len(providers) == 1
        else Gdk.ContentProvider.new_union(providers)
    )
    assert _clipboard().set_content(provider)
    _pump_seconds(0.1)


def _read_mime(mime: str) -> bytes | None:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    result: dict[str, bytes | None] = {}

    def on_stream(source: object, res: object) -> None:
        stream, _mime = source.read_finish(res)
        if stream is None:
            result["data"] = None
            return
        data = stream.read_bytes(1024 * 1024, None).get_data()
        result["data"] = bytes(data) if data else b""

    clipboard = _clipboard()
    clipboard.read_async([mime], GLib.PRIORITY_DEFAULT, None, on_stream)
    assert _pump_until(lambda: "data" in result)
    return result["data"]


def _has_mime(mime: str) -> bool:
    return bool(_clipboard().get_formats().contain_mime_type(mime))


@pytest.fixture(autouse=True)
def _clean_clipboard(gtk_display):
    _clear_clipboard()
    yield
    _clear_clipboard()


def test_copy_offers_file_uri_text_path_and_gnome_kde_markers(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt")

        assert _press_ctrl(tab, "c")
        uri_list = _read_mime("text/uri-list")
        assert uri_list is not None
        assert (tmp_path / "a.txt").as_uri().encode() in uri_list
        assert _clipboard_text() == str(tmp_path / "a.txt")
        assert (_read_mime("x-special/gnome-copied-files") or b"").startswith(b"copy\n")
        assert _read_mime("application/x-kde-cutselection") == b"0"

        assert _press_ctrl(tab, "x")
        assert (_read_mime("x-special/gnome-copied-files") or b"").startswith(b"cut\n")
        assert _read_mime("application/x-kde-cutselection") == b"1"
    finally:
        _close(window)


def test_two_copied_files_paste_as_two_absolute_paths(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt", "b.txt")
        assert _press_ctrl(tab, "c")

        lines = set((_clipboard_text() or "").splitlines())
        assert lines == {str(tmp_path / "a.txt"), str(tmp_path / "b.txt")}
    finally:
        _close(window)


def test_a_foreign_uri_list_is_copied_by_paste(gtk_display, tmp_path: Path) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "dst"
    source.mkdir()
    destination.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    window = _main_window(destination)
    try:
        window.present()
        tab = _ready_tab(window)
        _set_clipboard({"text/uri-list": f"{(source / 'a.txt').as_uri()}\r\n".encode()})

        assert _press_ctrl(tab, "v")
        assert _pump_until(lambda: (destination / "a.txt").exists())
        assert (source / "a.txt").exists()
        assert _has_mime("text/uri-list")
        assert (source / "a.txt").as_uri().encode() in (
            _read_mime("text/uri-list") or b""
        )
    finally:
        _close(window)


@pytest.mark.parametrize("marker", ["gnome", "kde"])
def test_a_foreign_cut_marker_moves_files_and_clears_the_clipboard(
    gtk_display, tmp_path: Path, marker: str
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "dst"
    source.mkdir()
    destination.mkdir()
    (source / "a.txt").write_text("a", encoding="utf-8")
    window = _main_window(destination)
    try:
        window.present()
        tab = _ready_tab(window)
        uri = (source / "a.txt").as_uri()
        parts = {"text/uri-list": f"{uri}\r\n".encode()}
        if marker == "gnome":
            parts["x-special/gnome-copied-files"] = f"cut\n{uri}".encode()
        else:
            parts["application/x-kde-cutselection"] = b"1"
        _set_clipboard(parts)

        assert _press_ctrl(tab, "v")
        assert _pump_until(lambda: (destination / "a.txt").exists())
        assert not (source / "a.txt").exists()
        assert _pump_until(lambda: not _has_mime("text/uri-list"))
    finally:
        _close(window)


def test_text_only_clipboard_does_not_turn_into_file_operations(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _set_clipboard(
            {
                "text/plain;charset=utf-8": f"{(tmp_path / 'a.txt').as_uri()}\r\n".encode()
            }
        )

        assert _press_ctrl(tab, "v")
        _pump_seconds(0.3)
        assert not window._operations.operations()
        assert sorted(path.name for path in tmp_path.iterdir()) == ["a.txt"]
    finally:
        _close(window)


def test_copy_name_writes_only_text_names_for_the_whole_selection(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt", "b.txt")
        assert tab._on_item_context(_entry_item(tab, "a.txt"), 10.0, 10.0)

        _item_menu_button(tab, "Копировать имена").emit("clicked")
        _pump_seconds(0.2)

        names = (_clipboard_text() or "").splitlines()
        assert sorted(names) == ["a.txt", "b.txt"]
        assert not _has_mime("text/uri-list")
        assert not _has_mime("x-special/gnome-copied-files")
        assert not _has_mime("application/x-kde-cutselection")
    finally:
        _close(window)


def test_foreign_clipboard_change_clears_cut_dim_and_disables_paste(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.3)
        _select_items(tab, "a.txt")
        assert _press_ctrl(tab, "x")
        _pump_seconds(0.2)

        def dimmed() -> set[str]:
            return {
                item.name
                for widget, item in tab._active_view._visible_items()
                if widget.has_css_class("volna-cut")
            }

        assert dimmed() == {"a.txt"}
        _set_clipboard({"text/plain;charset=utf-8": b"just text"})

        assert _pump_until(lambda: dimmed() == set())
        assert _pump_until(
            lambda: (
                window._paste_action is not None
                and not window._paste_action.get_enabled()
            )
        )
    finally:
        _close(window)


def test_a_partly_failed_foreign_cut_keeps_only_the_failed_path_cut(
    gtk_display, tmp_path: Path
) -> None:
    source = tmp_path / "source"
    destination = tmp_path / "dst"
    source.mkdir()
    destination.mkdir()
    (source / "a.txt").write_text("new", encoding="utf-8")
    (source / "b.txt").write_text("b", encoding="utf-8")
    (destination / "a.txt").write_text("old", encoding="utf-8")
    window = _main_window(destination)
    try:
        window.present()
        tab = _ready_tab(window)
        uri_a = (source / "a.txt").as_uri()
        uri_b = (source / "b.txt").as_uri()
        _set_clipboard(
            {
                "text/uri-list": f"{uri_a}\r\n{uri_b}\r\n".encode(),
                "x-special/gnome-copied-files": f"cut\n{uri_a}\n{uri_b}".encode(),
                "application/x-kde-cutselection": b"1",
            }
        )

        assert _press_ctrl(tab, "v")
        assert _pump_until(
            lambda: (
                len(window._operations.operations()) == 1
                and window._operations.operations()[0].finished
            )
        )

        assert (source / "a.txt").read_text(encoding="utf-8") == "new"
        assert (destination / "a.txt").read_text(encoding="utf-8") == "old"
        assert not (source / "b.txt").exists()
        assert (destination / "b.txt").exists()
        uri_list = _read_mime("text/uri-list") or b""
        assert uri_a.encode() in uri_list
        assert uri_b.encode() not in uri_list
        assert (_read_mime("x-special/gnome-copied-files") or b"").startswith(b"cut\n")
    finally:
        _close(window)
