"""Which listing items one tab has selected.

Not a ``Gtk.SelectionModel``: in «Значки» one model row holds several tiles and
in «Подробности» a group caption is a row between items, so a selected row is
not a selected item. The set is kept as paths, which stay meaningful across a
sort, a filter and a re-render, while a model index does not
(design/decisions/view/listing-selection.md).

The value is immutable: every interaction returns the next state, so the tab
replaces one value and views only ever paint it. Paths are the boundary to the
next feature — copy and move take a set of paths, not indices.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .rebasing import rebase_text

EMPTY: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Selection:
    """A tab's selected paths, its range anchor and its current item.

    ``anchor`` is where the next Shift+click starts its range — the last item
    clicked without Shift, whether or not it is still selected. ``current`` is
    the item the view outlines: the last click that left it selected, so
    Ctrl+clicking an item off clears it.
    """

    paths: frozenset[str] = EMPTY
    anchor: str | None = None
    current: str | None = None

    def clicked(self, path: str) -> Selection:
        """A plain click: exactly one item, and it becomes the anchor."""
        return Selection(frozenset({path}), path, path)

    def toggled(self, path: str) -> Selection:
        """Ctrl+click: add the item, or take it out without touching the rest."""
        anchor = path
        if path in self.paths:
            return Selection(
                self.paths - {path},
                anchor,
                None if self.current == path else self.current,
            )

        return Selection(self.paths | {path}, anchor, path)

    def ranged(self, paths: Iterable[str], current: str) -> Selection:
        """Shift+click: the span between the anchor and ``current``.

        The view chooses the order — «Столбцы» read by column, the other modes
        by row — because only it knows what the user sees. The anchor stays
        where it was, so a second Shift+click re-aims the same range.
        """
        return Selection(frozenset(paths), self.anchor or current, current)

    def all_of(self, paths: Iterable[str]) -> Selection:
        """Ctrl+A: everything the listing shows, keeping a usable anchor."""
        visible = frozenset(paths)

        return Selection(
            visible,
            self.anchor if self.anchor in visible else None,
            self.current if self.current in visible else None,
        )

    def banded(self, paths: Iterable[str]) -> Selection:
        """A rubber band: what the rectangle covered, and nothing else.

        A drag has no anchor and no current item — it is not a click — so a
        later Shift+click starts a fresh range instead of extending one the
        user never set.
        """
        return Selection(frozenset(paths))

    def removed(self, path: str) -> Selection:
        """Take one path out of the set, keeping the rest and its outline.

        The anchor and the current item go when they are the removed path: an
        outline around an object that is no longer selected, or a range that
        starts at one, would be a state the user cannot see.
        """
        if path not in self.paths:
            return self

        return Selection(
            self.paths - {path},
            None if self.anchor == path else self.anchor,
            None if self.current == path else self.current,
        )

    def cleared(self) -> Selection:
        """A click on empty space: nothing selected, no range to start from."""
        return Selection()

    def retained(self, available: Iterable[str]) -> Selection:
        """The part of the set the directory still has, for a re-render.

        A path gone from the directory leaves for good: the same rule must not
        put it back when it becomes available again
        (design/spec/05-interactions.md §12). What the listing merely hides —
        the filter, «Скрытые файлы» off, a collapsed group — is still in the
        directory and stays selected
        (design/decisions/view/selection-keeps-filtered.md).
        """
        known = frozenset(available)
        paths = self.paths & known
        anchor = self.anchor if self.anchor in known else None
        current = self.current if self.current in paths else None
        if paths == self.paths and anchor == self.anchor and current == self.current:
            return self

        return Selection(paths, anchor, current)

    def rewritten(self, old: str, new: str) -> Selection:
        """The set moved with an object or a directory that was renamed.

        The selection names paths, so a rename would otherwise drop what the
        user had picked: the renamed object leaves the set and its new path
        takes the same place, and every path under a renamed directory moves
        with it (design/decisions/files/rename.md).
        """
        if old == new:
            return self

        paths = frozenset(self._rebase(path, old, new) for path in self.paths)
        anchor = None if self.anchor is None else self._rebase(self.anchor, old, new)
        current = None if self.current is None else self._rebase(self.current, old, new)
        if current is not None and current not in paths:
            current = None

        if paths == self.paths and anchor == self.anchor and current == self.current:
            return self

        return Selection(paths, anchor, current)

    @staticmethod
    def _rebase(value: str, old: str, new: str) -> str:
        """``value`` moved with ``old``, or itself when it is elsewhere."""
        moved = rebase_text(value, old, new)
        return value if moved is None else moved
