"""Name matching for the listing's filter field.

The field filters the directory already loaded into a tab; it never walks the
tree. Both modes ask the same question — does this name contain the query in
order — and differ in how strict "in order" is:

* ``literal`` — the query is one contiguous substring of the name;
* ``fuzzy`` — the query's characters appear in the name in the same order, as
  in fzf, so ``abc`` matches ``a_b_c``.

Matching is case-insensitive by default. The «Aa» toggle makes it
case-sensitive; it applies to both modes. Ordering is deliberately not part of
this module: the listing keeps the user's chosen sort, so the fuzzy mode is a
filter, not a relevance-ranked result list
(design/decisions/view/name-filter.md).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

# Linux caps one name at NAME_MAX bytes (255 on ext4, xfs, btrfs, ...). The
# input is capped in characters, so this is an upper bound for any name: a
# longer query cannot match, and the cap also bounds the fuzzy pass.
MAX_NAME_LENGTH = 255


class FilterMode(StrEnum):
    """How strictly a query must match a name (the fzf toggle's value)."""

    LITERAL = "literal"
    FUZZY = "fuzzy"


@dataclass(frozen=True, slots=True)
class FilterQuery:
    """One tab's filter input: text, mode and case sensitivity.

    Leading and trailing whitespace is not part of a query: a field that looks
    empty must behave as empty. The text keeps the user's spacing inside the
    query.
    """

    text: str = ""
    mode: FilterMode = FilterMode.LITERAL
    case_sensitive: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "text", self.text.strip()[:MAX_NAME_LENGTH])
        if not isinstance(self.mode, FilterMode):
            object.__setattr__(self, "mode", FilterMode(self.mode))

    @property
    def active(self) -> bool:
        return bool(self.text)

    def updated(
        self,
        *,
        text: str | None = None,
        mode: FilterMode | None = None,
        case_sensitive: bool | None = None,
    ) -> FilterQuery:
        """Return a copy with the given fields replaced (``None`` keeps one)."""
        return FilterQuery(
            self.text if text is None else text,
            self.mode if mode is None else mode,
            self.case_sensitive if case_sensitive is None else case_sensitive,
        )

    def matches(self, name: str) -> bool:
        """Whether ``name`` is a hit for this query."""
        if not self.text:
            return True

        if self.mode is FilterMode.LITERAL:
            return literal_match(self.text, name, case_sensitive=self.case_sensitive)
        return fuzzy_match(self.text, name, case_sensitive=self.case_sensitive)


def literal_match(query: str, name: str, *, case_sensitive: bool) -> bool:
    """The query as one contiguous substring of the name."""
    if not case_sensitive:
        query = query.casefold()
        name = name.casefold()
    return query in name


def fuzzy_match(query: str, name: str, *, case_sensitive: bool) -> bool:
    """The query's characters in order, with arbitrary gaps.

    This is fzf's acceptance rule, not its scoring: the best alignment and its
    rank are irrelevant while the listing keeps its own sort.
    """
    if not query:
        return True

    if not case_sensitive:
        query = query.casefold()
        name = name.casefold()

    if len(query) > len(name):
        return False

    matched = 0
    for char in name:
        if char == query[matched]:
            matched += 1
            if matched == len(query):
                return True

    return False
