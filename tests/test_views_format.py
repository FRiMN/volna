from volna.core import Counters
from volna.views.format import (
    folder_size_tooltip,
    format_counters,
    format_date,
    format_folder_size,
    format_size,
)


def test_format_size() -> None:
    assert format_size(None) == "—"
    assert format_size(0) == "0 Б"
    assert format_size(512) == "512 Б"
    assert format_size(1024) == "1,0 КиБ"
    assert format_size(1536) == "1,5 КиБ"
    assert format_size(1024 * 1024) == "1,0 МиБ"


def test_format_date() -> None:
    assert format_date(None) == "—"
    assert format_date(0.0).count(".") == 2


def test_format_folder_size_marks_only_the_incomplete_sum() -> None:
    assert format_folder_size(1536, approximate=False) == "1,5 КиБ"
    assert format_folder_size(1536, approximate=True) == "~1,5 КиБ"


def test_folder_size_tooltip_names_the_limit() -> None:
    tooltip = folder_size_tooltip(3)

    assert "3" in tooltip
    assert "тома" in tooltip


def test_format_counters_can_mark_a_total_approximate() -> None:
    counters = Counters(1, 4, 2500)

    assert format_counters(counters) == "1 папок · 4 файлов (2,4 КиБ)"
    assert format_counters(counters, approximate=True) == (
        "1 папок · 4 файлов (~2,4 КиБ)"
    )
