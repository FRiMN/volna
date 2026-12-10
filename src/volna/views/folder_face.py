"""A folder face drawn at paint time: a folder background plus child previews.

Both folder modes use this widget: the background is our own backplate
(«Свои иконки») or the desktop icon theme's folder icon («Иконки из
системной темы»), and the
cards are the child previews the thumbnail service hands back. Nothing is baked
into a texture, so there is no folder collage in the shared cache and the theme
is always current (design/decisions/view/folder-face.md).

A theme icon says nothing about where its front panel is, so the cards go into
a fixed inset measured as fractions of the slot. That is a guess, not geometry
read from the icon; :data:`PANEL` is the one place to tune it. Our own
backplate uses the same inset for both.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Graphene, Gtk  # noqa: E402

# The cards' inset, as fractions of the slot. A theme icon declares no front
# panel, so this is a guess tuned for the flat folder shapes of Adwaita, Breeze
# and Mint-Y: the tab stays visible above, the border stays visible around the
# cards. Our own backplate has a known panel and uses its exact fractions.
PANEL: tuple[float, float, float, float] = (0.16, 0.34, 0.68, 0.44)
BACKPLATE_PANEL: tuple[float, float, float, float] = (
    2.2 / 16.0,
    3.8 / 16.0,
    11.6 / 16.0,
    10.2 / 16.0,
)
GAP = 0.02

# «Свои иконки»: the same backplate the old baked collage used. Loaded at the
# device size and cached by (slot, scale); the face scales it to the slot.
BACKPLATE_PATH = Path(__file__).resolve().parent.parent / "icons" / "preview-folder.svg"
_BACKPLATES: dict[tuple[int, int], Gdk.Texture] = {}
_BACKPLATE_LIMIT = 8


def folder_backplate(size: int, scale: int = 1) -> Gdk.Texture | None:
    """Our folder drawing as a paintable, or ``None`` when it cannot load."""
    key = (max(1, size), max(1, scale))
    found = _BACKPLATES.get(key)
    if found is not None:
        return found

    pixels = key[0] * key[1]
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            str(BACKPLATE_PATH), pixels, pixels, True
        )
    except (GLib.Error, OSError):
        return None

    texture = Gdk.Texture.new_for_pixbuf(pixbuf)
    _BACKPLATES[key] = texture
    while len(_BACKPLATES) > _BACKPLATE_LIMIT:
        _BACKPLATES.pop(next(iter(_BACKPLATES)))

    return texture


class FolderFace(GObject.Object, Gdk.Paintable):
    """The theme's folder icon with up to two child previews in front of it."""

    __gtype_name__ = "VolnaFolderFace"

    def __init__(
        self,
        background: Gdk.Paintable,
        cards: Sequence[Gdk.Texture],
        size: int,
        panel: tuple[float, float, float, float] = PANEL,
    ) -> None:
        super().__init__()
        self._background = background
        self._cards = tuple(cards[:2])
        self._size = max(1, size)
        self._panel = panel

    @property
    def cards(self) -> tuple[Gdk.Texture, ...]:
        """The child previews this face draws, newest first."""
        return self._cards

    def do_snapshot(self, snapshot: Gtk.Snapshot, width: float, height: float) -> None:
        self._background.snapshot(snapshot, width, height)

        gap = max(1.0, width * GAP)
        cells = _cells(len(self._cards), _panel(width, height, self._panel), gap)
        for card, (x, y, cell_width, cell_height) in zip(
            self._cards, cells, strict=True
        ):
            # Fit the whole card into its cell, as the baked collage does.
            scale = min(cell_width / card.get_width(), cell_height / card.get_height())
            drawn_width = card.get_width() * scale
            drawn_height = card.get_height() * scale
            offset_x = x + (cell_width - drawn_width) / 2
            offset_y = y + (cell_height - drawn_height) / 2

            snapshot.save()
            snapshot.translate(Graphene.Point().init(offset_x, offset_y))
            snapshot.scale(scale, scale)
            snapshot.append_texture(
                card,
                Graphene.Rect().init(0, 0, card.get_width(), card.get_height()),
            )
            snapshot.restore()

    def do_get_intrinsic_width(self) -> int:
        return self._size

    def do_get_intrinsic_height(self) -> int:
        return self._size

    def do_get_intrinsic_aspect_ratio(self) -> float:
        return 1.0

    def do_get_flags(self) -> Gdk.PaintableFlags:
        return Gdk.PaintableFlags.SIZE | Gdk.PaintableFlags.CONTENTS


def _panel(
    width: float,
    height: float,
    fractions: tuple[float, float, float, float] = PANEL,
) -> tuple[float, float, float, float]:
    x = width * fractions[0]
    y = height * fractions[1]
    return x, y, width * fractions[2], height * fractions[3]


def _cells(
    count: int, panel: tuple[float, float, float, float], gap: float
) -> list[tuple[float, float, float, float]]:
    """One card takes the whole panel, two split it side by side."""
    x, y, width, height = panel
    if count <= 1:
        return [panel]

    cell_width = max(1.0, (width - gap) / 2)
    return [
        (x, y, cell_width, height),
        (x + cell_width + gap, y, width - cell_width - gap, height),
    ]
