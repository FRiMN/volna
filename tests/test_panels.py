"""Pure tests for the window panel layout (design/decisions/panels/panel-visibility.md, design/decisions/panels/active-section.md)."""

import json

import pytest

from volna.display import LEFT_SECTIONS, PanelState


def test_defaults_open_both_panels_on_places() -> None:
    panels = PanelState()

    assert panels.left_open is True
    assert panels.left_section == "places"
    assert panels.bottom_open is True


def test_to_mapping_is_the_stored_object() -> None:
    mapping = PanelState(
        left_open=False, left_section="devices", bottom_open=True
    ).to_mapping()

    assert mapping == {
        "left_open": False,
        "left_section": "devices",
        "bottom_open": True,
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


@pytest.mark.parametrize("raw", [None, "", "places ", "bookmarks", 42, ["history"]])
def test_unknown_left_section_falls_back_to_places(raw: object) -> None:
    assert PanelState.from_mapping({"left_section": raw}).left_section == "places"
