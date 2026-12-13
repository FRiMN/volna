"""Left panel section «Устройства»: mounted volumes and attached ones.

The window rebuilds the page when the mount table or the volume set changes
(the watcher owns the events, design/decisions/panels/devices-live-update.md
and design/decisions/panels/devices-unmounted.md), so this section only reads
both sources. An unreadable table empties the mounted rows and is reported
once per failure streak, not on every refresh (R-DEGRADE).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..display import DEFAULT_LOW_SPACE_THRESHOLD  # noqa: E402
from ..sections_base import LeftSection  # noqa: E402
from ..tab import DirectoryTab  # noqa: E402
from ..volumes import read_mounted_volumes, read_volumes  # noqa: E402
from .model import read_devices  # noqa: E402
from .panel import DevicesPanel  # noqa: E402


class DevicesSection(LeftSection):
    """Mounted volumes and their usage, then attached but unmounted volumes."""

    follows_tab = True

    def __init__(
        self,
        on_select: Callable[[Path], None],
        low_space_gib: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
        *,
        on_mount: Callable[[str], None] | None = None,
        on_unmount: Callable[[Path], None] | None = None,
        on_stop: Callable[[Path], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.panel = DevicesPanel(
            on_select,
            on_mount,
            on_unmount,
            on_stop,
            low_space_threshold=low_space_gib,
        )
        self._on_error = on_error
        self._reported_error = ""
        super().__init__("devices", self.panel.widget)

    def close(self) -> None:
        self.panel.close()

    def refresh(self, _tab: DirectoryTab | None) -> None:
        found = read_devices()
        mounted = read_mounted_volumes()
        self.panel.show(
            found.entries,
            read_volumes(),
            unmountable={volume.path for volume in mounted},
            stoppable={volume.path for volume in mounted if volume.can_stop},
        )
        if found.error and found.error != self._reported_error:
            self._reported_error = found.error
            if self._on_error is not None:
                self._on_error(found.error)
        elif not found.error:
            self._reported_error = ""
