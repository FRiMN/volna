"""Name matching behind the listing's filter field (no GTK)."""

from __future__ import annotations

import pytest

from volna.filtering import (
    MAX_NAME_LENGTH,
    FilterMode,
    FilterQuery,
    fuzzy_match,
    literal_match,
)


def test_literal_is_one_contiguous_substring() -> None:
    assert literal_match("doc", "document.txt", case_sensitive=False)
    assert not literal_match("dct", "document.txt", case_sensitive=False)


def test_literal_ignores_case_by_default() -> None:
    assert FilterQuery("ДОК").matches("документ.txt")
    assert FilterQuery("doc").matches("DOCUMENT.TXT")


def test_literal_can_be_case_sensitive() -> None:
    query = FilterQuery("Док", case_sensitive=True)
    assert query.matches("Документ.txt")
    assert not query.matches("документ.txt")


def test_fuzzy_matches_a_gapped_subsequence() -> None:
    assert fuzzy_match("abc", "a_b_c.txt", case_sensitive=False)
    assert fuzzy_match("dct", "document.txt", case_sensitive=False)


def test_fuzzy_rejects_characters_out_of_order() -> None:
    assert not fuzzy_match("cba", "abc.txt", case_sensitive=False)


def test_fuzzy_ignores_case_by_default_and_honours_the_flag() -> None:
    assert FilterQuery("ёж", mode=FilterMode.FUZZY).matches("Ёжик.txt")
    assert not FilterQuery("ёж", mode=FilterMode.FUZZY, case_sensitive=True).matches(
        "Ёжик.txt"
    )


def test_fuzzy_query_longer_than_name_does_not_match() -> None:
    assert not fuzzy_match("abcdef", "abc", case_sensitive=False)


@pytest.mark.parametrize("mode", [FilterMode.LITERAL, FilterMode.FUZZY])
def test_empty_query_matches_every_name(mode: FilterMode) -> None:
    assert FilterQuery("", mode=mode).matches("anything")
    assert not FilterQuery("   ", mode=mode).active


def test_query_strips_outer_whitespace_but_keeps_inner_spaces() -> None:
    assert FilterQuery("  two words  ").text == "two words"


def test_updated_replaces_only_the_named_fields() -> None:
    query = FilterQuery("doc", FilterMode.LITERAL, False)

    assert query.updated(mode=FilterMode.FUZZY) == FilterQuery(
        "doc", FilterMode.FUZZY, False
    )
    assert query.updated(case_sensitive=True) == FilterQuery(
        "doc", FilterMode.LITERAL, True
    )
    assert query.updated(text="other") == FilterQuery(
        "other", FilterMode.LITERAL, False
    )


def test_query_is_capped_at_the_maximum_name_length() -> None:
    assert len(FilterQuery("a" * (MAX_NAME_LENGTH + 1)).text) == MAX_NAME_LENGTH
