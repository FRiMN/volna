"""Left panel section «Устройства»: one row per mounted volume with a usage bar.

A pure renderer for :func:`volna.devices.read_devices`: the window hands it the
entries and receives a click as the volume's path, which it turns into a
navigation of the active tab. Discovery lives in ``devices``, so this module
carries no policy beyond the row markup.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from xml.sax.saxutils import escape

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Pango  # noqa: E402

from .devices import DeviceEntry  # noqa: E402
from .display.settings import DEFAULT_LOW_SPACE_THRESHOLD, is_low_space  # noqa: E402
from .glyph import icon  # noqa: E402
from .size import px  # noqa: E402
from .views.format import format_size  # noqa: E402


def _summary(device: DeviceEntry) -> list[str]:
    """Tooltip body: free, used, share, read-only state and the backing device."""
    lines = [
        f"Свободно {format_size(device.free)} из {format_size(device.total)}",
        f"Занято {format_size(device.used)} ({device.usage:.0f} %)",
    ]
    if device.readonly:
        lines.append("Только чтение")
    if device.device:
        suffix = f" · {device.fstype}" if device.fstype else ""
        lines.append(f"Устройство {device.device}{suffix}")
    return lines


class DevicesPanel:
    """Rows of mounted volumes, each with the free space as a number.

    ``on_select`` receives the path of the row the user clicked; the window
    navigates the active tab there. ``low_space_threshold`` is in GiB: a volume
    whose capacity is below it uses 10 % of its capacity instead, so small cards
    are not permanently red.
    """

    def __init__(
        self,
        on_select: Callable[[Path], None],
        *,
        low_space_threshold: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
    ) -> None:
        self._on_select = on_select
        self._low_space_threshold = low_space_threshold
        self._rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._rows.add_css_class("volna-device-rows")

        self.widget = Gtk.ScrolledWindow()
        self.widget.add_css_class("volna-device")
        self.widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.widget.set_vexpand(True)
        self.widget.set_child(self._rows)

    def show(self, devices: Sequence[DeviceEntry]) -> None:
        """Render ``devices`` sorted by mount point; nothing for an empty list."""
        child = self._rows.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._rows.remove(child)
            child = following

        for device in sorted(devices, key=lambda entry: entry.path):
            self._rows.append(self._row(device))

    def set_low_space_threshold(self, gib: int) -> None:
        """Change the red threshold; the next refresh repaints the rows."""
        self._low_space_threshold = gib

    def _row(self, device: DeviceEntry) -> Gtk.Button:
        summary = _summary(device)
        row = Gtk.Button()
        row.add_css_class("volna-device-row")
        row.set_halign(Gtk.Align.FILL)
        row.set_tooltip_markup(
            f"<b>{escape(str(device.path))}</b>\n"
            + "\n".join(escape(line) for line in summary)
        )
        row.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
            [f"Перейти: {device.path}", f"{device.path}. " + " · ".join(summary)],
        )

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        content.set_hexpand(True)
        content.append(icon("drive", px(16)))

        name = Gtk.Label(label=device.label, xalign=0.0)
        name.add_css_class("volna-device-name")
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_hexpand(True)
        content.append(name)

        free = Gtk.Label(label=format_size(device.free), xalign=1.0)
        free.add_css_class("volna-device-free-space")
        free.set_valign(Gtk.Align.CENTER)
        if is_low_space(device.free, device.total, self._low_space_threshold):
            free.add_css_class("is-low")
        content.append(free)

        row.set_child(content)
        row.connect("clicked", self._on_row_clicked, device.path)

        return row

    def _on_row_clicked(self, _row: Gtk.Button, path: Path) -> None:
        self._on_select(path)
