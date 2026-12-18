"""The application icon: shipped as an icon-theme asset at launcher sizes."""

from __future__ import annotations

from pathlib import Path

import pytest

gi = pytest.importorskip("gi")
gi.require_version("GdkPixbuf", "2.0")
GdkPixbuf = pytest.importorskip("gi.repository.GdkPixbuf")

APP_ID = "io.github.frimn.volna"
SIZES = (16, 32, 48, 64, 128, 256, 512)
ICONS_DIR = Path(__file__).resolve().parents[1] / "src" / "volna" / "icons"
THEME_DIR = ICONS_DIR / "hicolor"


def icon_path(size: int) -> Path:
    return THEME_DIR / f"{size}x{size}" / "apps" / f"{APP_ID}.png"


@pytest.mark.parametrize("size", SIZES)
def test_app_icon_has_launcher_size(size: int) -> None:
    path = icon_path(size)

    assert path.is_file()

    pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))

    assert (pixbuf.get_width(), pixbuf.get_height()) == (size, size)


@pytest.mark.parametrize("size", SIZES)
def test_icon_theme_finds_the_application_icon(gtk_display, size: int) -> None:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gtk

    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    theme.add_search_path(str(ICONS_DIR))

    assert theme.has_icon(APP_ID)
