"""Registered View-panel settings, one module per setting.

The tuple is the only place that knows which settings exist and in what order
they appear; the panel groups them by ``section``. Adding a setting means a new
module next to the others plus one line here — ``panel.py`` stays untouched.
"""

from .base import SettingFeature
from .folders_first import FoldersFirstSetting
from .group_folders import GroupFoldersSetting
from .grouping import GroupingSetting
from .show_full_names import ShowFullNamesSetting
from .show_hidden import ShowHiddenSetting
from .sort_direction import SortDirectionSetting
from .sort_key import SortKeySetting
from .thumbnails import ThumbnailsSetting
from .view_mode import ViewModeSetting
from .zoom import ZoomSetting

# Order defines the section order in the popover: «Режим просмотра», then
# «Группировка», «Сортировка», «Параметры», «Масштаб» (first-seen grouping in
# panel.py; design/spec/03-layout.md §8).
SETTING_FEATURES: tuple[type[SettingFeature], ...] = (
    ViewModeSetting,
    GroupingSetting,
    GroupFoldersSetting,
    SortKeySetting,
    SortDirectionSetting,
    FoldersFirstSetting,
    ShowHiddenSetting,
    ShowFullNamesSetting,
    ThumbnailsSetting,
    ZoomSetting,
)

__all__ = [
    "SETTING_FEATURES",
    "FoldersFirstSetting",
    "GroupFoldersSetting",
    "GroupingSetting",
    "SettingFeature",
    "ShowFullNamesSetting",
    "ShowHiddenSetting",
    "SortDirectionSetting",
    "SortKeySetting",
    "ThumbnailsSetting",
    "ViewModeSetting",
    "ZoomSetting",
]
