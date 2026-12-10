"""The desktop's type icons: lookup against the real theme and the paint.

A theme lookup needs a display, so these run on the widget layer; the policy
(which name counts as a type icon, and the generic fallback) is covered without
one in ``test_filetypes``.
"""

from __future__ import annotations

import pytest

pytest.importorskip("gi")

# A theme is whatever the machine has: the tests skip when it ships no type
# icons, and assert the fallback property instead of a concrete icon name.
_TYPE = "application/pdf"
_NO_TYPE = "application/x-volna-nothing"


def _glyph():
    # Importing volna.glyph pulls in Gtk, so keep it inside the tests: GTK must
    # not be initialised before the session fixture sets its private display.
    from volna import glyph

    return glyph


def _skip_without_type_icons(glyph: object) -> None:
    if glyph.file_icon_name(_TYPE) is None:
        pytest.skip("the installed icon theme has no file-type icons")


def test_a_resolved_icon_really_exists_and_names_a_type(gtk_display) -> None:
    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")

    from gi.repository import Gdk, Gtk

    glyph = _glyph()
    _skip_without_type_icons(glyph)
    name = glyph.file_icon_name(_TYPE)
    assert name is not None

    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    assert theme.has_icon(name)
    assert name not in {
        "application-x-generic",
        "text-x-generic",
        "application-octet-stream",
    }


def test_the_themed_icon_replaces_the_glyph_and_drops_the_ink_filter(
    gtk_display,
) -> None:
    glyph = _glyph()
    _skip_without_type_icons(glyph)

    image = glyph.icon("file", 16)
    assert image.has_css_class(glyph.LIGHT_SURFACE_CLASS)

    assert glyph.show_file_icon(image, _TYPE, 48) is True

    assert image.get_property("gicon") is not None
    assert image.get_pixel_size() == 48
    assert not image.has_css_class(glyph.LIGHT_SURFACE_CLASS)


def test_the_generic_mode_paints_the_themes_face_for_an_unknown_type(
    gtk_display,
) -> None:
    """«Все из темы»: a name with no type still gets the theme's generic icon."""
    glyph = _glyph()
    name = glyph.file_icon_name(None, generic=True)
    if name is None:
        pytest.skip("the installed icon theme has no generic file icon")

    assert "generic" in name or "octet-stream" in name

    image = glyph.icon("file", 16)
    assert glyph.show_file_icon(image, None, 48, generic=True) is True
    assert image.get_property("gicon") is not None
    assert image.get_pixel_size() == 48


def test_the_themes_folder_replaces_our_glyph_when_asked(gtk_display) -> None:
    from volna import filetypes

    glyph = _glyph()
    name = glyph.file_icon_name(filetypes.DIRECTORY_MIME)
    if name is None:
        pytest.skip("the installed icon theme has no folder icon")

    image = glyph.icon("folder-filled", 48)
    assert glyph.show_file_icon(image, filetypes.DIRECTORY_MIME, 48) is True

    assert image.get_property("gicon") is not None
    assert image.get_pixel_size() == 48


def test_a_file_without_a_type_asks_no_theme_icon_by_default(gtk_display) -> None:
    glyph = _glyph()

    assert glyph.file_icon_name(None) is None


def test_a_themed_paintable_follows_the_desktop_theme(gtk_display, monkeypatch) -> None:
    """A resolved IconPaintable stays on the old theme; ours must not.

    GTK repaints a window when the icon theme changes, so a paintable that asks
    the theme again is enough for a folder face that stays on screen.
    """
    import gi

    gi.require_version("GdkPixbuf", "2.0")

    from gi.repository import Gdk, GdkPixbuf, Gtk

    from volna import glyph

    class FakeTheme:
        def __init__(self) -> None:
            self.name = "probe-a"

        def get_theme_name(self) -> str:
            return self.name

    def texture(color: int) -> Gdk.Texture:
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 8, 8)
        pixbuf.fill(color)
        return Gdk.Texture.new_for_pixbuf(pixbuf)

    fake = FakeTheme()
    looked: list[tuple[str | None, int, int]] = []

    def lookup(mime: str | None, size: int, scale: int) -> Gdk.Texture:
        looked.append((mime, size, scale))
        return texture(0xFF0000FF if fake.name == "probe-a" else 0x0000FFFF)

    monkeypatch.setattr(glyph, "_icon_theme", lambda: fake)
    monkeypatch.setattr(glyph, "_lookup_file_paintable", lookup)

    paintable = glyph.file_paintable("inode/directory", 60)
    assert isinstance(paintable, glyph.ThemeIcon)

    snapshot = Gtk.Snapshot.new()
    paintable.snapshot(snapshot, 60, 60)
    assert len(looked) == 1
    first = paintable._paintable

    fake.name = "probe-b"
    snapshot = Gtk.Snapshot.new()
    paintable.snapshot(snapshot, 60, 60)
    assert len(looked) == 2
    assert paintable._paintable is not first

    # The same theme is not asked again on every frame.
    snapshot = Gtk.Snapshot.new()
    paintable.snapshot(snapshot, 60, 60)
    assert len(looked) == 2


def test_a_type_the_theme_cannot_name_keeps_our_glyph(gtk_display) -> None:
    """The fallback is the normal answer for an unknown type, not an error."""
    glyph = _glyph()

    image = glyph.icon("file", 16)
    before = image.get_paintable()

    assert glyph.show_file_icon(image, _NO_TYPE, 16) is False

    assert image.get_paintable() is before
    assert image.get_property("gicon") is None
