"""The colour themes: palette data, surface marking and the switch contract."""

from __future__ import annotations

import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/volna"

_TOKEN_DEF = re.compile(r"@define-color\s+(volna_[a-z0-9_]+)")
_TOKEN_REF = re.compile(r"@(volna_[a-z0-9_]+)")


def _tokens(text: str) -> set[str]:
    return set(_TOKEN_REF.findall(text))


def _definitions(path: Path) -> set[str]:
    return set(_TOKEN_DEF.findall(path.read_text(encoding="utf-8")))


def test_each_palette_defines_exactly_the_tokens_theme_css_uses() -> None:
    """A missing token renders as an invalid colour; an extra one is dead data."""
    used = _tokens((SRC / "theme.css").read_text(encoding="utf-8"))
    assert used, "theme.css has no palette tokens"

    for name in ("palette-dark.css", "palette-light.css"):
        assert _definitions(SRC / name) == used, name


def test_only_the_light_palette_carries_the_icon_filter() -> None:
    light = (SRC / "palette-light.css").read_text(encoding="utf-8")
    dark = (SRC / "palette-dark.css").read_text(encoding="utf-8")

    assert "image.volna-icon-on-light" in light
    assert "volna-icon-on-light" not in dark


def test_neutral_glyphs_are_marked_for_the_light_filter(gtk_display) -> None:
    from volna.glyph import LIGHT_SURFACE_CLASS, adapt_icon, icon

    assert icon("gear").has_css_class(LIGHT_SURFACE_CLASS)
    assert icon("folder").has_css_class(LIGHT_SURFACE_CLASS)
    # The filled folder is the one saturated content glyph.
    filled = icon("folder-filled")
    assert not filled.has_css_class(LIGHT_SURFACE_CLASS)

    # A recycled row image changes its mark with the item it shows.
    adapt_icon(filled, "file")
    assert filled.has_css_class(LIGHT_SURFACE_CLASS)
    adapt_icon(filled, "folder-filled")
    assert not filled.has_css_class(LIGHT_SURFACE_CLASS)


def _pump(seconds: float) -> None:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def test_light_palette_paints_the_canvas_and_the_header(
    gtk_display, project_theme, x11_pixels
) -> None:
    """The light theme is a real palette, not an inverted dark one.

    The header follows the theme in C: both surfaces switch to the light
    tokens, while the dark theme keeps its dark toolbar.
    """
    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gtk

    palette = Gtk.CssProvider()
    palette.load_from_string((SRC / "palette-light.css").read_text(encoding="utf-8"))
    display = Gdk.Display.get_default()
    Gtk.StyleContext.add_provider_for_display(
        display, palette, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )

    window = Gtk.Window()
    window.set_decorated(False)
    window.add_css_class("volna-window")
    window.set_default_size(200, 100)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    toolbar = Gtk.Box()
    toolbar.add_css_class("volna-toolbar")
    toolbar.set_size_request(-1, 40)
    editor = Gtk.Box()
    editor.add_css_class("volna-editor")
    editor.set_vexpand(True)
    box.append(toolbar)
    box.append(editor)
    window.set_child(box)

    try:
        window.present()
        assert _wait_for_surface(window)
        _pump(0.2)

        surface = window.get_surface()
        assert surface is not None
        colours = x11_pixels(surface)

        canvas = (0xFF, 0xFF, 0xFF)
        toolbar_colour = (0xF7, 0xF8, 0xFA)
        assert colours[canvas] > colours[toolbar_colour], (
            f"the light canvas does not dominate the window: {colours.most_common(4)}"
        )
        assert colours[toolbar_colour] > 0, "the toolbar is not the dark band"
    finally:
        window.destroy()
        Gtk.StyleContext.remove_provider_for_display(display, palette)


def _wait_for_surface(window: object, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _pump(0.01)
        if window.get_surface() is not None:
            return True

    return False
