"""Paint the glyph, then replace it with the file's or folder's preview.

Every bind goes through :func:`show`, so the two views share one set of rules:

* the glyph is drawn first — a tile never waits for a preview to have a face;
* a warm cache is read on the spot (a fraction of a millisecond), so scrolling
  back over a directory that was already thumbnailed does not flicker;
* a miss asks the background generator, and the answer is accepted only while
  the widget still shows the same item. A recycled row bumps its token and
  cancels the ticket it no longer needs (R-REBIND);
* no preview is a glyph: the setting off, a non-media file, an entry without
  an mtime and a failed generation all end here (R-DEGRADE).

A folder takes the same path with its own lookup/request: the service scans the
newest children and hands their textures back, and the view draws them over the
folder's background — the theme's folder icon or our own backplate
(design/decisions/view/folder-face.md).

The glyph and the preview share one ``Gtk.Image``, and that is what keeps the
layout still: a ``Gtk.Picture`` reports its texture's intrinsic size, so a
128×72 thumbnail grew a tile from 129 to 141 px and moved every name below it
(measured 2026-12-10). ``Gtk.Image`` measures at its pixel size instead, and
the generator hands over a square texture of exactly that size with the
preview fitted inside (R-PREDICT, design/decisions/view/thumbnails.md).
"""

from __future__ import annotations

import weakref

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk  # noqa: E402

from ..filetypes import DIRECTORY_MIME  # noqa: E402
from ..glyph import (  # noqa: E402
    LIGHT_SURFACE_CLASS,
    adapt_icon,
    file_icon_name,
    file_paintable,
    show_file_icon,
    texture,
)
from ..thumbnails import FolderPreview, Thumbnailer  # noqa: E402
from .folder_face import (  # noqa: E402
    BACKPLATE_PANEL,
    PANEL,
    FolderFace,
    folder_backplate,
)
from .item import ListingItem  # noqa: E402


def show(
    image: Gtk.Image,
    entry: ListingItem,
    thumbnails: Thumbnailer | None,
    *,
    size: int,
) -> None:
    """Show ``entry``: its glyph now, its preview as soon as one is ready."""
    token = getattr(image, "volna_token", 0) + 1
    image.volna_token = token

    ticket = getattr(image, "volna_ticket", None)
    if ticket is not None:
        if thumbnails is not None:
            thumbnails.cancel(ticket)
        image.volna_ticket = None

    if getattr(image, "volna_pixel_size", None) != size:
        image.set_pixel_size(size)
        image.volna_pixel_size = size

    _paint_glyph(image, entry, size)

    if thumbnails is None or entry.mtime is None:
        return

    device_px = size * max(1, image.get_scale_factor())
    reference = weakref.ref(image)

    def deliver(found: Gdk.Texture) -> None:
        widget = reference()
        if widget is None or getattr(widget, "volna_token", None) != token:
            return

        _paint_preview(widget, found, entry)

    if entry.is_dir:
        background = _folder_background(entry, size, image.get_scale_factor())
        if background is not None:
            _show_folder_face(
                image, entry, thumbnails, *background, device_px, size, token
            )
        return

    if entry.media is None:
        return

    found = thumbnails.lookup(entry.path, entry.mtime, device_px)
    if found is not None:
        _paint_preview(image, found, entry)
        return

    image.volna_ticket = thumbnails.request(entry.path, entry.mtime, device_px, deliver)


def _folder_background(
    entry: ListingItem, size: int, scale: int
) -> tuple[Gdk.Paintable, tuple[float, float, float, float]] | None:
    """The folder drawing and the panel the cards go into.

    The theme icon has no declared panel, so it takes the heuristic inset; our
    backplate has a known one, and using it keeps the cards where the design
    put them.
    """
    backplate = folder_backplate(size, scale)
    if entry.mime == DIRECTORY_MIME:
        # The themed background re-resolves itself when the icon theme changes;
        # our backplate is the fallback for a theme without a folder icon.
        if file_icon_name(DIRECTORY_MIME) is not None:
            themed = file_paintable(DIRECTORY_MIME, size, scale, fallback=backplate)
            if themed is not None:
                return themed, PANEL

        if backplate is not None:
            return backplate, BACKPLATE_PANEL
        return None

    if backplate is None:
        return None
    return backplate, BACKPLATE_PANEL


def _show_folder_face(
    image: Gtk.Image,
    entry: ListingItem,
    thumbnails: Thumbnailer,
    background: Gdk.Paintable,
    panel: tuple[float, float, float, float],
    device_px: int,
    size: int,
    token: int,
) -> None:
    """Draw the folder background with child previews in front of it.

    The glyph is already painted; the face replaces it when this session has
    the child textures. Faces are never served from disk: the shared cache
    holds file previews only (design/decisions/view/folder-face.md).
    """
    preview = thumbnails.lookup_folder(entry.path, entry.mtime or 0.0, device_px)
    if preview is not None and preview.cards:
        _paint_face(image, entry, preview, background, panel, size)
        return

    reference = weakref.ref(image)

    def deliver(found: FolderPreview) -> None:
        widget = reference()
        if widget is None or getattr(widget, "volna_token", None) != token:
            return
        if not found.cards:
            return

        _paint_face(widget, entry, found, background, panel, size)

    image.volna_ticket = thumbnails.request_folder(
        entry.path, entry.mtime or 0.0, device_px, deliver
    )


def _paint_face(
    image: Gtk.Image,
    entry: ListingItem,
    preview: FolderPreview,
    background: Gdk.Paintable,
    panel: tuple[float, float, float, float],
    size: int,
) -> None:
    image.set_from_paintable(FolderFace(background, preview.cards, size, panel))
    image.remove_css_class(LIGHT_SURFACE_CLASS)
    image.update_property([Gtk.AccessibleProperty.LABEL], [entry.icon_label])


def _paint_glyph(image: Gtk.Image, entry: ListingItem, size: int) -> None:
    if not show_file_icon(image, entry.mime, size, generic=entry.generic_icons):
        image.set_from_paintable(texture(entry.icon_name, size))
        adapt_icon(image, entry.icon_name)
    # The tile shows no other type cue, so the glyph (or the preview standing
    # in for it) carries a name for AT.
    image.update_property([Gtk.AccessibleProperty.LABEL], [entry.icon_label])


def _paint_preview(
    image: Gtk.Image, paintable: Gdk.Paintable, entry: ListingItem
) -> None:
    image.set_from_paintable(paintable)
    # A preview is a picture, not a glyph: the light palette's ink filter would
    # darken the photo as if it were artwork.
    image.remove_css_class(LIGHT_SURFACE_CLASS)
    image.update_property([Gtk.AccessibleProperty.LABEL], [entry.icon_label])
