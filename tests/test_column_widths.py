"""Pure tests for the global «Подробности» column widths (design/decisions/view/column-widths.md)."""

import json

import pytest

from volna.display import (
    DATE_MAX_WIDTH,
    DATE_MIN_WIDTH,
    DEFAULT_DATE_WIDTH,
    DEFAULT_SIZE_WIDTH,
    SIZE_MAX_WIDTH,
    SIZE_MIN_WIDTH,
    ColumnWidths,
)


def test_defaults_are_the_design_widths() -> None:
    widths = ColumnWidths()

    assert widths.size == DEFAULT_SIZE_WIDTH == 96
    assert widths.date == DEFAULT_DATE_WIDTH == 168


def test_to_mapping_is_the_stored_object() -> None:
    mapping = ColumnWidths(size=100, date=200).to_mapping()

    assert mapping == {"size": 100, "date": 200}
    assert json.loads(json.dumps(mapping)) == mapping


def test_from_mapping_round_trips() -> None:
    widths = ColumnWidths(size=134, date=222)

    assert ColumnWidths.from_mapping(widths.to_mapping()) == widths


@pytest.mark.parametrize("raw", [None, {}, [], "text", 42])
def test_missing_or_unusable_section_falls_back_to_defaults(raw: object) -> None:
    assert ColumnWidths.from_mapping(raw) == ColumnWidths()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("wide", 96), (True, 96), (None, 96), (float("nan"), 96), (float("inf"), 96)],
)
def test_unusable_value_keeps_its_default(raw: object, expected: int) -> None:
    widths = ColumnWidths.from_mapping({"size": raw, "date": 200})

    assert widths.size == expected
    assert widths.date == 200


def test_stored_values_are_clamped_into_the_readable_range() -> None:
    narrow = ColumnWidths.from_mapping({"size": 1, "date": 1})
    wide = ColumnWidths.from_mapping({"size": 10_000, "date": 10_000})

    assert (narrow.size, narrow.date) == (SIZE_MIN_WIDTH, DATE_MIN_WIDTH)
    assert (wide.size, wide.date) == (SIZE_MAX_WIDTH, DATE_MAX_WIDTH)


def test_normalized_clamps_an_in_memory_snapshot() -> None:
    assert ColumnWidths(size=0, date=9999).normalized() == ColumnWidths(
        size=SIZE_MIN_WIDTH, date=DATE_MAX_WIDTH
    )
    assert ColumnWidths(size=96, date=168).normalized() == ColumnWidths()
