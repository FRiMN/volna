"""View panel widget tests (Xvfb): trigger, popover contents, sync and updates.

The panel is composed in isolation (a bare :class:`Gtk.Window`), so these tests
do not depend on the real window integration. Native GTK controls are asserted
through their own state (``get_active``), never through pixels.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import re
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

_WINDOW_SIZE = (1200, 700)
_POPOVER_WIDTH_BASE = 320  # design/spec 03 §11; scaled by size.px()


# -- GTK / app imports -------------------------------------------------------
# Importing Gtk before the private Xvfb exists can hang, so every GTK and volna
# import happens inside helpers called from tests (the gtk_display fixture has
# already set DISPLAY by then).


def _gtk():
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    return Gtk


def _glib():
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    return GLib


def _gdk():
    import gi

    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk

    return Gdk


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _texts(root: object, css_class: str) -> list[str]:
    return [widget.get_text() for widget in _by_class(root, css_class)]


def _pump(seconds: float = 0.1) -> None:
    GLib = _glib()
    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


# -- harness -----------------------------------------------------------------


class _Harness:
    """A window hosting one View panel wired to a mutable fake tab snapshot."""

    def __init__(
        self,
        *,
        settings: object | None = None,
        capabilities: object | None = None,
        sync_on_update: bool = False,
        setting_features: object | None = None,
    ) -> None:
        from volna.display import DEFAULT_CAPABILITIES, ViewSettings
        from volna.view_panel import ViewPanel

        self._sync_on_update = sync_on_update
        self.capabilities = (
            capabilities if capabilities is not None else DEFAULT_CAPABILITIES
        )
        self.settings = settings if settings is not None else ViewSettings()
        self.calls: list[dict[str, object]] = []

        self.panel = ViewPanel(
            settings=self._snapshot,
            update=self._update,
            capabilities=self.capabilities,
            setting_features=setting_features,
        )

        Gtk = _gtk()
        self.window = Gtk.Window()
        self.window.set_default_size(*_WINDOW_SIZE)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        row.append(self.panel.trigger())
        self.window.set_child(row)
        self.window.present()
        _pump(0.2)

    # callbacks the panel talks to

    def _snapshot(self) -> object:
        return self.settings

    def _update(self, **changes: object) -> bool:
        self.calls.append(changes)
        self.settings = self.settings.merged(self.capabilities, **changes)
        if self._sync_on_update:
            self.panel.sync()
        return True

    # convenience

    @property
    def trigger(self):
        return self.panel.trigger()

    @property
    def popover(self):
        return self.panel.popover

    def open(self) -> None:
        self.panel.open()
        _pump(0.3)

    def sync(self) -> None:
        self.panel.sync()
        _pump(0.05)

    def close(self) -> None:
        self.panel.close()
        _pump(0.2)

    def widget_by_label(self, css_class: str, label: str):
        for widget in _by_class(self.window, css_class):
            if widget.get_label() == label:
                return widget
        raise AssertionError(f"{css_class} row {label!r} is not rendered")

    @property
    def zoom_scale(self):
        scales = _by_class(self.window, "volna-zoom-scale")
        assert len(scales) == 1, "the «Масштаб» scale is not rendered"
        return scales[0]

    @property
    def zoom_value(self):
        texts = _texts(self.window, "volna-zoom-value")
        assert len(texts) == 1, "the «Масштаб» value is not rendered"
        return [widget for widget in _by_class(self.window, "volna-zoom-value")][0]

    # -- geometry (X11 root coordinates) ------------------------------

    def trigger_root_rect(self) -> tuple[int, int, int, int]:
        """The trigger's box on the screen."""
        return _widget_root_rect(self.window, self.trigger)

    def surface_root_rect(self) -> tuple[int, int, int, int]:
        """The popup surface's box on the screen (it includes the shadow)."""
        native = self.popover.get_native()
        if native is None:
            return (0, 0, 0, 0)
        surface = native.get_surface()
        if surface is None:
            return (0, 0, 0, 0)
        origin = _surface_origin(surface)
        if origin is None:
            return (0, 0, 0, 0)
        return (
            origin[0],
            origin[1],
            self.popover.get_width(),
            self.popover.get_height(),
        )

    def shadow_inset(self) -> int:
        """How far the popup surface reaches beyond the panel's card.

        GTK builds the surface around the card: the drop shadow of the theme
        becomes a transparent margin of the surface.
        """
        surface = self.surface_root_rect()
        return (surface[2] - self.popover.get_size_request()[0]) // 2

    def destroy(self) -> None:
        self.panel.popover.popdown()
        _pump(0.1)
        self.window.destroy()
        _pump(0.05)


# ``project_theme`` (the popup geometry depends on ``theme.css``: GTK builds the
# popup surface around its drop shadow) is the shared fixture from conftest.py.
# It puts the provider on the display for one test and takes it off afterwards:
# a session-scoped copy here leaked the stylesheet into every later test.


@pytest.fixture
def panel(gtk_display, project_theme) -> Iterator[object]:
    created: list[_Harness] = []

    def factory(**kwargs: object) -> _Harness:
        harness = _Harness(**kwargs)
        created.append(harness)
        return harness

    yield factory

    for harness in created:
        harness.destroy()


def _settings(**changes: object):
    from volna.display import ViewSettings

    return ViewSettings(**changes)


def _px(base: int) -> int:
    from volna.size import px

    return px(base)


# -- trigger -----------------------------------------------------------------


def test_trigger_is_the_view_menu_button(panel) -> None:
    Gtk = _gtk()
    harness = panel()

    trigger = harness.trigger
    assert isinstance(trigger, Gtk.MenuButton)
    assert trigger.has_css_class("volna-view-trigger")
    assert trigger.has_css_class("volna-menu-button")
    assert trigger.get_accessible_role() == Gtk.AccessibleRole.BUTTON

    views = _by_class(trigger, "volna-view")
    assert len(views) == 1
    assert _texts(trigger, "volna-view-label") == ["Вид"]
    assert trigger.get_tooltip_text() == "Вид"


def test_trigger_opens_and_closes_the_popover(panel) -> None:
    harness = panel()

    harness.open()
    assert harness.popover.get_visible()
    assert harness.trigger.get_active()

    harness.close()
    assert not harness.popover.get_visible()
    assert not harness.trigger.get_active()

    harness.trigger.set_active(True)
    _pump(0.3)
    assert harness.popover.get_visible()


# -- popover contents --------------------------------------------------------


def test_popover_geometry_contract(panel) -> None:
    Gtk = _gtk()
    harness = panel()

    popover = harness.popover
    assert isinstance(popover, Gtk.Popover)
    assert popover.has_css_class("volna-view-popover")
    assert popover.get_has_arrow() is False
    # The content box is exactly `px(320)`; the popover *surface* adds
    # transparent shadow margins, so the rendered surface is wider.
    assert popover.get_size_request()[0] == _px(_POPOVER_WIDTH_BASE)

    scroller = popover.get_child()
    assert isinstance(scroller, Gtk.ScrolledWindow)
    assert scroller.get_policy().vscrollbar_policy == Gtk.PolicyType.AUTOMATIC
    assert scroller.get_max_content_height() == _px(820)
    assert scroller.get_propagate_natural_height()


def test_popover_has_only_live_sections(panel) -> None:
    harness = panel()

    assert _texts(harness.window, "volna-view-section-title") == [
        "Режим просмотра",
        "Группировка",
        "Сортировка",
        "Параметры",
        "Масштаб",
    ]
    assert [
        widget.get_label() for widget in _by_class(harness.window, "volna-radio")
    ] == [
        "Значки",
        "Столбцы",
        "Подробности",
        "По дате изменения",
        "По размеру",
        "Без группировки",
        "Дата изменения",
        "Размер",
        "Имя",
    ]
    assert [
        widget.get_label() for widget in _by_class(harness.window, "volna-check")
    ] == [
        "Папки отдельной группой",
        "Папки перед файлами",
        "Показывать скрытые файлы",
        "Показывать имена целиком",
        "Показывать превью файлов и папок",
    ]
    assert [
        widget.get_label() for widget in _by_class(harness.window, "volna-seg-btn")
    ] == [
        "По убыванию",
        "По возрастанию",
    ]
    assert _by_class(harness.window, "volna-view-footer") == []

    # Deferred sections must not be rendered at all (no dead controls).
    labels = [
        widget.get_text()
        for widget in _walk(harness.window)
        if hasattr(widget, "get_text")
    ]
    for deferred in ("Пресеты",):
        assert deferred not in labels


def test_zoom_requires_the_capability(panel) -> None:
    from volna.display import ViewCapabilities, ViewMode

    capabilities = ViewCapabilities(
        modes=frozenset({ViewMode.DETAILS}),
        grouping=False,
        zoom_modes=frozenset(),
    )
    harness = panel(capabilities=capabilities)

    assert not _by_class(harness.window, "volna-zoom-scale")
    assert _texts(harness.window, "volna-view-section-title") == [
        "Сортировка",
        "Параметры",
    ]


# -- feature decomposition ---------------------------------------------------


def test_setting_features_are_separate_classes_and_modules(gtk_display) -> None:
    from volna.view_panel.settings import SETTING_FEATURES
    from volna.view_panel.settings.base import SettingFeature, SettingsSection

    assert all(issubclass(feature, SettingFeature) for feature in SETTING_FEATURES)
    ids = [feature.id for feature in SETTING_FEATURES]
    assert len(set(ids)) == len(ids), f"duplicate setting ids: {ids}"
    assert [feature.section for feature in SETTING_FEATURES] == [
        SettingsSection.view_mode,
        SettingsSection.grouping,
        SettingsSection.grouping,
        SettingsSection.sorting,
        SettingsSection.sorting,
        SettingsSection.params,
        SettingsSection.params,
        SettingsSection.params,
        SettingsSection.params,
        SettingsSection.zoom,
    ]
    modules = {feature.__module__ for feature in SETTING_FEATURES}
    assert len(modules) == len(SETTING_FEATURES), "each setting must own its module"


def test_panel_composes_injected_features(panel) -> None:
    from volna.view_panel.controls import checkbox_row
    from volna.view_panel.settings.base import SettingFeature

    class FakeSetting(SettingFeature):
        id = "fake"
        section = "Тест"

        def __init__(self, on_change):
            super().__init__(on_change)
            self._button = None

        def widget(self):
            self._button = checkbox_row("Тестовая настройка")
            self._button.connect(
                "toggled", lambda button: self._emit(show_hidden=button.get_active())
            )
            return self._button

        def sync(self, settings):
            if self._button is not None:
                self._button.set_active(settings.show_hidden)

    harness = panel(setting_features=(FakeSetting,))

    # The injected feature replaces the default registry: the panel is generic.
    assert _texts(harness.window, "volna-view-section-title") == ["Тест"]
    assert [
        widget.get_label() for widget in _by_class(harness.window, "volna-check")
    ] == ["Тестовая настройка"]

    harness.widget_by_label("volna-check", "Тестовая настройка").set_active(True)
    _pump(0.1)

    assert harness.calls == [{"show_hidden": True}]
    assert harness.settings.show_hidden is True


def test_feature_changes_only_touch_view_settings_fields(panel) -> None:
    from dataclasses import fields

    from volna.display import ViewSettings

    harness = panel()
    harness.widget_by_label("volna-radio", "Имя").set_active(True)
    harness.widget_by_label("volna-seg-btn", "По возрастанию").set_active(True)
    harness.widget_by_label("volna-check", "Папки перед файлами").set_active(False)
    harness.widget_by_label("volna-check", "Папки отдельной группой").set_active(True)
    harness.widget_by_label("volna-check", "Показывать скрытые файлы").set_active(True)
    harness.zoom_scale.set_value(150)
    _pump(0.1)

    known = {field.name for field in fields(ViewSettings)}
    emitted = {key for changes in harness.calls for key in changes}
    assert emitted == {
        "sort_key",
        "reverse",
        "folders_first",
        "group_folders",
        "show_hidden",
        "zoom",
    }
    assert emitted <= known, f"features reported unknown fields: {emitted - known}"


# -- sync --------------------------------------------------------------------


def test_sync_reflects_the_active_snapshot(panel) -> None:
    from volna.display import SortKey

    harness = panel()
    harness.settings = _settings(
        sort_key=SortKey.NAME,
        reverse=False,
        folders_first=False,
        show_hidden=True,
        zoom=200,
    )
    harness.sync()

    assert harness.widget_by_label("volna-radio", "Имя").get_active()
    assert harness.widget_by_label("volna-seg-btn", "По возрастанию").get_active()
    assert not harness.widget_by_label(
        "volna-check", "Папки перед файлами"
    ).get_active()
    assert harness.widget_by_label(
        "volna-check", "Показывать скрытые файлы"
    ).get_active()
    assert harness.zoom_scale.get_value() == 200
    assert harness.zoom_value.get_text() == "200 %"
    assert not harness.widget_by_label("volna-radio", "Дата изменения").get_active()


def test_sync_does_not_report_changes_back(panel) -> None:
    from volna.display import SortKey

    harness = panel()
    harness.settings = _settings(sort_key=SortKey.SIZE, show_hidden=True)
    harness.sync()

    assert harness.calls == []


def test_open_resynchronizes_the_controls(panel) -> None:
    from volna.display import SortKey

    harness = panel()
    harness.settings = _settings(sort_key=SortKey.NAME, reverse=False)
    harness.open()

    assert harness.widget_by_label("volna-radio", "Имя").get_active()
    assert harness.widget_by_label("volna-seg-btn", "По возрастанию").get_active()


# -- user input --------------------------------------------------------------


def test_sort_key_change_calls_update(panel) -> None:
    from volna.display import SortKey

    harness = panel()
    harness.widget_by_label("volna-radio", "Имя").set_active(True)
    _pump(0.1)

    assert harness.calls == [{"sort_key": SortKey.NAME}]
    assert harness.settings.sort_key == SortKey.NAME


def test_direction_change_calls_update(panel) -> None:
    harness = panel()
    harness.widget_by_label("volna-seg-btn", "По возрастанию").set_active(True)
    _pump(0.1)

    assert harness.calls == [{"reverse": False}]
    assert harness.settings.reverse is False


def test_folders_first_change_calls_update(panel) -> None:
    harness = panel()
    assert harness.widget_by_label("volna-check", "Папки перед файлами").get_active()

    harness.widget_by_label("volna-check", "Папки перед файлами").set_active(False)
    _pump(0.1)

    assert harness.calls == [{"folders_first": False}]
    assert harness.settings.folders_first is False


def test_group_folders_change_calls_update(panel) -> None:
    harness = panel()
    button = harness.widget_by_label("volna-check", "Папки отдельной группой")
    assert not button.get_active()

    button.set_active(True)
    _pump(0.1)

    assert harness.calls == [{"group_folders": True}]
    assert harness.settings.group_folders is True


def test_group_folders_sync_reflects_the_snapshot(panel) -> None:
    harness = panel()
    harness.settings = _settings(group_folders=True)
    harness.sync()

    button = harness.widget_by_label("volna-check", "Папки отдельной группой")
    assert button.get_active()
    assert harness.calls == []


def test_group_folders_is_disabled_without_grouping_preserving_its_value(panel) -> None:
    from volna.display import Grouping

    harness = panel(settings=_settings(grouping=Grouping.NONE, group_folders=True))
    button = harness.widget_by_label("volna-check", "Папки отдельной группой")

    assert not button.get_sensitive()
    assert button.get_tooltip_text() == "Не применяется без группировки"
    assert button.get_active()
    assert harness.calls == []


def test_group_folders_is_enabled_for_both_grouping_criteria(panel) -> None:
    from volna.display import Grouping

    for grouping in (Grouping.DATE, Grouping.SIZE):
        harness = panel(settings=_settings(grouping=grouping))
        button = harness.widget_by_label("volna-check", "Папки отдельной группой")

        assert button.get_sensitive(), grouping
        assert button.get_tooltip_text() != "Не применяется без группировки"


def test_folders_first_is_disabled_when_folders_are_a_separate_group(
    panel,
) -> None:
    from volna.display import Grouping

    harness = panel(
        settings=_settings(
            grouping=Grouping.SIZE, group_folders=True, folders_first=False
        )
    )
    button = harness.widget_by_label("volna-check", "Папки перед файлами")

    assert not button.get_sensitive()
    assert button.get_tooltip_text() == "Папки уже в отдельной группе"
    assert not button.get_active()
    assert harness.calls == []


def test_folders_first_returns_when_folders_stop_being_a_separate_group(
    panel,
) -> None:
    from volna.display import Grouping

    harness = panel(
        settings=_settings(
            grouping=Grouping.SIZE, group_folders=True, folders_first=False
        )
    )

    harness.widget_by_label("volna-check", "Папки отдельной группой").set_active(False)
    _pump(0.1)

    button = harness.widget_by_label("volna-check", "Папки перед файлами")
    assert button.get_sensitive()
    assert button.get_tooltip_text() is None
    assert not button.get_active()
    assert harness.calls == [{"group_folders": False}]


def test_switching_grouping_preserves_the_folder_flags(panel) -> None:
    from volna.display import Grouping

    harness = panel(
        settings=_settings(
            grouping=Grouping.DATE, group_folders=True, folders_first=False
        )
    )
    group_folders = harness.widget_by_label("volna-check", "Папки отдельной группой")
    folders_first = harness.widget_by_label("volna-check", "Папки перед файлами")
    assert group_folders.get_sensitive()
    assert not folders_first.get_sensitive()

    harness.widget_by_label("volna-radio", "Без группировки").set_active(True)
    _pump(0.1)

    assert harness.calls == [{"grouping": Grouping.NONE}]
    assert harness.settings.group_folders is True
    assert harness.settings.folders_first is False
    assert not group_folders.get_sensitive()
    assert group_folders.get_active()
    assert folders_first.get_sensitive()
    assert not folders_first.get_active()

    harness.widget_by_label("volna-radio", "По размеру").set_active(True)
    _pump(0.1)

    assert harness.calls == [
        {"grouping": Grouping.NONE},
        {"grouping": Grouping.SIZE},
    ]
    assert harness.settings.group_folders is True
    assert harness.settings.folders_first is False
    assert group_folders.get_sensitive()
    assert group_folders.get_active()
    assert not folders_first.get_sensitive()
    assert not folders_first.get_active()


def test_checkbox_changes_call_update(panel) -> None:
    harness = panel()

    harness.widget_by_label("volna-check", "Показывать скрытые файлы").set_active(True)
    _pump(0.1)
    harness.zoom_scale.set_value(150)
    _pump(0.1)

    assert harness.calls == [{"show_hidden": True}, {"zoom": 150}]
    assert harness.settings.show_hidden is True
    assert harness.settings.zoom == 150


def test_zoom_slider_spans_fifty_to_two_hundred_percent(panel) -> None:
    harness = panel()
    adjustment = harness.zoom_scale.get_adjustment()

    assert adjustment.get_lower() == 50
    assert adjustment.get_upper() == 200
    assert adjustment.get_step_increment() == 10


def test_zoom_slider_marks_every_step(panel, monkeypatch) -> None:
    from gi.repository import Gtk

    from volna.display import ZOOM_STEPS

    marks: list[tuple[int, object, object]] = []
    original = Gtk.Scale.add_mark

    def record(self, value, position, markup):
        marks.append((value, position, markup))
        return original(self, value, position, markup)

    monkeypatch.setattr(Gtk.Scale, "add_mark", record)
    panel()

    assert [value for value, _position, _markup in marks] == list(ZOOM_STEPS)
    assert all(position is Gtk.PositionType.BOTTOM for _v, position, _m in marks)


def test_zoom_slider_snaps_to_the_fixed_steps(panel) -> None:
    from volna.display import ViewMode

    harness = panel(settings=_settings(view_mode=ViewMode.COLUMNS))
    assert harness.zoom_value.get_text() == "100 %"

    harness.zoom_scale.set_value(137)
    _pump(0.1)

    assert harness.zoom_scale.get_value() == 140
    assert harness.zoom_value.get_text() == "140 %"
    assert harness.calls == [{"zoom": 140}]


def test_zoom_is_disabled_in_the_details_table(panel) -> None:
    harness = panel()

    assert not harness.zoom_scale.get_sensitive()
    assert harness.zoom_scale.get_tooltip_text() == "Не применяется к таблице"

    harness.widget_by_label("volna-radio", "Значки").set_active(True)
    _pump(0.1)

    assert harness.zoom_scale.get_sensitive()
    assert harness.zoom_scale.get_tooltip_text() is None


def test_show_full_names_is_disabled_in_the_details_table(panel) -> None:
    harness = panel()

    button = harness.widget_by_label("volna-check", "Показывать имена целиком")
    assert not button.get_sensitive()
    assert button.get_tooltip_text() == "Не применяется к таблице"


def test_show_full_names_is_enabled_outside_the_details_table(panel) -> None:
    from volna.display import ViewMode

    for mode in (ViewMode.COLUMNS, ViewMode.ICONS):
        harness = panel(settings=_settings(view_mode=mode))
        button = harness.widget_by_label("volna-check", "Показывать имена целиком")

        assert button.get_sensitive(), mode
        assert button.get_tooltip_text() is None, mode


def test_show_full_names_follows_the_view_mode(panel) -> None:
    harness = panel()
    button = harness.widget_by_label("volna-check", "Показывать имена целиком")
    assert not button.get_sensitive()

    harness.widget_by_label("volna-radio", "Столбцы").set_active(True)
    _pump(0.1)
    assert button.get_sensitive()
    assert button.get_tooltip_text() is None

    harness.widget_by_label("volna-radio", "Подробности").set_active(True)
    _pump(0.1)
    assert not button.get_sensitive()


def test_show_full_names_change_calls_update(panel) -> None:
    from volna.display import ViewMode

    harness = panel(settings=_settings(view_mode=ViewMode.ICONS))

    harness.widget_by_label("volna-check", "Показывать имена целиком").set_active(True)
    _pump(0.1)

    assert harness.calls == [{"show_full_names": True}]
    assert harness.settings.show_full_names is True


def test_show_full_names_sync_reflects_the_snapshot(panel) -> None:
    from volna.display import ViewMode

    harness = panel(settings=_settings(view_mode=ViewMode.ICONS))
    harness.settings = _settings(view_mode=ViewMode.ICONS, show_full_names=True)
    harness.sync()

    button = harness.widget_by_label("volna-check", "Показывать имена целиком")
    assert button.get_active()
    assert harness.calls == []


def test_thumbnails_are_disabled_in_the_details_table(panel) -> None:
    harness = panel()

    button = harness.widget_by_label("volna-check", "Показывать превью файлов и папок")
    assert not button.get_sensitive()
    assert button.get_tooltip_text() == "Не применяется к таблице"


def test_thumbnails_are_enabled_outside_the_details_table(panel) -> None:
    from volna.display import ViewMode

    for mode in (ViewMode.COLUMNS, ViewMode.ICONS):
        harness = panel(settings=_settings(view_mode=mode))
        button = harness.widget_by_label(
            "volna-check", "Показывать превью файлов и папок"
        )

        assert button.get_sensitive(), mode
        assert button.get_tooltip_text() is None, mode


def test_thumbnails_change_calls_update(panel) -> None:
    from volna.display import ViewMode

    harness = panel(settings=_settings(view_mode=ViewMode.ICONS))

    harness.widget_by_label(
        "volna-check", "Показывать превью файлов и папок"
    ).set_active(False)
    _pump(0.1)

    assert harness.calls == [{"show_thumbnails": False}]
    assert harness.settings.show_thumbnails is False


def test_thumbnails_sync_reflects_the_snapshot(panel) -> None:
    from volna.display import ViewMode

    harness = panel(settings=_settings(view_mode=ViewMode.ICONS))
    harness.settings = _settings(view_mode=ViewMode.ICONS, show_thumbnails=False)
    harness.sync()

    button = harness.widget_by_label("volna-check", "Показывать превью файлов и папок")
    assert not button.get_active()
    assert harness.calls == []


def test_update_that_syncs_does_not_recurse(panel) -> None:
    harness = panel(sync_on_update=True)

    harness.widget_by_label("volna-radio", "Размер").set_active(True)
    _pump(0.1)

    assert len(harness.calls) == 1


def test_toggling_the_active_radio_off_reports_nothing(panel) -> None:
    harness = panel()
    current = harness.widget_by_label("volna-radio", "Дата изменения")
    assert current.get_active()

    # A grouped CheckButton cannot be unchecked by a user click, but the
    # handler must stay silent if it happens programmatically.
    current.set_active(False)
    _pump(0.1)

    assert harness.calls == []


# -- geometry ----------------------------------------------------------------


def test_popover_is_left_aligned_with_the_trigger(panel) -> None:
    """The panel starts at the trigger's left edge and hangs 4 px below it."""
    harness = panel()
    harness.open()

    # The layout is part of the popup geometry and never changes while the
    # panel is open: GTK centres the popup on its anchor otherwise.
    assert harness.popover.get_halign() == _gtk().Align.START
    offset = harness.popover.get_offset()
    assert offset.x_offset == 0
    assert offset.y_offset == 4

    trigger = harness.trigger_root_rect()
    surface = harness.surface_root_rect()
    card_left = surface[0] + harness.shadow_inset()
    assert abs(card_left - trigger[0]) <= 1, "the card must start at the trigger"


def test_the_popover_surface_does_not_cover_the_trigger(panel) -> None:
    """The popup surface must not reach the trigger.

    GTK builds the popup surface around the panel's drop shadow: the shadow
    margin becomes part of the surface and swallows the clicks aimed at the
    trigger, so the panel eats every second click (the user has to click twice
    to open it again). The surface therefore has to start at the trigger's
    bottom edge, and the panel may not hang lower than its 4 px gap.
    """
    harness = panel()
    harness.open()

    trigger = harness.trigger_root_rect()
    surface = harness.surface_root_rect()
    bottom = trigger[1] + trigger[3]
    assert bottom <= surface[1] <= bottom + 4, (
        f"the popup surface does not fit between the trigger and the gap: "
        f"{surface} vs {trigger}"
    )


def test_the_panel_is_not_moved_after_it_is_shown(panel) -> None:
    """The panel appears where it stays: no re-positioning after the show.

    A geometry change while the popover is open makes GTK present the popup
    again, and the panel jumps under the cursor (a visible flicker).
    """
    harness = panel()
    shown_at: list[tuple[int, int]] = []

    def on_show(*_args: object) -> None:
        shown_at.append(harness.surface_root_rect()[:2])

    harness.popover.connect("show", on_show)
    harness.open()

    assert shown_at, "the popover was not shown"
    assert harness.surface_root_rect()[:2] == shown_at[0]


def test_tooltip_is_dropped_while_the_popover_is_open(panel) -> None:
    harness = panel()

    harness.open()
    assert harness.trigger.get_tooltip_text() is None

    harness.close()
    assert harness.trigger.get_tooltip_text() == "Вид"


def test_the_trigger_state_follows_the_panel(panel) -> None:
    """`active` describes the panel, not the other way round."""
    harness = panel()

    harness.open()
    assert harness.trigger.get_active()

    harness.close()
    assert not harness.trigger.get_active()
    assert not harness.popover.get_visible()


# -- keyboard ----------------------------------------------------------------

_X11_LIBRARIES = None


def _x11_libraries():
    global _X11_LIBRARIES

    if _X11_LIBRARIES is not None:
        return _X11_LIBRARIES

    x11_path = ctypes.util.find_library("X11")
    xtst_path = ctypes.util.find_library("Xtst")
    if x11_path is None or xtst_path is None:
        pytest.skip("libX11/libXtst are not installed")

    x11 = ctypes.CDLL(x11_path)
    xtst = ctypes.CDLL(xtst_path)

    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XStringToKeysym.restype = ctypes.c_ulong
    x11.XStringToKeysym.argtypes = [ctypes.c_char_p]
    x11.XKeysymToKeycode.restype = ctypes.c_ubyte
    x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XTranslateCoordinates.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
    ]
    xtst.XTestFakeKeyEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_ulong,
    ]

    _X11_LIBRARIES = (x11, xtst)
    return _X11_LIBRARIES


def _surface_origin(surface) -> tuple[int, int] | None:
    """The origin of a GdkSurface in X11 root coordinates."""
    import gi

    gi.require_version("GdkX11", "4.0")
    from gi.repository import GdkX11

    x11, _ = _x11_libraries()
    display = x11.XOpenDisplay(None)
    if not display:
        pytest.skip("cannot open the X display")

    try:
        xid = GdkX11.X11Surface.get_xid(surface)
        ox, oy, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        ok = x11.XTranslateCoordinates(
            display,
            xid,
            x11.XDefaultRootWindow(display),
            0,
            0,
            ctypes.byref(ox),
            ctypes.byref(oy),
            ctypes.byref(child),
        )
        return (ox.value, oy.value) if ok else None
    finally:
        x11.XCloseDisplay(display)


def _widget_root_rect(window, widget) -> tuple[int, int, int, int]:
    """The widget's box in X11 root coordinates."""
    native = window.get_native()
    surface = native.get_surface() if native is not None else None
    origin = _surface_origin(surface) if surface is not None else None
    if origin is None:
        pytest.skip("cannot locate the window on the X display")

    ok, bounds = widget.compute_bounds(window)
    if not ok:
        pytest.skip("the widget has no bounds yet")

    shift_x, shift_y = native.get_surface_transform()
    return (
        origin[0] + int(shift_x + bounds.get_x()),
        origin[1] + int(shift_y + bounds.get_y()),
        int(bounds.get_width()),
        int(bounds.get_height()),
    )


def _fake_key(name: str) -> None:
    x11, xtst = _x11_libraries()
    display = x11.XOpenDisplay(None)
    if not display:
        pytest.skip("cannot open the X display")

    try:
        keysym = x11.XStringToKeysym(name.encode())
        keycode = x11.XKeysymToKeycode(display, keysym)
        xtst.XTestFakeKeyEvent(display, keycode, True, 0)
        xtst.XTestFakeKeyEvent(display, keycode, False, 0)
        x11.XFlush(display)
    finally:
        x11.XCloseDisplay(display)
    _pump(0.3)


def test_escape_closes_the_popover(panel) -> None:
    harness = panel()
    harness.open()
    assert harness.popover.get_visible()

    _fake_key("Escape")

    assert not harness.popover.get_visible()
    assert not harness.trigger.get_active()


# -- theme contract ----------------------------------------------------------


def _theme_css_path() -> Path:
    return Path(__file__).resolve().parents[1] / "src" / "volna" / "theme.css"


def test_theme_stylesheet_parses() -> None:
    """theme.css must load without GTK parser errors (catches invalid selectors)."""
    Gtk = _gtk()
    errors: list[str] = []
    provider = Gtk.CssProvider()
    provider.connect(
        "parsing-error",
        lambda _provider, _section, error: errors.append(str(error)),
    )
    css = _theme_css_path().read_text(encoding="utf-8")
    try:
        provider.load_from_string(css)  # GTK >= 4.12
    except AttributeError:
        provider.load_from_data(css.encode())

    assert errors == []


def test_theme_is_a_single_em_grid() -> None:
    """One compact grid in em: the root font size is the only size knob.

    ``size.py`` resolves the desktop scale into a root font (14 px at 100 %,
    17.5 px at 125 %); every metric has to be relative to it, or a second
    hardcoded preset sneaks back in.
    """
    css = _theme_css_path().read_text(encoding="utf-8")

    assert ".volna-size-wide" not in css
    root = re.search(r"(?ms)^\.volna-window\s*\{(.*?)^\}", css)
    assert root is not None
    assert "font-size" not in root.group(1), "the root size comes from size.py"
    assert "font-family" not in root.group(1), "the UI font comes from the system"

    sizes = re.findall(r"font-size:\s*([^;]+);", css)
    assert sizes
    for value in sizes:
        assert value.strip().endswith(("em", "%", "inherit")), value


def test_a_radio_row_is_the_design_row_height(gtk_display, project_theme) -> None:
    """Rows are 26 px tall with body text (tokens.json viewRow, design 04 §2).

    Both numbers live in em of the row's own font size, so the row's font must
    be the body size: a smaller label shrank the row to 16 px as well.
    """
    from volna import size

    Gtk = _gtk()
    root = Gtk.CssProvider()
    root.load_from_string(size.root_font_css())
    display = _gdk().Display.get_default()
    Gtk.StyleContext.add_provider_for_display(
        display, root, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )

    try:
        harness = _Harness()
        try:
            harness.open()
            rows = _by_class(harness.popover, "volna-radio")
            assert rows
            assert {row.get_height() for row in rows} == {_px(26)}
        finally:
            harness.destroy()
    finally:
        Gtk.StyleContext.remove_provider_for_display(display, root)


def test_statusbar_uses_one_ui_font_for_all_text() -> None:
    """Status text, free space, separator and device share the UI font."""
    css = _theme_css_path().read_text(encoding="utf-8")

    status_rules = re.findall(
        r"(?ms)^\.volna-status(?:bar|-item|-sep)?\s*\{(.*?)^\}", css
    )
    assert status_rules
    assert all("font-family" not in rule for rule in status_rules)
    assert ".volna-status-item.volna-mono" not in css


def test_theme_stylesheet_has_a_view_panel_block() -> None:
    """theme.css is shipped as package data; guard the CSS contract classes."""
    css = _theme_css_path().read_text(encoding="utf-8")
    for selector in (
        ".volna-view-trigger",
        "popover.volna-view-popover > contents",
        ".volna-view-section",
        ".volna-radio > radio",
        ".volna-check > check",
        ".volna-seg button.toggle",
        ".volna-zoom-scale",
        ".volna-zoom-scale > marks indicator",
    ):
        assert selector in css


# -- effective colours (issue #3) --------------------------------------------

# The card of the «Вид» panel, as the stylesheet spells it (#2b2d30).
_PANEL_COLOUR = (0x2B, 0x2D, 0x30)


def _hex(colour: tuple[int, int, int]) -> str:
    return f"#{colour[0]:02x}{colour[1]:02x}{colour[2]:02x}"


def test_the_panel_card_is_not_repainted_with_the_canvas_colour(
    panel, x11_pixels
) -> None:
    """The «Вид» panel is a card of the panel colour (issue #3).

    The panel scrolls its content, but it is not the listing: its scrolled
    window stays transparent, so the card shows through it. The check reads
    the pixels of the presented popover, so it sees the whole cascade and not
    one line of the stylesheet.

    The card is the dominant colour of the popover, not the only one: the
    segmented control is a deliberate dark inset of the panel.
    """
    harness = panel()
    harness.open()
    _pump(0.5)

    native = harness.popover.get_native()
    surface = native.get_surface() if native is not None else None
    if surface is None:
        pytest.fail("the presented popover has no surface to read")

    colours = x11_pixels(surface)
    dominant = colours.most_common(1)[0][0]

    assert dominant == _PANEL_COLOUR, (
        f"the panel is painted {_hex(dominant)}, not {_hex(_PANEL_COLOUR)}; "
        f"the colours on the popover are {[_hex(c) for c, _ in colours.most_common(3)]}"
    )


def test_the_canvas_colour_is_scoped_to_the_listing() -> None:
    """A stylesheet lint: no bare ``scrolledwindow`` rule (issue #3).

    The listing canvas belongs to the listing. A rule that names the element
    alone paints every scrolled window in the app — the scrolled window of the
    «Вид» panel included, which repainted the panel with the canvas colour.
    The behaviour is checked by the pixel test above; this one keeps the
    stylesheet from growing the rule again.
    """
    css = _theme_css_path().read_text(encoding="utf-8")

    assert not re.search(r"(?m)^\s*scrolledwindow\s*(,|\{)", css), (
        "a bare `scrolledwindow` rule paints every scrolled window in the app"
    )
    assert ".volna-editor scrolledwindow" in css


def test_the_zoom_slider_layout_reports_no_negative_sizes(panel) -> None:
    """GTK derived a -2 px minimum for the highlight without a size of its own."""
    GLib = _glib()
    messages: list[str] = []

    def on_log(_domain: str, _level: int, message: str, _data: object) -> None:
        messages.append(message)

    handler = GLib.log_set_handler(
        "Gtk",
        GLib.LogLevelFlags.LEVEL_WARNING | GLib.LogLevelFlags.LEVEL_CRITICAL,
        on_log,
        None,
    )
    try:
        harness = panel()
        harness.open()
        _pump(0.2)
    finally:
        GLib.log_remove_handler("Gtk", handler)

    assert not [message for message in messages if "reported min" in message], messages
