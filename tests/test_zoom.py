"""Content zoom: one factor for the cells of «Значки» and «Столбцы».

The zoom is a fixed ladder of five steps (design/decisions/view/content-zoom.md):
80, 90, 100, 110 and 120 % of the content metrics. The stored value keeps the
0..100 range of ``settings.json``; 50 is the 100 % step.
"""

from __future__ import annotations

import pytest

from volna.display import DEFAULT_CAPABILITIES, ViewSettings
from volna.display.zoom import (
    DEFAULT_ZOOM,
    ZOOM_STEPS,
    column_icon_size,
    column_name_chars,
    snap_zoom,
    tile_icon_size,
    zoom_percent,
)

EXPECTED = [
    (0, 80, 48, 38, 22),
    (25, 90, 54, 43, 25),
    (50, 100, 60, 48, 28),
    (75, 110, 66, 53, 31),
    (100, 120, 72, 58, 34),
]


def test_the_ladder_is_five_fixed_steps() -> None:
    assert ZOOM_STEPS == (0, 25, 50, 75, 100)
    assert DEFAULT_ZOOM == 50
    assert ViewSettings().zoom == DEFAULT_ZOOM


@pytest.mark.parametrize(
    ("zoom", "percent", "tile", "column_icon", "name_chars"), EXPECTED
)
def test_each_step_scales_the_content_metrics(
    zoom: int,
    percent: int,
    tile: int,
    column_icon: int,
    name_chars: int,
) -> None:
    assert zoom_percent(zoom) == percent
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
        (0, 0),
        (12, 0),
        (13, 25),
        (37, 25),
        (38, 50),
        (62, 50),
        (63, 75),
        (85, 75),
        (87, 75),
        (88, 100),
        (100, 100),
        (-40, 0),
        (200, 100),
    ],
)
def test_stored_values_snap_to_the_ladder(raw: int, expected: int) -> None:
    assert snap_zoom(raw) == expected


def test_out_of_range_values_are_clamped_then_snapped() -> None:
    assert snap_zoom(-1000) == 0
    assert snap_zoom(1000) == 100


@pytest.mark.parametrize("zoom", ZOOM_STEPS)
def test_settings_normalize_zoom_to_a_step(zoom: int) -> None:
    assert ViewSettings(zoom=zoom).normalized(DEFAULT_CAPABILITIES).zoom == zoom
