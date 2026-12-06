"""Pure tests for the window panel layout (07-decisions D36)."""

import json

import pytest

from volna.display import PanelState


def test_defaults_open_both_panels() -> None:
    panels = PanelState()

    assert panels.left_open is True
    assert panels.bottom_open is True


def test_to_mapping_is_the_stored_object() -> None:
    mapping = PanelState(left_open=False, bottom_open=True).to_mapping()

    assert mapping == {"left_open": False, "bottom_open": True}
    assert json.loads(json.dumps(mapping)) == mapping


def test_from_mapping_round_trips() -> None:
    panels = PanelState(left_open=False, bottom_open=True)

    assert PanelState.from_mapping(panels.to_mapping()) == panels


@pytest.mark.parametrize("raw", [None, {}, [], "text", 42])
def test_missing_or_unusable_section_opens_both_panels(raw: object) -> None:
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
        left_open=True, bottom_open=False
    )
