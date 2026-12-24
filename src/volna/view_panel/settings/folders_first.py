"""«Параметры» section: folders before files.

When «Папки отдельной группой» already puts folders in their own leading
group, order inside the remaining groups has no folders to move, so the
checkbox stays visible but insensitive with a reason and keeps its value
(design/decisions/product/group-folders.md).
"""

from __future__ import annotations

import gi

from ...i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ...display import Grouping, ViewSettings  # noqa: E402
from ..controls import checkbox_row  # noqa: E402
from .base import ChangeCallback, SettingFeature, SettingsSection  # noqa: E402

_GROUPED_TOOLTIP = _("Folders are already in a separate group")


class FoldersFirstSetting(SettingFeature):
    id = "folders-first"
    section = SettingsSection.params

    def __init__(self, on_change: ChangeCallback) -> None:
        super().__init__(on_change)
        self._button: Gtk.CheckButton | None = None

    def widget(self) -> Gtk.Widget:
        self._button = checkbox_row(_("Folders before files"))
        self._button.connect("toggled", self._on_toggled)

        return self._button

    def sync(self, settings: ViewSettings) -> None:
        if self._button is None:
            return

        self._button.set_active(settings.folders_first)
        grouped_apart = (
            settings.group_folders and settings.grouping is not Grouping.NONE
        )
        self._button.set_sensitive(not grouped_apart)
        self._button.set_tooltip_text(_GROUPED_TOOLTIP if grouped_apart else None)

    def _on_toggled(self, button: Gtk.CheckButton) -> None:
        self._emit(folders_first=button.get_active())
