"""Which «Места» rows and groups the user shows, stored in ``settings.json``.

The registry and its order are product policy (:mod:`volna.places`); the file
carries the hidden place ids and the group switches. A build that adds a place
or a group shows it by default, and an id this build does not know is harmless
— it simply matches no row, so hiding a place on a machine where its directory
is absent survives the directory appearing later
(design/decisions/panels/places.md).

Pure data, no GTK.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..places import PLACE_GROUP_IDS


@dataclass(frozen=True, slots=True)
class PlacesState:
    """The hidden place ids and the disabled optional groups."""

    hidden: frozenset[str] = frozenset()
    disabled_groups: frozenset[str] = frozenset()

    def is_visible(self, place_id: str) -> bool:
        return place_id not in self.hidden

    def with_visible(self, place_id: str, visible: bool) -> PlacesState:
        """The state with one place shown or hidden; unchanged when it already is."""
        hidden = set(self.hidden)
        if visible:
            hidden.discard(place_id)
        else:
            hidden.add(place_id)

        return PlacesState(
            hidden=frozenset(hidden), disabled_groups=self.disabled_groups
        )

    def is_group_enabled(self, group_id: str) -> bool:
        return group_id not in self.disabled_groups

    def with_group(self, group_id: str, enabled: bool) -> PlacesState:
        """The state with one group switched on or off; unchanged when it already is."""
        disabled = set(self.disabled_groups)
        if enabled:
            disabled.discard(group_id)
        else:
            disabled.add(group_id)

        return PlacesState(hidden=self.hidden, disabled_groups=frozenset(disabled))

    def to_mapping(self) -> dict[str, object]:
        # Sorted for a stable file: the panel order lives in the registry,
        # this object is a set, and rewriting the same state must not reorder
        # the payload (the store skips an identical write).
        return {
            "hidden": sorted(self.hidden),
            "groups": {
                group_id: self.is_group_enabled(group_id)
                for group_id in PLACE_GROUP_IDS
            },
        }

    @classmethod
    def from_mapping(cls, raw: object) -> PlacesState:
        """Decode the stored object; unusable parts keep their defaults."""
        if not isinstance(raw, Mapping):
            return cls()

        return cls(
            hidden=_hidden(raw.get("hidden")),
            disabled_groups=_disabled_groups(raw.get("groups")),
        )


def _hidden(raw: object) -> frozenset[str]:
    if not isinstance(raw, (list, tuple, set, frozenset)):
        return frozenset()

    return frozenset(item for item in raw if isinstance(item, str) and item)


def _disabled_groups(raw: object) -> frozenset[str]:
    if not isinstance(raw, Mapping):
        return frozenset()

    disabled: set[str] = set()
    for group_id in PLACE_GROUP_IDS:
        value = raw.get(group_id)
        # An absent or unusable value keeps the group: a new group appears
        # without a migration, and a hand-edited 0 still reads as «off».
        if isinstance(value, bool):
            enabled = value
        elif isinstance(value, int) and value in (0, 1):
            enabled = bool(value)
        else:
            continue
        if not enabled:
            disabled.add(group_id)

    return frozenset(disabled)
