"""Content zoom: one factor for the cells of «Значки» and «Столбцы».

The zoom is a fixed ladder of sixteen steps from 50 % to 200 %
(design/decisions/view/content-zoom-max.md). ``zoom`` stores the percentage
itself (100 = the reference size); files written before the ladder was stored
as a percentage are migrated by the stores from schema 1.
"""

from __future__ import annotations

import pytest

from volna.display import DEFAULT_CAPABILITIES, ViewSettings
from volna.display.zoom import (
    DEFAULT_ZOOM,
    MAX_ZOOM,
    MIN_ZOOM,
    ZOOM_STEPS,
    column_icon_size,
    column_name_chars,
    snap_zoom,
    tile_icon_size,
)

EXPECTED = [
    (50, 30, 24, 14),
    (60, 36, 29, 17),
    (70, 42, 34, 20),
    (80, 48, 38, 22),
    (90, 54, 43, 25),
    (100, 60, 48, 28),
    (110, 66, 53, 31),
    (120, 72, 58, 34),
    (130, 78, 62, 36),
    (140, 84, 67, 39),
    (150, 90, 72, 42),
    (160, 96, 77, 45),
    (170, 102, 82, 48),
    (180, 108, 86, 50),
    (190, 114, 91, 53),
    (200, 120, 96, 56),
]


def test_the_ladder_is_sixteen_percent_steps() -> None:
    assert tuple(range(50, 201, 10)) == ZOOM_STEPS
    assert (MIN_ZOOM, MAX_ZOOM) == (50, 200)
    assert DEFAULT_ZOOM == 100
    assert ViewSettings().zoom == DEFAULT_ZOOM


@pytest.mark.parametrize(("zoom", "tile", "column_icon", "name_chars"), EXPECTED)
def test_each_step_scales_the_content_metrics(
    zoom: int,
    tile: int,
    column_icon: int,
    name_chars: int,
) -> None:
    assert tile_icon_size(zoom) == tile
    assert column_icon_size(zoom) == column_icon
    assert column_name_chars(zoom) == name_chars


def test_the_metrics_grow_monotonically() -> None:
    tiles = [tile_icon_size(zoom) for zoom in ZOOM_STEPS]
    icons = [column_icon_size(zoom) for zoom in ZOOM_STEPS]
    names = [column_name_chars(zoom) for zoom in ZOOM_STEPS]

    assert tiles == sorted(set(tiles))
    assert icons == sorted(set(icons))
    assert names == sorted(set(names))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (50, 50),
        (54, 50),
        (55, 60),
        (56, 60),
        (80, 80),
        (85, 90),
        (100, 100),
        (137, 140),
        (200, 200),
        (0, 50),
        (250, 200),
    ],
)
def test_stored_values_snap_to_the_ladder(raw: int, expected: int) -> None:
    assert snap_zoom(raw) == expected


@pytest.mark.parametrize("zoom", ZOOM_STEPS)
def test_settings_normalize_zoom_to_a_step(zoom: int) -> None:
    assert ViewSettings(zoom=zoom).normalized(DEFAULT_CAPABILITIES).zoom == zoom


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(0, 50), (45, 50), (55, 60), (250, 200)],
)
def test_settings_clamp_zoom_to_the_usable_range(raw: int, expected: int) -> None:
    assert ViewSettings(zoom=raw).normalized(DEFAULT_CAPABILITIES).zoom == expected
