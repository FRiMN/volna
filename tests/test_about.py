"""The «О программе» window: entry point, contents and dismissal."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _pump_seconds(seconds: float) -> None:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.01)


def _pump_until(condition, timeout: float = 5.0) -> bool:
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if condition():
            return True
        time.sleep(0.01)
    return False


def _clipboard_text() -> str | None:
    from gi.repository import Gdk

    display = Gdk.Display.get_default()
    assert display is not None
    result: dict[str, str | None] = {}

    def on_read(source: object, res: object) -> None:
        result["text"] = source.read_text_finish(res)

    display.get_clipboard().read_text_async(None, on_read)
    assert _pump_until(lambda: "text" in result)
    return result["text"]


def _window(path: Path):
    from volna.display import MemoryViewSettingsStore
    from volna.trash import TRASH_URI
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    return MainWindow(
        snapshot=WindowSnapshot(start_path=path),
        services=WindowServices(
            settings_store=MemoryViewSettingsStore(),
            trash_uri=TRASH_URI,
        ),
    )


def _close(window: object) -> None:
    about = getattr(window, "_about_window", None)
    if about is not None:
        about.close()
    window._on_close_request()
    window.destroy()


def _menu_item(window: object, action: str):
    for item in _by_class(window, "volna-menu-item"):
        if item.get_action_name() == action:
            return item
    raise AssertionError(f"menu item for action {action!r} not found")


def _press_key(widget: object, keyval: int) -> bool:
    for controller in widget.observe_controllers():
        if type(controller).__name__ == "EventControllerKey":
            handled = controller.emit("key-pressed", keyval, 0, 0)
            _pump_seconds(0.05)
            return bool(handled)
    raise AssertionError("the widget has no key controller")


def _text(root: object, css_class: str) -> str:
    labels = _by_class(root, css_class)
    assert len(labels) == 1, f"expected one .{css_class}, found {len(labels)}"
    return labels[0].get_text()


def _about(window: object):
    about = window._about_window
    assert about is not None, "the about window was not created"
    root = about.widget.get_root()
    return about, root


def test_main_menu_has_about_item(gtk_display, tmp_path: Path) -> None:
    window = _window(tmp_path)
    try:
        item = _menu_item(window, "win.about")

        assert _by_class(item, "volna-menu-label")[0].get_text() == "О программе"
    finally:
        _close(window)


def test_about_action_opens_a_modal_window_with_program_info(
    gtk_display, tmp_path: Path
) -> None:
    from gi.repository import Gtk

    from volna.app_info import (
        APP_LICENSE,
        APP_WEBSITE,
        app_version,
    )

    window = _window(tmp_path)
    try:
        assert window.activate_action("win.about", None) is True
        _pump_seconds(0.1)

        about, root = _about(window)
        assert isinstance(root, Gtk.Window)
        assert root is not window
        assert root.get_modal()
        assert root.get_transient_for() is window
        assert root.get_visible()
        assert _text(about.widget, "volna-about-title") == "О программе"
        assert _text(about.widget, "volna-about-name") == "Волна"
        assert _text(about.widget, "volna-about-version") == (f"Версия {app_version()}")
        description = _text(about.widget, "volna-about-description")
        assert "файловый менеджер" in description
        license_text = _text(about.widget, "volna-about-license")
        assert APP_LICENSE in license_text
        assert "Nikolay Volkov" in license_text

        links = _by_class(about.widget, "volna-about-link")
        assert len(links) == 1
        assert links[0].get_uri() == APP_WEBSITE
        assert links[0].get_label() == "github.com/FRiMN/volna"

        icon = _by_class(about.widget, "volna-about-icon")
        assert len(icon) == 1
        assert icon[0].get_storage_type() == Gtk.ImageType.PAINTABLE
        assert icon[0].get_paintable() is not None
    finally:
        _close(window)


def test_about_version_comes_from_the_caller(gtk_display) -> None:
    from gi.repository import Gtk

    from volna.about_window import AboutWindow

    parent = Gtk.Window()
    try:
        about = AboutWindow(parent, version="9.8.7")
        assert _text(about.widget, "volna-about-version") == "Версия 9.8.7"
    finally:
        parent.destroy()


def test_about_copies_the_version_number(gtk_display) -> None:
    from gi.repository import Gtk

    from volna.about_window import AboutWindow

    parent = Gtk.Window()
    try:
        about = AboutWindow(parent, version="9.8.7")
        button = _by_class(about.widget, "volna-about-copy")[0]
        assert not [widget for widget in _walk(button) if isinstance(widget, Gtk.Label)]
        assert button.get_tooltip_text() == "Скопировать версию 9.8.7"
        image = button.get_child()
        assert isinstance(image, Gtk.Image)
        assert image.get_paintable() is not None

        button.emit("clicked")

        assert _clipboard_text() == "9.8.7"
        assert not [
            widget
            for widget in _by_class(about.widget, "volna-about-copied")
            if widget.get_visible()
        ]
        assert not [
            widget
            for widget in _walk(about.widget)
            if isinstance(widget, Gtk.Label) and widget.get_text() == "Скопировано"
        ]
    finally:
        parent.destroy()


def test_about_closes_by_button_and_escape(gtk_display, tmp_path: Path) -> None:
    from gi.repository import Gdk

    window = _window(tmp_path)
    try:
        window.activate_action("win.about", None)
        _pump_seconds(0.1)
        about, root = _about(window)

        button = _by_class(about.widget, "volna-about-close")
        assert len(button) == 1
        assert button[0].get_label() == "Закрыть"
        button[0].emit("clicked")
        _pump_seconds(0.05)
        assert not root.get_visible()

        window.activate_action("win.about", None)
        _pump_seconds(0.1)
        assert root.get_visible()
        assert _press_key(about.widget, Gdk.KEY_Escape)
        assert not root.get_visible()

        # Reopening after dismissal reuses the same window and shows it again.
        window.activate_action("win.about", None)
        _pump_seconds(0.1)
        reopened, reopened_root = _about(window)
        assert reopened is about
        assert reopened_root.get_visible()
    finally:
        _close(window)
