"""Left panel section «Устройства»: mounted volumes, then unmounted removable ones.

A pure renderer for :func:`volna.devices.read_devices` and
:func:`volna.volumes.read_volumes`: the window hands it both lists and receives
a click either as the mount point's path (navigation) or as the id of a volume
that has no path yet (mounting). Discovery lives in the data modules, so this
module carries no policy beyond the row markup.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence, Set
from pathlib import Path
from xml.sax.saxutils import escape

import gi

from ..i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, Gtk, Pango  # noqa: E402

from ..display.settings import DEFAULT_LOW_SPACE_THRESHOLD, is_low_space  # noqa: E402
from ..glyph import icon  # noqa: E402
from ..size import px  # noqa: E402
from ..views.format import format_size  # noqa: E402
from ..volumes import RemovableVolume  # noqa: E402
from ..widgets import dismiss_on_outside_click  # noqa: E402
from .model import DeviceEntry  # noqa: E402


def _volume_summary(volume: RemovableVolume) -> list[str]:
    """Tooltip body of an unmounted volume: why it has no number and what it is."""
    lines = [_("Не смонтирован")]
    if volume.drive:
        lines.append(_("Диск %(drive)s") % {"drive": volume.drive})
    if volume.device:
        lines.append(_("Устройство %(device)s") % {"device": volume.device})
    return lines


def _summary(device: DeviceEntry, *, low: bool, threshold_gib: int) -> list[str]:
    """Tooltip body: low-space state, free, used, read-only state and device.

    The word «Мало места» is the second carrier of the red state: the number
    alone would leave it visible only through colour (R-STATE-CONTRAST).
    """
    free = format_size(device.free)
    total = format_size(device.total)
    lines = [
        _("Мало места: свободно %(free)s из %(total)s") % {"free": free, "total": total}
        if low
        else _("Свободно %(free)s из %(total)s") % {"free": free, "total": total},
        _("Занято %(used)s (%(usage).0f %%)")
        % {"used": format_size(device.used), "usage": device.usage},
    ]
    if low:
        lines.append(
            _("Порог — не больше %(threshold)d ГиБ") % {"threshold": threshold_gib}
        )
    if device.readonly:
        lines.append(_("Только чтение"))
    if device.device:
        suffix = f" · {device.fstype}" if device.fstype else ""
        lines.append(
            _("Устройство %(device)s%(suffix)s")
            % {"device": device.device, "suffix": suffix}
        )
    return lines


class DevicesPanel:
    """Rows of mounted volumes, each with the free space as a number, then
    unmounted removable ones.

    ``on_select`` receives the path of a mounted row and the window navigates
    the active tab there; ``on_mount`` receives the id of an attached volume
    that has no mount point yet and mounts it; ``on_unmount`` receives the
    mount point of a row whose volume can be unmounted; ``on_stop`` receives
    it for a drive that can be safely removed (design/decisions/
    panels/devices-unmount.md, panels/devices-safely-remove.md). Both actions
    live in the row's context menu, each with its own tooltip.
    ``low_space_threshold`` is in GiB: a volume whose capacity is below it uses
    10 % of its capacity instead, so small cards are not permanently red.
    """

    def __init__(
        self,
        on_select: Callable[[Path], None],
        on_mount: Callable[[str], None] | None = None,
        on_unmount: Callable[[Path], None] | None = None,
        on_stop: Callable[[Path], None] | None = None,
        *,
        low_space_threshold: int = DEFAULT_LOW_SPACE_THRESHOLD.value,
    ) -> None:
        self._on_select = on_select
        self._on_mount = on_mount
        self._on_unmount = on_unmount
        self._on_stop = on_stop
        self._unmountable: Set[Path] = frozenset()
        self._stoppable: Set[Path] = frozenset()
        self._menu: Gtk.Popover | None = None
        self._low_space_threshold = low_space_threshold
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
        *,
        unmountable: Set[Path] = frozenset(),
        stoppable: Set[Path] = frozenset(),
    ) -> None:
        """Render mounted ``devices``, then attached unmounted ``volumes``.

        The mounted rows come first and are sorted by mount point; an empty
        list renders nothing, not an empty state. ``unmountable`` and
        ``stoppable`` name the mount points whose context menu offers
        «Отмонтировать» and «Безопасно извлечь».
        """
        # A rebuild while a row menu is open would leave it anchored to a row
        # that is no longer in the list.
        self._close_menu()
        self._unmountable = frozenset(unmountable)
        self._stoppable = frozenset(stoppable)

        child = self._rows.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._rows.remove(child)
            child = following

        for device in sorted(devices, key=lambda entry: entry.path):
            self._rows.append(self._row(device))
        for volume in volumes:
            self._rows.append(self._volume_row(volume))

    def close(self) -> None:
        self._close_menu()

    def set_low_space_threshold(self, gib: int) -> None:
        """Change the red threshold; the next refresh repaints the rows."""
        self._low_space_threshold = gib

    def _row(self, device: DeviceEntry) -> Gtk.Button:
        low = is_low_space(device.free, device.total, self._low_space_threshold)
        summary = _summary(device, low=low, threshold_gib=self._low_space_threshold)
        unmountable = self._on_unmount is not None and device.path in self._unmountable
        stoppable = self._on_stop is not None and device.path in self._stoppable
        hints = []
        if unmountable:
            hints.append(_("отмонтировать"))
        if stoppable:
            hints.append(_("безопасно извлечь"))
        if hints:
            summary = [*summary, _("Правый клик — ") + _(" или ").join(hints)]
        row = Gtk.Button()
        row.add_css_class("volna-device-row")
        row.set_halign(Gtk.Align.FILL)
        row.set_tooltip_markup(
            f"<b>{escape(str(device.path))}</b>\n"
            + "\n".join(escape(line) for line in summary)
        )
        row.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
            [
                _("Перейти: %(path)s") % {"path": device.path},
                f"{device.path}. " + " · ".join(summary),
            ],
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
        if low:
            free.add_css_class("is-low")
        content.append(free)

        row.set_child(content)
        row.connect("clicked", self._on_row_clicked, device.path)
        if unmountable or stoppable:
            gesture = Gtk.GestureClick()
            gesture.set_button(3)
            gesture.connect("pressed", self._on_right_click, row, device.path)
            row.add_controller(gesture)

        return row

    def _on_right_click(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
        row: Gtk.Widget,
        path: Path,
    ) -> None:
        del n_press
        # Claim the press: the row button would otherwise open the volume too.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._open_menu(row, path, x, y)

    def _open_menu(
        self, row: Gtk.Widget, path: Path, x: float = 0.0, y: float = 0.0
    ) -> None:
        unmount = self._on_unmount if path in self._unmountable else None
        stop = self._on_stop if path in self._stoppable else None
        if unmount is None and stop is None:
            return

        self._close_menu()
        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)
        dismiss_on_outside_click(popover)
        popover.set_parent(row)
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)

        items = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        items.add_css_class("volna-menu-box")
        if unmount is not None:
            items.append(
                self._menu_item(
                    _("Отмонтировать"),
                    _("Освободить том. Диск останется подключённым."),
                    lambda: unmount(path),
                )
            )
        if stop is not None:
            items.append(
                self._menu_item(
                    _("Безопасно извлечь"),
                    _(
                        "Отмонтировать все тома привода и снять питание. "
                        "После этого диск можно отключить."
                    ),
                    lambda: stop(path),
                )
            )
        popover.set_child(items)
        popover.connect("closed", self._on_menu_closed)

        self._menu = popover
        popover.popup()

    def _menu_item(
        self, text: str, tooltip: str, callback: Callable[[], None]
    ) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        label = Gtk.Label(label=text, xalign=0.0)
        label.add_css_class("volna-menu-label")
        button.set_child(label)
        button.set_tooltip_text(tooltip)
        button.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.DESCRIPTION],
            [text, tooltip],
        )
        button.connect("clicked", lambda _button: self._activate_menu(callback))

        return button

    def _activate_menu(self, callback: Callable[[], None]) -> None:
        self._close_menu()
        callback()

    def _on_menu_closed(self, popover: Gtk.Popover) -> None:
        if popover is self._menu:
            self._menu = None
        if popover.get_parent() is not None:
            popover.unparent()

    def _close_menu(self) -> None:
        popover = self._menu
        if popover is None:
            return

        self._menu = None
        popover.popdown()
        if popover.get_parent() is not None:
            popover.unparent()

    def _volume_row(self, volume: RemovableVolume) -> Gtk.Button:
        """A removable volume with no mount point: no number, it mounts on click."""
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
                _("Смонтировать: %(label)s") % {"label": volume.label},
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

    def _on_row_clicked(self, _row: Gtk.Button, path: Path) -> None:
        self._on_select(path)

    def _on_volume_clicked(self, _row: Gtk.Button, volume_id: str) -> None:
        if self._on_mount is not None:
            self._on_mount(volume_id)
