"""A folder face drawn at paint time: the theme icon plus child previews.

«Свои иконки» paints a texture that the thumbnail service has already
composed on our own folder backplate and cached. With the desktop theme's
folder icon there is nothing to cache: the background is the theme's icon and
the cards are the same child previews the service would have composed, so the
view draws both into the slot at snapshot time
(design/decisions/view/folder-preview-over-theme.md).

The theme icon says nothing about where its front panel is, so the cards go
into a fixed inset measured as fractions of the slot. That is a guess, not
geometry read from the icon; :data:`PANEL` is the one place to tune it.
"""

from __future__ import annotations

from collections.abc import Sequence

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Gdk, GObject, Graphene, Gtk  # noqa: E402

# The cards' inset, as fractions of the slot. Chosen for the flat folder
# shapes of Adwaita, Breeze and Mint-Y: the tab stays visible above, the
# folder border stays visible around the cards.
PANEL: tuple[float, float, float, float] = (0.16, 0.34, 0.68, 0.44)
GAP = 0.02


class FolderFace(GObject.Object, Gdk.Paintable):
    """The theme's folder icon with up to two child previews in front of it."""

    __gtype_name__ = "VolnaFolderFace"

    def __init__(
        self,
        background: Gdk.Paintable,
        cards: Sequence[Gdk.Texture],
        size: int,
    ) -> None:
        super().__init__()
        self._background = background
        self._cards = tuple(cards[:2])
        self._size = max(1, size)

    @property
    def cards(self) -> tuple[Gdk.Texture, ...]:
        """The child previews this face draws, newest first."""
        return self._cards

    def do_snapshot(self, snapshot: Gtk.Snapshot, width: float, height: float) -> None:
        self._background.snapshot(snapshot, width, height)

        gap = max(1.0, width * GAP)
        cells = _cells(len(self._cards), _panel(width, height), gap)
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


def _panel(width: float, height: float) -> tuple[float, float, float, float]:
    x = width * PANEL[0]
    y = height * PANEL[1]
    return x, y, width * PANEL[2], height * PANEL[3]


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
