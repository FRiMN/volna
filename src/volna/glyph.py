"""Local SVG glyphs: asset paths and a ``Gtk.Image`` factory.

Icons ship pre-rendered per interface size under ``icons/<size>/``, but every
variant shares the same 16-unit viewBox and only differs in its intrinsic
width/height, so any of them is a vector that ``Gtk.Image`` renders at the
pixel size the caller asks for. The nearest shipped size is used, which keeps
the chrome crisp at arbitrary interface scales instead of failing on a size
directory that was never generated (the compact grid asks for 48/40 px, for
example).

The one exception is the listing's file-type icon: while «Иконки типов файлов»
is on, it comes from the desktop's icon theme and this module only resolves
which name to ask for, with our glyph as the fallback
(design/decisions/view/file-type-icons.md).
"""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")

from gi.repository import Gdk, Gio, GObject, Gtk  # noqa: E402

from . import filetypes  # noqa: E402
from .size import px  # noqa: E402

ICONS_DIR = Path(__file__).resolve().parent / "icons"

# The light palette darkens neutral glyphs through this class (file-backed SVGs
# cannot be recoloured by GTK; see themes/light.css). The filled folder is the
# one saturated content glyph and keeps its own colours.
LIGHT_SURFACE_CLASS = "volna-icon-on-light"

_COLOURED_ICONS = frozenset({"folder-filled"})

_ICON_SIZES: tuple[int, ...] | None = None

# Decoded glyphs by (name, pixel size). ``Gtk.Image.set_from_file`` decodes the
# SVG (about 0.13 ms) on every call, which a listing pays per row or tile bind;
# the listing views cache the texture and only assign the paintable (issue #41).
_TEXTURES: dict[tuple[str, int], Gdk.Texture] = {}

# Themed icons are cached by name, not decoded: ``None`` means the theme has
# nothing specific for that type and our glyph is the answer.
_FILE_ICON_NAMES: dict[tuple[str, str, bool], str | None] = {}


def icon_sizes() -> tuple[int, ...]:
    """Shipped glyph sizes (the numeric directories under ``icons/``)."""
    global _ICON_SIZES
    if _ICON_SIZES is None:
        _ICON_SIZES = tuple(
            sorted(
                int(path.name)
                for path in ICONS_DIR.iterdir()
                if path.is_dir() and path.name.isdigit()
            )
        )
    return _ICON_SIZES


def nearest_icon_size(size: int) -> int:
    """The shipped glyph size closest to ``size`` (larger on a tie)."""
    return min(icon_sizes(), key=lambda candidate: (abs(candidate - size), -candidate))


def icon_path(name: str, size: int = px(16)) -> Path:
    """Path to the ``name`` glyph, rendered at ``size`` px by ``icon()``."""
    return ICONS_DIR / str(nearest_icon_size(size)) / f"{name}.svg"


def texture(name: str, size: int = px(16)) -> Gdk.Texture:
    """The decoded ``name`` glyph at ``size``, shared by every caller."""
    key = (name, size)
    found = _TEXTURES.get(key)
    if found is None:
        found = Gdk.Texture.new_from_filename(str(icon_path(name, size)))
        _TEXTURES[key] = found

    return found


def adapt_icon(image: Gtk.Image, name: str) -> None:
    """Mark the glyph for the light-theme filter.

    Recycled rows call this on every bind: the same image may show a folder
    (no filter) and then a file (filter) without being recreated.
    """
    if name in _COLOURED_ICONS:
        image.remove_css_class(LIGHT_SURFACE_CLASS)
    else:
        image.add_css_class(LIGHT_SURFACE_CLASS)


def _icon_theme() -> Gtk.IconTheme | None:
    """The display's icon theme; ``None`` before a display exists (unit tests)."""
    display = Gdk.Display.get_default()
    if display is None:
        return None

    return Gtk.IconTheme.get_for_display(display)


# A file whose name implies no type still has a face in the desktop's eyes:
# this MIME's icon chain is the generic one (a blank document, an application).
UNKNOWN_MIME = "application/octet-stream"


def file_icon_name(mime: str | None, *, generic: bool = False) -> str | None:
    """The desktop's icon for ``mime``, or ``None`` when it has nothing specific.

    With ``generic`` the theme's generic fallbacks are acceptable too, and a
    file without a type asks for the unknown-type chain; without it, a generic
    icon is rejected and our own glyph answers (the default mode).

    Resolved once per (desktop theme, MIME type, mode): the lookup walks the
    theme's index, while a listing paints the same handful of types over and
    over. The theme name is part of the cache key, so switching the desktop
    icon theme is picked up instead of serving the old theme's icons.
    """
    if mime is None and not generic:
        return None

    theme = _icon_theme()
    if theme is None:
        return None

    query = UNKNOWN_MIME if mime is None else mime
    key = (theme.get_theme_name() or "", query, generic)
    if key not in _FILE_ICON_NAMES:
        _FILE_ICON_NAMES[key] = filetypes.pick_icon(
            query, theme.has_icon, generic=generic
        )

    return _FILE_ICON_NAMES[key]


class ThemeIcon(GObject.Object, Gdk.Paintable):
    """A themed icon that follows the desktop theme at snapshot time.

    A resolved ``Gtk.IconPaintable`` is a snapshot of the theme: a face left on
    screen across an icon-theme switch kept drawing the old icon until a
    re-bind. ``Gtk.Image`` with a ``GIcon`` does not have that problem — GTK
    re-resolves it on repaint — so this paintable does the same: it asks the
    theme again whenever the theme's name changes, and GTK's repaint after the
    switch is enough. ``fallback`` is drawn while the theme has no icon.
    """

    __gtype_name__ = "VolnaThemeIcon"

    def __init__(
        self,
        mime: str | None,
        size: int,
        scale: int = 1,
        fallback: Gdk.Paintable | None = None,
    ) -> None:
        super().__init__()
        self._mime = mime
        self._size = max(1, size)
        self._scale = max(1, scale)
        self._fallback = fallback
        self._theme: str | None = None
        self._paintable: Gdk.Paintable | None = None

    def _resolve(self) -> Gdk.Paintable | None:
        theme = _icon_theme()
        if theme is None:
            return None

        name = theme.get_theme_name()
        if name != self._theme:
            self._theme = name
            self._paintable = _lookup_file_paintable(
                self._mime, self._size, self._scale
            )

        return self._paintable

    def do_snapshot(self, snapshot: Gtk.Snapshot, width: float, height: float) -> None:
        found = self._resolve()
        if found is None:
            found = self._fallback
        if found is not None:
            found.snapshot(snapshot, width, height)

    def do_get_intrinsic_width(self) -> int:
        return self._size

    def do_get_intrinsic_height(self) -> int:
        return self._size

    def do_get_intrinsic_aspect_ratio(self) -> float:
        return 1.0

    def do_get_flags(self) -> Gdk.PaintableFlags:
        return Gdk.PaintableFlags.SIZE | Gdk.PaintableFlags.CONTENTS


def _lookup_file_paintable(
    mime: str | None, size: int, scale: int
) -> Gdk.Paintable | None:
    """One lookup of the current theme's icon for ``mime``."""
    name = file_icon_name(mime)
    theme = _icon_theme()
    if name is None or theme is None:
        return None

    return theme.lookup_icon(
        name,
        None,
        size,
        max(1, scale),
        Gtk.TextDirection.LTR,
        Gtk.IconLookupFlags(0),
    )


def file_paintable(
    mime: str | None,
    size: int,
    scale: int = 1,
    *,
    fallback: Gdk.Paintable | None = None,
) -> Gdk.Paintable | None:
    """The desktop's icon for ``mime``, following the theme at draw time.

    The caller draws this itself instead of handing it to a ``Gtk.Image``: a
    folder face composes the folder icon with child previews at snapshot time.
    ``None`` only when there is no display to ask; ``fallback`` is used when
    the theme has no icon for the name.
    """
    if _icon_theme() is None:
        return None

    return ThemeIcon(mime, size, scale, fallback)


def show_file_icon(
    image: Gtk.Image, mime: str | None, size: int, *, generic: bool = False
) -> bool:
    """Paint the desktop's file-type icon; ``False`` leaves the image untouched.

    The icon goes to GTK as a ``GIcon`` rather than a decoded texture, so the
    theme resolves it at the widget's own scale factor. The light palette's ink
    filter is removed: it darkens our file-backed SVGs, while a themed icon
    brings its own colours (R-HOST-CHROME keeps the fallback in our hands).
    """
    name = file_icon_name(mime, generic=generic)
    if name is None:
        return False

    image.set_from_gicon(Gio.ThemedIcon.new(name))
    image.set_pixel_size(size)
    image.remove_css_class(LIGHT_SURFACE_CLASS)
    return True


def icon(name: str, size: int = px(16), *, dim: bool = False) -> Gtk.Image:
    """A ``Gtk.Image`` with the ``name`` glyph drawn at ``size`` px."""
    image = Gtk.Image.new_from_file(str(icon_path(name, size)))
    # GtkImage measures its paintable at 16px by default (GTK 4.14), ignoring the
    # SVG's intrinsic size: without the explicit pixel size the 12/20px glyphs of
    # the toolbar, tabs and rails are all drawn at 16px with rescaled strokes.
    image.set_pixel_size(size)
    image.set_halign(Gtk.Align.CENTER)
    image.set_valign(Gtk.Align.CENTER)
    if dim:
        image.add_css_class("volna-icon-dim")
    adapt_icon(image, name)
    return image
