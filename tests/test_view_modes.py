"""View modes: the registry contract, the panel control and mode switching.

System-level tests drive the real window the way a user does (open the
popover, pick a mode) and assert on rendered names and window state; the
registry/contract checks live in the same module because they need GTK
imported under the private Xvfb (see tests/test_view_panel.py on imports).
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.display import (  # noqa: E402
    DEFAULT_CAPABILITIES,
    MODE_ORDER,
    JsonViewSettingsStore,
    MemoryViewSettingsStore,
    SettingsPaths,
    ViewCapabilities,
    ViewMode,
    ViewSettings,
)


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _pump_until(condition, timeout: float = 5.0) -> bool:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if condition():
            return True
        time.sleep(0.01)
    return False


def _window(
    path: Path,
    *,
    settings: ViewSettings | None = None,
    capabilities: ViewCapabilities = DEFAULT_CAPABILITIES,
    store=None,
):
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    storage = store or MemoryViewSettingsStore()
    if settings is None:
        settings = storage.load().view or ViewSettings()

    return MainWindow(
        snapshot=WindowSnapshot(
            start_path=path,
            view=settings,
            capabilities=capabilities,
        ),
        services=WindowServices(settings_store=storage),
    )


def _close(window: object) -> None:
    window._on_close_request()
    window.destroy()


def _open_panel(window: object) -> object:
    window.present()
    panel = window._view_panel
    panel.open()
    assert _pump_until(lambda: panel.popover.get_visible()), "the popover did not open"
    return panel


def _control(root: object, text: str) -> object:
    """Find a labelled control by its text; only activatable widgets count.

    A preset may carry the same name as a setting («Без группировки» is both),
    and a bare label is not a control.
    """
    for widget in _walk(root):
        if not hasattr(widget, "set_active"):
            continue
        getter = getattr(widget, "get_label", None)
        if getter is not None and getter() == text:
            return widget
    raise AssertionError(f"control {text!r} not found")


def _names(window: object, css_class: str) -> list[str]:
    """Names the user sees: the active tab's visible mode view only."""
    tab = window._active_tab
    root = tab.widget.get_visible_child() or tab.widget
    labels = [label.get_text() for label in _by_class(root, css_class)]
    return [text for text in labels if text]


_MODE_CLASS = {
    ViewMode.DETAILS: "volna-dt-name",
    ViewMode.ICONS: "volna-icons-name",
    ViewMode.COLUMNS: "volna-col-name",
}


def _wait_for_names(window: object, mode: ViewMode, *names: str) -> None:
    css_class = _MODE_CLASS[mode]
    assert _pump_until(lambda: all(n in _names(window, css_class) for n in names)), (
        f"{mode} never showed {names}: {_names(window, css_class)}"
    )


def _make_listing(root: Path) -> None:
    (root / "alpha.txt").write_text("x", encoding="utf-8")
    (root / "beta.txt").write_text("y", encoding="utf-8")


# -- contract (registry, labels, sections) ----------------------------------


def test_labels_and_order_follow_the_mockup() -> None:
    assert MODE_ORDER == (ViewMode.ICONS, ViewMode.COLUMNS, ViewMode.DETAILS)
    assert [mode.label for mode in MODE_ORDER] == ["Значки", "Столбцы", "Подробности"]


def test_registry_has_one_view_per_mode(gtk_display) -> None:
    from volna.views.base import ListingView
    from volna.views.registry import MODE_VIEWS, VIEWS_BY_MODE

    assert set(VIEWS_BY_MODE) == set(ViewMode)
    assert set(MODE_VIEWS) == set(VIEWS_BY_MODE.values())
    assert all(issubclass(view, ListingView) for view in MODE_VIEWS)

    modes = [view.mode for view in MODE_VIEWS]
    assert len(set(modes)) == len(modes), f"duplicate modes: {modes}"
    for mode, view in VIEWS_BY_MODE.items():
        assert view.mode is mode


def test_section_is_one_unnamed_chunk(gtk_display) -> None:
    from volna.views.base import Section

    section = Section(items=())

    assert section.header is None
    assert section.items == ()


def test_listing_item_carries_presentation_data(gtk_display) -> None:
    from volna.views.item import ListingItem

    item = ListingItem("docs", "/home/u/docs", "—", "01.01.2026 00:00", True)

    assert item.name == "docs"
    assert item.icon_name == "folder-filled"
    assert item.icon_label == "Папка"

    file_item = ListingItem(
        "a.txt", "/home/u/a.txt", "1 КиБ", "01.01.2026 00:00", False
    )
    assert file_item.icon_name == "file"
    assert file_item.icon_label == "Файл"

    executable = ListingItem(
        "run.sh", "/home/u/run.sh", "1 КиБ", "01.01.2026 00:00", False, True
    )
    assert executable.icon_name == "file-exec"
    assert executable.icon_label == "Исполняемый файл"

    # «Иконки типов файлов»: the glyph stays the fallback, the type names the
    # painted face and the accessible label (design/decisions/view/file-type-icons.md).
    typed = ListingItem(
        "report.pdf",
        "/home/u/report.pdf",
        "1 КиБ",
        "01.01.2026 00:00",
        False,
        mime="application/pdf",
    )
    assert typed.icon_name == "file"
    assert typed.icon_key == ("application/pdf", False, "file")
    assert "PDF" in typed.icon_label


# -- panel -------------------------------------------------------------------


def test_mode_section_lists_every_available_mode(gtk_display) -> None:
    from volna.view_panel import ViewPanel

    panel = ViewPanel(
        settings=lambda: ViewSettings(),
        update=lambda **_changes: True,
        capabilities=DEFAULT_CAPABILITIES,
    )

    labels = [
        widget.get_label()
        for widget in _walk(panel.popover)
        if widget.has_css_class("volna-radio")
    ]
    assert labels == [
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


def test_mode_section_disappears_with_one_mode(gtk_display) -> None:
    from volna.view_panel import ViewPanel

    capabilities = ViewCapabilities(
        modes=frozenset({ViewMode.DETAILS}),
        grouping=False,
        zoom_modes=frozenset(),
    )
    panel = ViewPanel(
        settings=lambda: ViewSettings(),
        update=lambda **_changes: True,
        capabilities=capabilities,
    )

    titles = [
        label.get_text()
        for label in _walk(panel.popover)
        if label.has_css_class("volna-view-section-title")
    ]
    assert "Режим просмотра" not in titles
    labels = [
        widget.get_label()
        for widget in _walk(panel.popover)
        if widget.has_css_class("volna-radio")
    ]
    assert "Значки" not in labels


# -- system: switching through the real window -------------------------------


def test_each_mode_shows_the_same_listing(gtk_display, tmp_path: Path) -> None:
    _make_listing(tmp_path)
    window = _window(tmp_path)
    try:
        panel = _open_panel(window)
        _wait_for_names(window, ViewMode.DETAILS, "alpha.txt", "beta.txt")

        _control(panel.popover, "Значки").set_active(True)
        _wait_for_names(window, ViewMode.ICONS, "alpha.txt", "beta.txt")

        _control(panel.popover, "Столбцы").set_active(True)
        _wait_for_names(window, ViewMode.COLUMNS, "alpha.txt", "beta.txt")

        _control(panel.popover, "Подробности").set_active(True)
        _wait_for_names(window, ViewMode.DETAILS, "alpha.txt", "beta.txt")
    finally:
        _close(window)


def test_mode_switch_does_not_rescan(gtk_display, tmp_path: Path) -> None:
    _make_listing(tmp_path)
    window = _window(tmp_path)
    try:
        panel = _open_panel(window)
        _wait_for_names(window, ViewMode.DETAILS, "alpha.txt")
        model = window._active_tab.model
        generation = model.generation
        state_before = model.state

        _control(panel.popover, "Значки").set_active(True)
        _pump_until(lambda: False, timeout=0.2)

        assert model.generation == generation
        assert model.state is state_before
        assert window._active_tab.view_mode is ViewMode.ICONS
    finally:
        _close(window)


def test_mode_is_per_tab_and_inherited(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    _make_listing(first)
    _make_listing(second)

    window = _window(first)
    try:
        panel = _open_panel(window)
        _wait_for_names(window, ViewMode.DETAILS, "alpha.txt")
        first_tab = window._active_tab

        _control(panel.popover, "Столбцы").set_active(True)
        _wait_for_names(window, ViewMode.COLUMNS, "alpha.txt")
        assert first_tab.view_mode is ViewMode.COLUMNS

        window._open_tab(second)
        assert window._active_tab is not first_tab
        assert window._active_tab.view_mode is ViewMode.COLUMNS, (
            "a new tab must inherit the active tab's mode"
        )
        _wait_for_names(window, ViewMode.COLUMNS, "alpha.txt")

        # The first tab kept its mode while inactive.
        _control(panel.popover, "Значки").set_active(True)
        _wait_for_names(window, ViewMode.ICONS, "alpha.txt")
        assert first_tab.view_mode is ViewMode.COLUMNS
    finally:
        _close(window)


def test_mode_survives_a_restart(gtk_display, tmp_path: Path) -> None:
    listing = tmp_path / "listing"
    listing.mkdir()
    _make_listing(listing)
    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )

    first = _window(listing, store=JsonViewSettingsStore(paths))
    try:
        panel = _open_panel(first)
        _wait_for_names(first, ViewMode.DETAILS, "alpha.txt")
        _control(panel.popover, "Значки").set_active(True)
        _wait_for_names(first, ViewMode.ICONS, "alpha.txt")
        _close(first)
    finally:
        if first.get_realized():
            first.destroy()

    assert paths.file.exists()
    assert JsonViewSettingsStore(paths).load().view.view_mode is ViewMode.ICONS

    second = _window(listing, store=JsonViewSettingsStore(paths))
    try:
        second.present()
        _wait_for_names(second, ViewMode.ICONS, "alpha.txt")
        assert second._active_tab.view_mode is ViewMode.ICONS
    finally:
        _close(second)


def test_unavailable_modes_are_not_offered(gtk_display, tmp_path: Path) -> None:
    _make_listing(tmp_path)
    capabilities = ViewCapabilities(
        modes=frozenset({ViewMode.DETAILS}),
        grouping=False,
        zoom_modes=frozenset(),
    )
    window = _window(tmp_path, capabilities=capabilities)
    try:
        panel = _open_panel(window)
        _wait_for_names(window, ViewMode.DETAILS, "alpha.txt")

        titles = [
            label.get_text()
            for label in _by_class(panel.popover, "volna-view-section-title")
        ]
        assert "Режим просмотра" not in titles
        # A stored foreign mode is normalized away before the tab sees it.
        assert window._active_tab.view_mode is ViewMode.DETAILS
        assert set(window._active_tab._views) == {ViewMode.DETAILS}
    finally:
        _close(window)


def test_double_click_in_icons_mode_opens_a_folder(gtk_display, tmp_path: Path) -> None:
    from volna.display import Grouping, ViewSettings

    (tmp_path / "child").mkdir()
    _make_listing(tmp_path)

    # The GridView tile positions are this test's subject, so it runs the flat
    # listing: grouping has its own tests (tests/test_icons_grouping.py).
    window = _window(tmp_path, settings=ViewSettings(grouping=Grouping.NONE))
    try:
        panel = _open_panel(window)
        _wait_for_names(window, ViewMode.DETAILS, "child")
        _control(panel.popover, "Значки").set_active(True)
        _wait_for_names(window, ViewMode.ICONS, "child")

        grid = window._active_tab._views[ViewMode.ICONS]._grid
        position = next(
            index
            for index in range(
                window._active_tab._views[ViewMode.ICONS].store.get_n_items()
            )
            if window._active_tab._views[ViewMode.ICONS].store.get_item(index).name
            == "child"
        )
        grid.emit("activate", position)

        assert _pump_until(lambda: window._active_tab.path == tmp_path / "child")
    finally:
        _close(window)


def _columns_view(window: object):
    return window._active_tab._views[ViewMode.COLUMNS]


def test_wheel_pans_columns_horizontally(gtk_display, tmp_path: Path) -> None:
    """Either wheel axis pans the columns along their own (horizontal) axis."""
    from volna.size import px

    _make_listing(tmp_path)
    window = _window(tmp_path)
    try:
        panel = _open_panel(window)
        _wait_for_names(window, ViewMode.DETAILS, "alpha.txt")
        _control(panel.popover, "Столбцы").set_active(True)
        _wait_for_names(window, ViewMode.COLUMNS, "alpha.txt")

        view = _columns_view(window)
        controllers = view._scroller.observe_controllers()
        attached = [
            controllers.get_item(index) for index in range(controllers.get_n_items())
        ]
        assert view._wheel in attached, (
            "the wheel controller must be attached to the columns scroller"
        )
        # Capture phase: the controller must see the wheel before the
        # scrolled window's own handler consumes it.
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        assert view._wheel.get_propagation_phase() is Gtk.PropagationPhase.CAPTURE

        adjustment = view._scroller.get_hadjustment()
        assert adjustment is not None
        vertical = view._scroller.get_vadjustment()
        assert vertical is not None

        # The widget tests run without theme.css, where the columns have no CSS
        # min-width and therefore collapse; the range is pinned here instead, so
        # the assertions describe the wheel mapping, not the stylesheet.
        def pin_range() -> None:
            adjustment.configure(0.0, 0.0, 1000.0, 10.0, 100.0, 100.0)

        # A plain vertical wheel notch ("scrolling down", dy > 0) pans right.
        pin_range()
        assert view._wheel.emit("scroll", 0.0, 1.0) is True
        assert adjustment.get_value() == px(100)

        # Overshooting clamps at the far end, never past it.
        pin_range()
        view._wheel.emit("scroll", 0.0, 20.0)
        assert adjustment.get_value() == 900.0

        # A horizontal (tilt / SHIFT+wheel) delta pans the same way.
        pin_range()
        view._wheel.emit("scroll", 1.0, 0.0)
        assert adjustment.get_value() == px(100)

        # The opposite notch goes back and stops at the left edge.
        pin_range()
        view._wheel.emit("scroll", 0.0, -1.0)
        assert adjustment.get_value() == 0.0

        # Nothing to pan: the event is not consumed (it may bubble up).
        adjustment.configure(0.0, 0.0, 100.0, 10.0, 100.0, 100.0)
        assert view._wheel.emit("scroll", 0.0, 1.0) is False

        # The vertical axis is never scrolled by the wheel in this mode.
        assert vertical.get_value() == 0.0
    finally:
        _close(window)


# -- details: date groups (design/grouping.md D5) ----------------------------


def _details():
    from volna.views.details import DetailsView

    activated: list[object] = []
    return DetailsView(on_activate=activated.append), activated


def _item(name: str):
    from volna.views.item import ListingItem

    return ListingItem(name, f"/tmp/listing/{name}", "1 КиБ", "17.11.2026 10:12", False)


def _rows(view) -> list[object]:
    return [view.store.get_item(index) for index in range(view.store.get_n_items())]


def _labels(root, css_class: str) -> list[str]:
    """Non-empty texts under ``css_class``; the hidden row branch stays empty."""
    texts = []
    for widget in _by_class(root, css_class):
        getter = getattr(widget, "get_text", None)
        if getter is None:
            continue
        text = getter()
        if text:
            texts.append(text)
    return texts


def test_details_grouped_sections_interleave_group_rows(gtk_display) -> None:
    from volna.views.base import Section
    from volna.views.details import GroupRow
    from volna.views.item import ListingItem

    view, _activated = _details()
    alpha, beta, gamma = (
        _item(name) for name in ("alpha.txt", "beta.txt", "gamma.txt")
    )

    view.render(
        (
            Section(items=(alpha, beta), header="Сегодня", stats="2 файлов (2 Б)"),
            Section(items=(gamma,), header="Вчера", stats="1 файлов (1 Б)"),
        )
    )

    rows = _rows(view)
    assert isinstance(rows[0], GroupRow)
    assert (rows[0].label, rows[0].stats) == ("Сегодня", "2 файлов (2 Б)")
    assert [row.name for row in rows[1:3]] == ["alpha.txt", "beta.txt"]
    assert isinstance(rows[3], GroupRow)
    assert (rows[3].label, rows[3].stats) == ("Вчера", "1 файлов (1 Б)")
    assert isinstance(rows[4], ListingItem)
    assert rows[4].name == "gamma.txt"


def test_details_group_row_renders_caption_summary_and_strip(gtk_display) -> None:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.views.base import Section

    view, _activated = _details()
    view.render(
        (
            Section(
                items=(_item("alpha.txt"), _item("beta.txt")),
                header="Сегодня",
                stats="2 файлов (2 Б)",
            ),
        )
    )

    window = Gtk.Window()
    window.set_child(view.widget)
    window.set_default_size(800, 300)
    window.present()
    try:
        assert _pump_until(
            lambda: _labels(view.widget, "volna-group-title") == ["Сегодня"]
        ), "the group caption never appeared"

        assert _labels(view.widget, "volna-group-stats") == ["2 файлов (2 Б)"]
        assert _labels(view.widget, "volna-dt-name") == ["alpha.txt", "beta.txt"]

        stripped = _by_class(view.widget, "volna-dt-group")
        assert len(stripped) == 3, (
            "the strip covers the name cell and both numeric ones"
        )
        numeric = [cell for cell in stripped if cell.has_css_class("volna-dt-num")]
        assert [cell.get_text() for cell in numeric] == ["", ""]
    finally:
        window.destroy()


def test_details_flat_sections_have_no_group_rows(gtk_display) -> None:
    from volna.views.base import Section
    from volna.views.item import ListingItem

    view, _activated = _details()
    view.render((Section(items=(_item("alpha.txt"), _item("beta.txt"))),))

    rows = _rows(view)
    assert all(isinstance(row, ListingItem) for row in rows)
    assert [row.name for row in rows] == ["alpha.txt", "beta.txt"]


def test_details_group_row_activation_is_ignored(gtk_display) -> None:
    from volna.views.base import Section

    view, activated = _details()
    alpha = _item("alpha.txt")
    view.render((Section(items=(alpha,), header="Сегодня"),))

    view._column_view.emit("activate", 0)

    assert activated == [], "a group caption is not an entry"
    view._column_view.emit("activate", 1)
    assert activated == [alpha]


def test_details_switching_to_flat_clears_the_group_strips(gtk_display) -> None:
    """Recycled rows must lose the strip: grouping off leaves no caption behind."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.views.base import Section

    view, _activated = _details()
    view.render(
        (
            Section(
                items=(_item("alpha.txt"), _item("beta.txt")),
                header="Сегодня",
                stats="2 файлов (2 Б)",
            ),
        )
    )

    window = Gtk.Window()
    window.set_child(view.widget)
    window.set_default_size(800, 300)
    window.present()
    try:
        assert _pump_until(
            lambda: _labels(view.widget, "volna-group-title") == ["Сегодня"]
        ), "the group caption never appeared"

        view.render((Section(items=(_item("alpha.txt"), _item("beta.txt"))),))

        assert _pump_until(
            lambda: _labels(view.widget, "volna-dt-name") == ["alpha.txt", "beta.txt"]
        )
        assert _by_class(view.widget, "volna-dt-group") == []
        assert _labels(view.widget, "volna-group-title") == []
        assert _labels(view.widget, "volna-group-stats") == []
    finally:
        window.destroy()
