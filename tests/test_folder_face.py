"""The folder face: the theme icon plus cards, drawn at snapshot time.

The geometry is the one place the theme cannot help: a folder icon declares no
front panel, so the cards go into a fixed inset. These tests pin the inset
arithmetic and that the paintable draws within the slot.
"""

from __future__ import annotations

import pytest

pytest.importorskip("gi")


def _geometry():
    from volna.views.folder_face import _cells, _panel

    return _cells, _panel


def _texture(width: int = 128, height: int = 96):
    import gi

    gi.require_version("GdkPixbuf", "2.0")

    from gi.repository import Gdk, GdkPixbuf

    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
    pixbuf.fill(0x4A88D8FF)
    return Gdk.Texture.new_for_pixbuf(pixbuf)


def test_two_cards_split_the_panel_and_stay_inside_it(gtk_display) -> None:
    _, panel = _geometry()
    _cells, _ = _geometry()

    x, y, width, height = panel(60.0, 60.0)
    cells = _cells(2, (x, y, width, height), 2.0)

    assert len(cells) == 2
    assert cells[0][0] == pytest.approx(x)
    assert cells[0][0] + cells[0][2] + 2.0 == pytest.approx(cells[1][0])
    assert cells[1][0] + cells[1][2] == pytest.approx(x + width)
    assert all(cell[1] == pytest.approx(y) for cell in cells)
    assert all(cell[3] == pytest.approx(height) for cell in cells)


def test_one_card_takes_the_whole_panel(gtk_display) -> None:
    _, panel = _geometry()
    _cells, _ = _geometry()

    rect = panel(60.0, 60.0)

    assert _cells(1, rect, 2.0) == [rect]


def test_the_panel_stays_inside_the_slot(gtk_display) -> None:
    _, panel = _geometry()

    for size in (40, 48, 60, 72):
        x, y, width, height = panel(float(size), float(size))
        assert x > 0 and y > 0
        assert x + width <= size
        assert y + height <= size


def test_the_face_draws_into_its_slot(gtk_display) -> None:
    from gi.repository import Gdk, Gtk

    from volna.views.folder_face import FolderFace

    background = _texture(60, 60)
    face = FolderFace(background, [_texture()], 60)

    assert face.get_intrinsic_width() == 60
    assert face.get_intrinsic_height() == 60
    assert face.get_intrinsic_aspect_ratio() == 1.0
    assert face.get_flags() & Gdk.PaintableFlags.SIZE
    assert len(face.cards) == 1

    snapshot = Gtk.Snapshot.new()
    face.snapshot(snapshot, 60, 60)
    assert snapshot.to_node() is not None


def test_the_face_keeps_at_most_two_cards(gtk_display) -> None:
    from volna.views.folder_face import FolderFace

    face = FolderFace(_texture(60, 60), [_texture(), _texture(), _texture()], 60)

    assert len(face.cards) == 2
