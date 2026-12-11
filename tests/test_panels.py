"""Pure tests for the window panel layout (design/decisions/panels/panel-visibility.md, design/decisions/panels/active-section.md)."""

import json

import pytest

from volna.display import (
    BOTTOM_MAX_HEIGHT,
    BOTTOM_MIN_HEIGHT,
    DEFAULT_BOTTOM_HEIGHT,
    DEFAULT_LEFT_WIDTH,
    LEFT_MAX_WIDTH,
    LEFT_MIN_WIDTH,
    LEFT_SECTIONS,
    PanelState,
)


def test_defaults_open_both_panels_on_places() -> None:
    panels = PanelState()

    assert panels.left_open is True
    assert panels.left_section == "places"
    assert panels.bottom_open is True
    assert panels.left_width == DEFAULT_LEFT_WIDTH
    assert panels.bottom_height == DEFAULT_BOTTOM_HEIGHT


def test_to_mapping_is_the_stored_object() -> None:
    mapping = PanelState(
        left_open=False,
        left_section="devices",
        bottom_open=True,
        left_width=320,
        bottom_height=180,
    ).to_mapping()

    assert mapping == {
        "left_open": False,
        "left_section": "devices",
        "bottom_open": True,
        "left_width": 320,
        "bottom_height": 180,
    }
    assert json.loads(json.dumps(mapping)) == mapping


def test_from_mapping_round_trips() -> None:
    panels = PanelState(left_open=False, left_section="history", bottom_open=True)

    assert PanelState.from_mapping(panels.to_mapping()) == panels


def test_every_left_section_round_trips() -> None:
    for section in LEFT_SECTIONS:
        panels = PanelState(left_section=section)

        assert PanelState.from_mapping(panels.to_mapping()) == panels


@pytest.mark.parametrize("raw", [None, {}, [], "text", 42])
def test_missing_or_unusable_panels_read_as_the_design_defaults(raw: object) -> None:
    assert PanelState.from_mapping(raw) == PanelState()


@pytest.mark.parametrize(("raw", "expected"), [(0, False), (1, True)])
def test_hand_edited_zero_and_one_still_read(raw: object, expected: bool) -> None:
    assert PanelState.from_mapping({"left_open": raw}).left_open is expected


@pytest.mark.parametrize("raw", [None, "yes", 2, -1, 1.0])
def test_unusable_value_keeps_its_default(raw: object) -> None:
    panels = PanelState.from_mapping({"left_open": raw, "bottom_open": False})

    assert panels.left_open is True
    assert panels.bottom_open is False


def test_a_missing_key_keeps_the_default_of_that_panel() -> None:
    assert PanelState.from_mapping({"bottom_open": False}) == PanelState(
        left_open=True, left_section="places", bottom_open=False
    )


@pytest.mark.parametrize("raw", [None, "", "places ", "recent", 42, ["history"]])
def test_unknown_left_section_falls_back_to_places(raw: object) -> None:
    assert PanelState.from_mapping({"left_section": raw}).left_section == "places"


def test_sizes_round_trip_with_the_layout() -> None:
    panels = PanelState(left_width=320, bottom_height=180)

    assert PanelState.from_mapping(panels.to_mapping()) == panels


def test_missing_sizes_keep_the_design_defaults() -> None:
    panels = PanelState.from_mapping({"left_open": False})

    assert panels.left_width == DEFAULT_LEFT_WIDTH
    assert panels.bottom_height == DEFAULT_BOTTOM_HEIGHT


@pytest.mark.parametrize(
    ("key", "raw", "expected"),
    [
        ("left_width", 0, LEFT_MIN_WIDTH),
        ("left_width", 10_000, LEFT_MAX_WIDTH),
        ("bottom_height", 0, BOTTOM_MIN_HEIGHT),
        ("bottom_height", 10_000, BOTTOM_MAX_HEIGHT),
    ],
)
def test_a_stored_size_outside_the_bounds_is_clamped(
    key: str, raw: int, expected: int
) -> None:
    panels = PanelState.from_mapping({key: raw})

    assert getattr(panels, key) == expected


@pytest.mark.parametrize("raw", [None, "", "280", True, [280], float("nan")])
def test_an_unusable_size_keeps_its_default(raw: object) -> None:
    panels = PanelState.from_mapping({"left_width": raw, "bottom_height": raw})

    assert panels.left_width == DEFAULT_LEFT_WIDTH
    assert panels.bottom_height == DEFAULT_BOTTOM_HEIGHT


def test_a_hand_edited_fractional_size_is_rounded() -> None:
    panels = PanelState.from_mapping({"left_width": 300.6, "bottom_height": 180.2})

    assert panels.left_width == 301
    assert panels.bottom_height == 180


def test_normalized_clamps_a_directly_constructed_state() -> None:
    panels = PanelState(left_width=10, bottom_height=10_000).normalized()

    assert panels.left_width == LEFT_MIN_WIDTH
    assert panels.bottom_height == BOTTOM_MAX_HEIGHT
