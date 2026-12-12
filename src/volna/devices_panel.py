"""Left panel section «Устройства»: mounted volumes, then unmounted removable ones.

A pure renderer for :func:`volna.devices.read_devices` and
:func:`volna.volumes.read_volumes`: the window hands it both lists and receives
a click either as the mount point's path (navigation) or as the id of a volume
that has no path yet (mounting). Discovery lives in the data modules, so this
module carries no policy beyond the row markup.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from xml.sax.saxutils import escape

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Pango  # noqa: E402

from .devices import DeviceEntry  # noqa: E402
from .glyph import icon  # noqa: E402
from .size import px  # noqa: E402
from .views.format import format_size  # noqa: E402
from .volumes import RemovableVolume  # noqa: E402

# The usage bar: 3 px tall, the design's salmon fill over a dark track.
_BAR_WIDTH = px(72)
_BAR_HEIGHT = px(3)


def _volume_summary(volume: RemovableVolume) -> list[str]:
    """Tooltip body of an unmounted volume: why it has no bar and what it is."""
    lines = ["Не смонтирован"]
    if volume.drive:
        lines.append(f"Диск {volume.drive}")
    if volume.device:
        lines.append(f"Устройство {volume.device}")
    return lines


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
    """Rows of mounted volumes with a usage bar, then unmounted removable ones.

    ``on_select`` receives the path of a mounted row and the window navigates
    the active tab there; ``on_mount`` receives the id of an attached volume
    that has no mount point yet and mounts it.
    """

    def __init__(
        self,
        on_select: Callable[[Path], None],
        on_mount: Callable[[str], None] | None = None,
    ) -> None:
        self._on_select = on_select
        self._on_mount = on_mount
        self._rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._rows.add_css_class("volna-device-rows")

        self.widget = Gtk.ScrolledWindow()
        self.widget.add_css_class("volna-device")
        self.widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.widget.set_vexpand(True)
        self.widget.set_child(self._rows)

    def show(
        self,
        devices: Sequence[DeviceEntry],
        volumes: Sequence[RemovableVolume] = (),
    ) -> None:
        """Render mounted ``devices``, then attached unmounted ``volumes``.

        The mounted rows come first and are sorted by mount point; an empty
        list renders nothing, not an empty state.
        """
        child = self._rows.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._rows.remove(child)
            child = following

        for device in sorted(devices, key=lambda entry: entry.path):
            self._rows.append(self._row(device))
        for volume in volumes:
            self._rows.append(self._volume_row(volume))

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

        content.append(self._bar(device.usage))
        row.set_child(content)
        row.connect("clicked", self._on_row_clicked, device.path)

        return row

    def _volume_row(self, volume: RemovableVolume) -> Gtk.Button:
        """A removable volume with no mount point: no bar, it mounts on click."""
        summary = _volume_summary(volume)
        row = Gtk.Button()
        row.add_css_class("volna-device-row")
        row.add_css_class("is-unmounted")
        row.set_halign(Gtk.Align.FILL)
        row.set_tooltip_markup(
            f"<b>{escape(str(volume.label))}</b>\n"
            + "\n".join(escape(line) for line in summary)
        )
        row.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
            [
                f"Смонтировать: {volume.label}",
                f"{volume.label}. " + " · ".join(summary),
            ],
        )

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        content.set_hexpand(True)
        content.append(icon("drive", px(16)))

        name = Gtk.Label(label=volume.label, xalign=0.0)
        name.add_css_class("volna-device-name")
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_hexpand(True)
        content.append(name)

        row.set_child(content)
        row.connect("clicked", self._on_volume_clicked, volume.id)

        return row

    def _bar(self, usage: float) -> Gtk.Box:
        track = Gtk.Box()
        track.add_css_class("volna-device-bar")
        track.set_size_request(_BAR_WIDTH, _BAR_HEIGHT)
        track.set_valign(Gtk.Align.CENTER)

        fill = Gtk.Box()
        fill.add_css_class("volna-device-bar-fill")
        fill.set_valign(Gtk.Align.CENTER)
        fill.set_hexpand(False)
        fill.set_size_request(max(1, int(_BAR_WIDTH * usage / 100)), _BAR_HEIGHT)
        track.append(fill)

        return track

    def _on_row_clicked(self, _row: Gtk.Button, path: Path) -> None:
        self._on_select(path)

    def _on_volume_clicked(self, _row: Gtk.Button, volume_id: str) -> None:
        if self._on_mount is not None:
            self._on_mount(volume_id)
