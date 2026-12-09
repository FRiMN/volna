"""Draw a folder preview: images in the front panel of a folder.

Variant B: the folder is the backplate, the newest media children are cards
inside its front panel. At 48/60 px a 2x2 grid of product photos is too small
to read, so the panel shows one or two whole frames; the backplate is our own
SVG (same two blues as the listing's ``folder-filled`` glyph), so the type cue
does not depend on a host icon theme (R-HOST-CHROME).

Everything is composed into a square of exactly the requested size. The view
draws it with ``Gtk.Image``, which measures at its pixel size: the collage never
changes the tile's geometry (R-GTK-GEOMETRY, design/decisions/view/folder-thumbnails.md).
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")

from gi.repository import GdkPixbuf  # noqa: E402

# Shared with the listing glyph's palette (design/spec/02-design-tokens.md):
# the tab/back is the light blue, the front panel the folder blue.
BACKPLATE_PATH = Path(__file__).resolve().parent.parent / "icons" / "preview-folder.svg"

# The front panel in the backplate's 16-unit viewBox. The collage leaves a
# visible folder border around it, so the backplate still reads as a folder.
_PANEL_X = 2.2
_PANEL_Y = 3.8
_PANEL_WIDTH = 11.6
_PANEL_HEIGHT = 10.2
_VIEWBOX = 16.0

# The front panel's fill, used behind a child with transparency.
_PANEL_COLOR = 0x4A88D8FF

_BACKPLATE_LIMIT = 8
_BACKPLATES: OrderedDict[int, GdkPixbuf.Pixbuf] = OrderedDict()
_BACKPLATE_LOCK = threading.Lock()


def compose_folder(
    images: Sequence[GdkPixbuf.Pixbuf], size: int
) -> GdkPixbuf.Pixbuf | None:
    """``images`` (up to two) on a folder backplate, as a ``size`` square.

    ``None`` for an empty list or a nonsensical size; a missing or broken
    backplate raises, and the caller treats it as a failed preview.
    """
    if not images or size <= 0:
        return None

    canvas = _backplate(size).copy()
    panel = _panel_rect(size)
    gap = max(1, round(size * 0.018))

    selected = tuple(images[:2])
    cells = _cells(len(selected), panel, gap)
    for image, cell in zip(selected, cells, strict=True):
        _place_full(canvas, image, cell)

    return canvas


def fit(
    width: int, height: int, target_width: int, target_height: int
) -> tuple[int, int]:
    """``width`` x ``height`` scaled into a box, aspect preserved."""
    if width <= 0 or height <= 0:
        return max(1, target_width), max(1, target_height)

    if width <= target_width and height <= target_height:
        return width, height

    scale = min(target_width / width, target_height / height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def _backplate(size: int) -> GdkPixbuf.Pixbuf:
    with _BACKPLATE_LOCK:
        found = _BACKPLATES.get(size)
        if found is not None:
            _BACKPLATES.move_to_end(size)
            return found

    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
        str(BACKPLATE_PATH), size, size, True
    )

    with _BACKPLATE_LOCK:
        _BACKPLATES[size] = pixbuf
        while len(_BACKPLATES) > _BACKPLATE_LIMIT:
            _BACKPLATES.popitem(last=False)

    return pixbuf


def _panel_rect(size: int) -> tuple[int, int, int, int]:
    scale = size / _VIEWBOX
    x = round(_PANEL_X * scale)
    y = round(_PANEL_Y * scale)
    width = max(1, round(_PANEL_WIDTH * scale))
    height = max(1, round(_PANEL_HEIGHT * scale))

    # Keep the collage inside the canvas even for very small slots.
    width = min(width, size - x)
    height = min(height, size - y)
    return x, y, max(1, width), max(1, height)


def _cells(
    count: int, panel: tuple[int, int, int, int], gap: int
) -> list[tuple[int, int, int, int]]:
    x, y, width, height = panel
    if count <= 1:
        return [panel]

    cell_width = max(1, (width - gap) // 2)
    return [
        (x, y, cell_width, height),
        (x + cell_width + gap, y, width - cell_width - gap, height),
    ]


def _place_full(
    canvas: GdkPixbuf.Pixbuf,
    image: GdkPixbuf.Pixbuf,
    cell: tuple[int, int, int, int],
) -> None:
    """Fit the whole frame into ``cell`` and centre it."""
    x, y, width, height = cell
    if width <= 0 or height <= 0:
        return

    scaled_width, scaled_height = fit(
        image.get_width(), image.get_height(), width, height
    )
    target_x = x + (width - scaled_width) // 2
    target_y = y + (height - scaled_height) // 2

    if scaled_width == image.get_width() and scaled_height == image.get_height():
        scaled = image
    else:
        scaled = image.scale_simple(
            scaled_width, scaled_height, GdkPixbuf.InterpType.BILINEAR
        )

    _blit(canvas, scaled, target_x, target_y)


def _blit(
    canvas: GdkPixbuf.Pixbuf,
    source: GdkPixbuf.Pixbuf,
    x: int,
    y: int,
) -> None:
    """Put ``source`` at ``x, y`` without GdkPixbuf's dest-rect quirks.

    ``Pixbuf.composite`` treats a non-zero destination offset unexpectedly for
    this use (it crops the top of the image); blending onto a temporary the
    size of the source and copying that region is unambiguous.
    """
    width = source.get_width()
    height = source.get_height()
    if width <= 0 or height <= 0:
        return

    temporary = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
    temporary.fill(_PANEL_COLOR)
    source.composite(
        temporary,
        0,
        0,
        width,
        height,
        0.0,
        0.0,
        1.0,
        1.0,
        GdkPixbuf.InterpType.NEAREST,
        255,
    )
    temporary.copy_area(0, 0, width, height, canvas, x, y)
