"""«Масштаб» section: the content size of «Значки» and «Столбцы».

One control, thirteen fixed steps (design/decisions/view/content-zoom-max.md):
50 % to 200 % in 10 % increments, with a tick mark at every step. The table
keeps its standard rows, so the scale stays visible but insensitive there — the
same mode-dependent gate as
«Показывать имена целиком» and previews: the popover must not jump when the
mode changes, and the setting must stay findable.
"""

from __future__ import annotations

import gi

from ...i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from ...display import (  # noqa: E402
    MAX_ZOOM,
    MIN_ZOOM,
    ZOOM_STEPS,
    ViewCapabilities,
    ViewMode,
    ViewSettings,
    snap_zoom,
)
from ...size import px  # noqa: E402
from .base import ChangeCallback, SettingFeature, SettingsSection  # noqa: E402

_TABLE_TOOLTIP = _("Does not apply to the table")


class ZoomSetting(SettingFeature):
    id = "zoom"
    section = SettingsSection.zoom

    def __init__(self, on_change: ChangeCallback) -> None:
        super().__init__(on_change)
        self._scale: Gtk.Scale | None = None
        self._value: Gtk.Label | None = None
        self._updating = False
        self._last_zoom: int | None = None

    def available(self, capabilities: ViewCapabilities) -> bool:
        return bool(capabilities.zoom_modes)

    def widget(self) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=px(8))
        row.add_css_class("volna-zoom-row")

        scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, MIN_ZOOM, MAX_ZOOM, 10
        )
        scale.add_css_class("volna-zoom-scale")
        scale.set_hexpand(True)
        scale.set_draw_value(False)
        scale.set_increments(10, 50)
        # One mark per step: the native scale draws and places them inside its
        # own trough, so they stay aligned with the thumb on any theme
        # (design/decisions/view/content-zoom-max.md).
        for step in ZOOM_STEPS:
            scale.add_mark(step, Gtk.PositionType.BOTTOM, None)
        # The accessible value speaks the same percentages as the visible
        # label.
        scale.set_format_value_func(
            lambda _scale, value: f"{snap_zoom(round(value))} %"
        )
        scale.update_property([Gtk.AccessibleProperty.LABEL], [_("Zoom")])
        scale.connect("value-changed", self._on_value_changed)
        row.append(scale)

        value = Gtk.Label()
        value.add_css_class("volna-zoom-value")
        value.set_xalign(1)
        value.set_size_request(px(48), -1)
        row.append(value)

        self._scale = scale
        self._value = value

        return row

    def sync(self, settings: ViewSettings) -> None:
        if self._scale is None or self._value is None:
            return

        zoom = snap_zoom(settings.zoom)
        self._updating = True
        try:
            self._scale.set_value(zoom)
            self._show_percent(zoom)
        finally:
            self._updating = False

        self._last_zoom = zoom
        in_table = settings.view_mode is ViewMode.DETAILS
        self._scale.set_sensitive(not in_table)
        self._scale.set_tooltip_text(_TABLE_TOOLTIP if in_table else None)

    def _on_value_changed(self, scale: Gtk.Scale) -> None:
        if self._updating:
            return

        zoom = snap_zoom(round(scale.get_value()))
        if scale.get_value() != zoom:
            # The ladder is fixed: snap the thumb as it is dragged, instead of
            # storing a value between two steps.
            self._updating = True
            try:
                scale.set_value(zoom)
            finally:
                self._updating = False

        self._show_percent(zoom)
        if zoom == self._last_zoom:
            return

        self._last_zoom = zoom
        self._emit(zoom=zoom)

    def _show_percent(self, zoom: int) -> None:
        if self._value is not None:
            self._value.set_text(f"{snap_zoom(zoom)} %")
