"""Left panel section «Места»: fixed places plus optional data groups.

A pure renderer for :func:`volna.places.read_places` and the group providers:
the window resolves the registry and hands the panel the visibility state and
the rows of the enabled groups; a click comes back as the row's path, which
the window turns into a navigation of the active tab. Order is fixed: the
places first, then the groups in ``PLACE_GROUPS`` order
(design/decisions/panels/places.md).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk, Pango  # noqa: E402

from .display import PlacesState  # noqa: E402
from .glyph import icon  # noqa: E402
from .naming import location_label  # noqa: E402
from .places import PLACE_GROUPS, Place, PlaceGroup, PlaceRow, VolumePlace  # noqa: E402
from .size import px  # noqa: E402
from .transfer_dnd import DragSession, install_fixed_zone  # noqa: E402


class PlacesPanel:
    """Rows of entry points, filtered by :class:`PlacesState`.

    ``on_select`` receives the path of a place row and the window navigates the
    active tab there; ``on_mount`` receives the id of an attached volume row
    that has no path yet and mounts it. ``groups`` maps a group id to its rows;
    ``None`` means the caller provides no group data, so the panel renders only
    the fixed places.
    """

    def __init__(
        self,
        places: Sequence[Place],
        on_select: Callable[[Path], None],
        *,
        on_mount: Callable[[str], None] | None = None,
    ) -> None:
        self._places = tuple(places)
        self._on_select = on_select
        self._on_mount = on_mount
        self._dnd: DragSession | None = None

        self._rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._rows.add_css_class("volna-places-rows")

        self.widget = Gtk.ScrolledWindow()
        self.widget.add_css_class("volna-places")
        self.widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.widget.set_vexpand(True)
        self.widget.set_child(self._rows)

    def accept_drops(self, session: DragSession) -> None:
        """Let listing drags be dropped on local-directory rows."""
        self._dnd = session
        child = self._rows.get_first_child()
        while child is not None:
            path = getattr(child, "volna_drop_path", None)
            if isinstance(path, Path):
                install_fixed_zone(child, session, path)
            child = child.get_next_sibling()

    def show(
        self,
        state: PlacesState,
        groups: Mapping[str, Sequence[PlaceRow]] | None = None,
    ) -> None:
        """Render the visible places and the enabled groups, or the empty state."""
        self._clear()
        visible = [place for place in self._places if state.is_visible(place.id)]
        for place in visible:
            self._rows.append(self._row(place))

        enabled_groups: list[PlaceGroup] = []
        if groups is not None:
            enabled_groups = [
                group for group in PLACE_GROUPS if state.is_group_enabled(group.id)
            ]
            for group in enabled_groups:
                self._append_group(group, tuple(groups.get(group.id, ())))

        if not visible and not enabled_groups:
            self._append_empty()

    def _clear(self) -> None:
        child = self._rows.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self._rows.remove(child)
            child = following

    def _append_group(self, group: PlaceGroup, group_rows: Sequence[PlaceRow]) -> None:
        header = Gtk.Label(label=group.label)
        header.set_halign(Gtk.Align.START)
        header.add_css_class("volna-places-group")
        self._rows.append(header)

        if group_rows:
            for place in group_rows:
                self._rows.append(self._row(place, grouped=True))
            return

        hint = Gtk.Label(label=group.empty_hint)
        hint.set_halign(Gtk.Align.START)
        hint.set_wrap(True)
        hint.add_css_class("volna-places-hint")
        self._rows.append(hint)

    def _row(self, place: PlaceRow, *, grouped: bool = False) -> Gtk.Button:
        label = self._label(place)
        row = Gtk.Button()
        row.add_css_class("volna-places-row")
        if isinstance(place, VolumePlace):
            row.add_css_class("is-unmounted")
        if grouped:
            # The tests and the stylesheet tell the optional group rows from
            # the fixed places without depending on where the group starts.
            row.add_css_class("volna-places-group-row")
        row.set_halign(Gtk.Align.FILL)
        row.set_tooltip_text(label)
        action = _("Смонтировать") if isinstance(place, VolumePlace) else _("Перейти")
        row.update_property([Gtk.AccessibleProperty.LABEL], [f"{action}: {label}"])

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(6))
        content.set_hexpand(True)
        content.append(icon(place.icon, px(16)))
        name = Gtk.Label(label=place.label, xalign=0.0)
        name.add_css_class("volna-places-name")
        name.set_ellipsize(Pango.EllipsizeMode.END)
        name.set_hexpand(True)
        content.append(name)
        row.set_child(content)
        if isinstance(place, VolumePlace):
            row.connect("clicked", self._on_volume_clicked, place.volume_id)
        else:
            row.connect("clicked", self._on_row_clicked, place.path)
            row.volna_drop_path = place.path
            if self._dnd is not None:
                install_fixed_zone(row, self._dnd, place.path)

        return row

    @staticmethod
    def _label(place: PlaceRow) -> str:
        """Tooltip: the source's summary, or the friendly name plus the path."""
        if place.summary:
            return place.summary
        if isinstance(place, VolumePlace):
            return place.label

        return f"{place.label} — {location_label(place.path)}"

    def _append_empty(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=px(2))
        box.add_css_class("volna-places-empty")

        title = Gtk.Label(label=_("Все места скрыты"))
        title.add_css_class("volna-places-empty-title")
        title.set_halign(Gtk.Align.START)
        box.append(title)

        hint = Gtk.Label(label=_("Включите их в «Настройках»."))
        hint.add_css_class("volna-places-empty-hint")
        hint.set_halign(Gtk.Align.START)
        hint.set_wrap(True)
        box.append(hint)

        self._rows.append(box)

    def _on_row_clicked(self, _row: Gtk.Button, path: Path) -> None:
        self._on_select(path)

    def _on_volume_clicked(self, _row: Gtk.Button, volume_id: str) -> None:
        if self._on_mount is not None:
            self._on_mount(volume_id)
