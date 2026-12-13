"""Left panel section «История»: the active tab's visited directories."""

from __future__ import annotations

from collections.abc import Callable

from ..sections_base import LeftSection
from ..tab import DirectoryTab
from .model import recent_visits
from .panel import HistoryPanel


class HistorySection(LeftSection):
    """Visits of the active tab, newest first."""

    follows_tab = True

    def __init__(self, on_select: Callable[[int], None]) -> None:
        self.panel = HistoryPanel(on_select)
        super().__init__("history", self.panel.widget)

    def refresh(self, tab: DirectoryTab | None) -> None:
        if tab is None:
            self.panel.show((), None)
            return

        self.panel.show(recent_visits(tab.history_entries), tab.path)
