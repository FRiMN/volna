"""Per-tab navigation history and the recent visits the panel shows.

The GTK panel and the left-panel section live in :mod:`volna.history.panel`
and :mod:`volna.history.section`; they are not imported here, so the tab can
keep its history without GTK.
"""

from .model import NavigationHistory, RecentVisit, recent_visits

__all__ = ["NavigationHistory", "RecentVisit", "recent_visits"]
