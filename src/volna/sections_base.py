"""Shared contract of the left panel sections.

One object per rail section owns its page and the policy of filling it. This
module holds only the base: the section interface and the header action it may
offer. The sections themselves live with their area — :mod:`volna.bookmarks`
and :mod:`volna.devices` — or in :mod:`volna.sections` for the ones that stay
with the window (places, files, history, network).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .display import LEFT_SECTIONS  # noqa: E402
from .tab import DirectoryTab  # noqa: E402


@dataclass(frozen=True)
class LeftAction:
    """A header button a section offers; clicking it calls ``activate``.

    ``state`` is for a toggle: it returns the glyph and tooltip that describe
    the current state, and the window re-applies them after every activation.
    The section owns the state; the window never switches on an action id.
    """

    id: str
    glyph: str
    tooltip: str
    activate: Callable[[], None]
    state: Callable[[], tuple[str, str]] | None = None


class LeftSection:
    """A page of the left panel and the rules for filling it.

    ``follows_tab`` marks a section whose contents depend on the active tab:
    the window refreshes it on every activation and navigation. ``actions``
    lists the extra header buttons the section owns, in order; the window
    builds and shows them, the section decides where they go. Action ids are
    unique across sections. ``shows_locate`` exposes the header's «reveal
    active directory» action.
    """

    id: str
    widget: Gtk.Widget
    follows_tab = False
    shows_locate = False
    actions: tuple[LeftAction, ...] = ()

    def __init__(self, section_id: str, widget: Gtk.Widget) -> None:
        self.id = section_id
        self.widget = widget

    @property
    def title(self) -> str:
        return LEFT_SECTIONS[self.id]

    def refresh(self, tab: DirectoryTab | None) -> None:
        """Fill the page from the current state; empty sections do nothing."""

    def on_open(self, tab: DirectoryTab | None) -> None:
        """The panel or section just became visible; fill it by default."""
        self.refresh(tab)

    def close(self) -> None:
        """Release timers and threads when the window closes."""
