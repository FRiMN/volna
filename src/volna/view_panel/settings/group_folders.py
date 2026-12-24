"""«Группировка» section: collect folders into one leading «Папки» group.

The control lives next to the grouping radios (issue #93,
design/decisions/product/group-folders.md). Without grouping it has no effect,
so it stays visible but insensitive with a visible reason, keeping its stored
value — the same mode-dependent gate as the table-only settings.
"""

from __future__ import annotations

import gi

from ...i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ...display import Grouping, ViewCapabilities, ViewSettings  # noqa: E402
from ..controls import checkbox_row  # noqa: E402
from .base import ChangeCallback, SettingFeature, SettingsSection  # noqa: E402

_NO_GROUPING_TOOLTIP = _("Does not apply without grouping")
_EXPLANATION_TOOLTIP = _(
    "Folders are collected into a separate “Folders” group at the top. When disabled, folders go into date or size groups (a directory's size is its inode size)."
)


class GroupFoldersSetting(SettingFeature):
    id = "group-folders"
    section = SettingsSection.grouping

    def __init__(self, on_change: ChangeCallback) -> None:
        super().__init__(on_change)
        self._button: Gtk.CheckButton | None = None

    def available(self, capabilities: ViewCapabilities) -> bool:
        return capabilities.grouping

    def widget(self) -> Gtk.Widget:
        self._button = checkbox_row(_("Folders in a separate group"))
        self._button.connect("toggled", self._on_toggled)

        return self._button

    def sync(self, settings: ViewSettings) -> None:
        if self._button is None:
            return

        self._button.set_active(settings.group_folders)
        grouped = settings.grouping is not Grouping.NONE
        self._button.set_sensitive(grouped)
        self._button.set_tooltip_text(
            _EXPLANATION_TOOLTIP if grouped else _NO_GROUPING_TOOLTIP
        )

    def _on_toggled(self, button: Gtk.CheckButton) -> None:
        self._emit(group_folders=button.get_active())
