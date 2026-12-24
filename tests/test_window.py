"""Window behavior: tab lifecycle, the main menu and the visible panes.

The window needs a display, so the module runs under a private Xvfb and skips
when Xvfb or GTK4 is unavailable.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.display import (  # noqa: E402
    DEFAULT_FILE_ICONS,
    DEFAULT_FOLDER_ICONS,
    DEFAULT_THEME,
    LOW_SPACE_THRESHOLDS,
    THEMES,
    THEMES_BY_ID,
    FileIcons,
    FolderIcons,
    LowSpaceThreshold,
    PlacesState,
)
from volna.i18n import _  # noqa: E402
from volna.places import Place  # noqa: E402
from volna.size import px  # noqa: E402


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _path_label(window: object) -> str:
    labels = _by_class(window, "volna-path-label")
    assert len(labels) == 1
    return labels[0].get_text()


def _tabs(window: object) -> list[object]:
    return _by_class(window, "volna-tab")


def _details_view(window: object):
    """The details-mode view of the active tab (the dispatcher owns all modes)."""
    from volna.display import ViewMode

    return window._active_tab._views[ViewMode.DETAILS]


def _active_tabs(window: object) -> list[object]:
    return [tab for tab in _tabs(window) if tab.has_css_class("is-active")]


def _close_buttons(window: object) -> list[object]:
    return _by_class(window, "volna-tab-close")


def _history_rows(window: object) -> list[object]:
    return _by_class(window, "volna-history-row")


def _history_names(window: object) -> list[str]:
    return [label.get_text() for label in _by_class(window, "volna-history-name")]


def _bookmark_rows(window: object) -> list[object]:
    return _by_class(window, "volna-bookmark-row")


def _bookmark_names(window: object) -> list[str]:
    return [label.get_text() for label in _by_class(window, "volna-bookmark-name")]


def _device_rows(window: object) -> list[object]:
    return _by_class(window, "volna-device-row")


def _device_names(window: object) -> list[str]:
    return [label.get_text() for label in _by_class(window, "volna-device-name")]


def _unmounted_device_rows(window: object) -> list[object]:
    return [
        row
        for row in _by_class(window, "volna-device-row")
        if row.has_css_class("is-unmounted")
    ]


def _place_row_named(window: object, name: str):
    for row in _place_group_rows(window):
        labels = _by_class(row, "volna-places-name")
        if labels and labels[0].get_text() == name:
            return row
    raise AssertionError(f"no «Места» group row named {name!r}")


def _patch_unmount(monkeypatch, mounted=()) -> list[tuple[object, ...]]:
    """Record unmounts instead of calling udisks from a widget test."""
    import volna.volume_actions as volume_module

    calls: list[tuple[object, ...]] = []

    def find(path: Path):
        return next((volume for volume in mounted if volume.path == path), None)

    def unmount(
        volume_id: str,
        operation: object,
        on_done: object,
        *,
        cancellable: object = None,
    ) -> None:
        calls.append((volume_id, operation, on_done, cancellable))

    monkeypatch.setattr(volume_module, "find_mounted_volume", find)
    monkeypatch.setattr(volume_module, "unmount_volume", unmount)
    return calls


def _patch_mount(monkeypatch, volumes=()) -> list[tuple[object, ...]]:
    """Record volume mounts instead of calling udisks from a widget test."""
    import volna.volume_actions as volume_module

    calls: list[tuple[object, ...]] = []

    def find(volume_id: str):
        return next((volume for volume in volumes if volume.id == volume_id), None)

    def mount(
        volume_id: str,
        operation: object,
        on_done: object,
        *,
        cancellable: object = None,
    ) -> None:
        calls.append((volume_id, operation, on_done, cancellable))

    monkeypatch.setattr(volume_module, "find_volume", find)
    monkeypatch.setattr(volume_module, "mount_volume", mount)
    return calls


def _places_rows(window: object) -> list[object]:
    """The fixed place rows; the optional groups have their own class."""
    return [
        row
        for row in _by_class(window, "volna-places-row")
        if not row.has_css_class("volna-places-group-row")
    ]


def _places_names(window: object) -> list[str]:
    return [label.get_text() for label in _place_names(_places_rows(window))]


def _place_group_rows(window: object) -> list[object]:
    return _by_class(window, "volna-places-group-row")


def _place_group_names(window: object) -> list[str]:
    return [label.get_text() for label in _place_names(_place_group_rows(window))]


def _place_group_titles(window: object) -> list[str]:
    return [label.get_text() for label in _by_class(window, "volna-places-group")]


def _place_names(rows: list[object]) -> list[object]:
    return [label for row in rows for label in _by_class(row, "volna-places-name")]


def _fake_places(tmp_path: Path) -> tuple[Place, ...]:
    documents = tmp_path / "docs"
    documents.mkdir(exist_ok=True)
    return (
        Place("home", "Домашняя папка", tmp_path, "home"),
        Place("documents", "docs", documents, "folder"),
    )


def _network_rows(window: object) -> list[object]:
    return _by_class(window, "volna-network-row")


def _network_names(window: object) -> list[str]:
    return [label.get_text() for label in _by_class(window, "volna-network-name")]


def _menu_item(window: object, action: str):
    for item in _by_class(window, "volna-menu-item"):
        if item.get_action_name() == action:
            return item
    raise AssertionError(f"menu item for action {action!r} not found")


def _main_window(
    path: Path,
    *,
    launcher=None,
    panels=None,
    trash_uri=None,
    restorer=None,
    emptier=None,
    deleter=None,
    renamer=None,
    trash_probe=None,
    journal=None,
    startup_issues=(),
    settings_store=None,
    theme=None,
    file_icons=DEFAULT_FILE_ICONS,
    folder_icons=DEFAULT_FOLDER_ICONS,
    folder_size_enabled=False,
    folder_size_depth=None,
    theme_manager=None,
    bookmark_store=None,
    places=None,
    places_state=None,
    watch_factory=None,
    settings=None,
    language=None,
):
    from volna.display import (
        DEFAULT_FOLDER_SIZE_DEPTH,
        DEFAULT_INTERFACE_LANGUAGE,
        MemoryViewSettingsStore,
        PanelState,
        ViewSettings,
    )
    from volna.launch import LaunchKind, LaunchResult
    from volna.trash import TRASH_URI
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    def opened(_path, _directory):
        return LaunchResult(LaunchKind.OPENED)

    return MainWindow(
        snapshot=WindowSnapshot(
            start_path=path,
            view=settings or ViewSettings(),
            panels=panels or PanelState(),
            theme=DEFAULT_THEME if theme is None else theme,
            file_icons=file_icons,
            folder_icons=folder_icons,
            folder_size_enabled=folder_size_enabled,
            folder_size_depth=(
                folder_size_depth
                if folder_size_depth is not None
                else DEFAULT_FOLDER_SIZE_DEPTH
            ),
            language=(DEFAULT_INTERFACE_LANGUAGE if language is None else language),
            issues=tuple(startup_issues),
            places=places,
            places_state=places_state or PlacesState(),
        ),
        services=WindowServices(
            settings_store=settings_store or MemoryViewSettingsStore(),
            # Never call the desktop from a widget test: only opener tests may.
            launcher=launcher or opened,
            journal=journal,
            bookmark_store=bookmark_store,
            theme_manager=theme_manager,
            restorer=restorer,
            emptier=emptier,
            deleter=deleter,
            renamer=renamer,
            trash_probe=trash_probe,
            trash_uri=TRASH_URI if trash_uri is None else trash_uri,
            watch_factory=watch_factory,
        ),
    )


def _close(window: object) -> None:
    if getattr(window, "_settings_window", None) is not None:
        window._settings_window.close()
    window._on_close_request()
    window.destroy()


class _FakeMountMonitor:
    """The mount-table monitor the window subscribes to, fired by the test."""

    def __init__(self) -> None:
        self.handlers: dict[int, object] = {}
        self.disconnected: list[int] = []
        self._next = 0

    def connect(self, _signal: str, handler: object) -> int:
        self._next += 1
        self.handlers[self._next] = handler
        return self._next

    def disconnect(self, handler_id: int) -> None:
        self.disconnected.append(handler_id)
        self.handlers.pop(handler_id, None)

    def emit(self, item: object = None) -> None:
        for handler in list(self.handlers.values()):
            handler(self, item)  # type: ignore[operator]


def _status_text(window: object) -> str:
    return _by_class(window, "volna-status")[0].get_text()


def _trash_icon_name(window: object) -> str:
    file = window._trash.icon.get_property("file")
    assert file is not None
    return Path(file if isinstance(file, str) else file.get_path()).name


def test_window_starts_with_one_tab(gtk_display, tmp_path: Path) -> None:
    window = _main_window(tmp_path)
    try:
        assert len(_tabs(window)) == 1
        assert _active_tabs(window) == _tabs(window)
        assert _path_label(window) == str(tmp_path)

        close_buttons = _close_buttons(window)
        assert len(close_buttons) == 1
        assert not close_buttons[0].get_visible()
    finally:
        _close(window)


def test_main_menu_has_new_tab_item(gtk_display, tmp_path: Path) -> None:
    window = _main_window(tmp_path)
    try:
        assert _menu_item(window, "win.new-tab") is not None
        assert _menu_item(window, "win.close-tab") is not None

        label = _by_class(_menu_item(window, "win.new-tab"), "volna-menu-label")[0]
        assert label.get_text() == "Новая вкладка"
    finally:
        _close(window)


def test_new_tab_action_adds_and_activates_tab(gtk_display, tmp_path: Path) -> None:
    window = _main_window(tmp_path)
    try:
        assert window.activate_action("win.new-tab", None) is True

        tabs = _tabs(window)
        assert len(tabs) == 2
        assert _active_tabs(window) == [tabs[-1]]
        assert _path_label(window) == str(tmp_path)

        assert all(button.get_visible() for button in _close_buttons(window))
    finally:
        _close(window)


def test_new_tab_opens_the_active_directory(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._open_tab(second)
        window.activate_action("win.new-tab", None)

        assert len(_tabs(window)) == 3
        assert _path_label(window) == str(second)
        assert window._tabs[-1].path == second
    finally:
        _close(window)


def test_close_action_closes_active_tab_and_keeps_one_tab(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window.activate_action("win.new-tab", None)
        window.activate_action("win.new-tab", None)
        assert len(_tabs(window)) == 3

        assert window.activate_action("win.close-tab", None) is True
        tabs = _tabs(window)
        assert len(tabs) == 2
        assert _active_tabs(window) == [tabs[-1]]

        assert window.activate_action("win.close-tab", None) is True
        assert len(_tabs(window)) == 1
        assert window.lookup_action("close-tab").get_enabled() is False
        assert _menu_item(window, "win.close-tab").get_sensitive() is False
        window.activate_action("win.close-tab", None)
        assert len(_tabs(window)) == 1
    finally:
        _close(window)


def test_tab_close_button_removes_its_tab(gtk_display, tmp_path: Path) -> None:
    window = _main_window(tmp_path)
    try:
        window.activate_action("win.new-tab", None)

        _close_buttons(window)[-1].emit("clicked")

        assert len(_tabs(window)) == 1
        assert _active_tabs(window) == _tabs(window)
    finally:
        _close(window)


def test_close_inactive_tab_keeps_active_one(gtk_display, tmp_path: Path) -> None:
    window = _main_window(tmp_path)
    try:
        window.activate_action("win.new-tab", None)
        assert _active_tabs(window) == [_tabs(window)[-1]]

        _close_buttons(window)[0].emit("clicked")

        tabs = _tabs(window)
        assert len(tabs) == 1
        assert _active_tabs(window) == tabs
        assert _path_label(window) == str(tmp_path)
    finally:
        _close(window)


def test_close_active_first_tab_activates_the_next_one(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window.activate_action("win.new-tab", None)
        window._activate(window._tabs[0])

        _close_buttons(window)[0].emit("clicked")

        assert len(_tabs(window)) == 1
        assert _active_tabs(window) == _tabs(window)
        assert _path_label(window) == str(tmp_path)
    finally:
        _close(window)


def test_switch_tab_updates_path_and_visible_listing(
    gtk_display, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._open_tab(second)
        assert _path_label(window) == str(second)

        window._activate(window._tabs[0])
        assert _path_label(window) == str(first)
        assert window._stack.get_visible_child() is window._tabs[0].widget
        assert _active_tabs(window) == [_tabs(window)[0]]
    finally:
        _close(window)


def test_navigation_buttons_start_with_a_clean_history(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        assert not window._toolbar.back.get_sensitive()
        assert not window._toolbar.forward.get_sensitive()
        assert window._toolbar.up.get_sensitive()
        assert window._toolbar.back.get_tooltip_text() == "Назад"
        assert window._toolbar.forward.get_tooltip_text() == "Вперёд"
        assert window._toolbar.up.get_tooltip_text() == "В родительскую папку"

        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        for button in (
            window._toolbar.back,
            window._toolbar.forward,
            window._toolbar.up,
        ):
            assert Gtk.test_accessible_has_property(
                button, Gtk.AccessibleProperty.LABEL
            )
    finally:
        _close(window)


def test_up_is_disabled_at_the_filesystem_root(gtk_display) -> None:
    window = _main_window(Path("/"))
    try:
        assert not window._toolbar.up.get_sensitive()
        assert not window._toolbar.back.get_sensitive()
    finally:
        _close(window)


def test_directory_row_activation_opens_the_directory(
    gtk_display, tmp_path: Path
) -> None:
    child = tmp_path / "child"
    child.mkdir()
    (tmp_path / "note.txt").write_text("x", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        assert not _details_view(window)._column_view.get_single_click_activate()
        _activate_listed_row(window, "child")

        assert window._active_tab.path == child
        assert _path_label(window) == str(child)
        assert window._tab_bar.title(window._active_tab) == "child"
        assert window._toolbar.back.get_sensitive()
        assert window._toolbar.up.get_sensitive()
        assert not window._toolbar.forward.get_sensitive()
    finally:
        _close(window)


def test_symlink_to_a_directory_opens_as_a_directory(
    gtk_display, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    link.symlink_to(target, target_is_directory=True)

    window = _main_window(tmp_path)
    try:
        window.present()
        _activate_listed_row(window, "link")

        assert window._active_tab.path == link
        assert _path_label(window) == str(link)
    finally:
        _close(window)


def test_file_row_activation_opens_the_file(gtk_display, tmp_path: Path) -> None:
    from volna.launch import LaunchKind, LaunchResult

    note = tmp_path / "note.txt"
    note.write_text("x", encoding="utf-8")
    launched: list[tuple[Path, Path]] = []

    def launcher(path: Path, directory: Path):
        launched.append((path, directory))
        return LaunchResult(LaunchKind.OPENED)

    window = _main_window(tmp_path, launcher=launcher)
    try:
        window.present()
        _activate_listed_row(window, "note.txt")

        assert launched == [(note, tmp_path)]
        assert window._active_tab.path == tmp_path
        assert _path_label(window) == str(tmp_path)
        assert not window._toolbar.back.get_sensitive()
    finally:
        _close(window)


def test_running_a_file_is_reported_in_the_status_bar(
    gtk_display, tmp_path: Path
) -> None:
    from volna.launch import LaunchKind, LaunchResult

    (tmp_path / "tool").write_text("#!/bin/sh\n", encoding="utf-8")

    window = _main_window(
        tmp_path,
        launcher=lambda _path, _directory: LaunchResult(LaunchKind.RAN),
    )
    try:
        window.present()
        _activate_listed_row(window, "tool")

        assert _status_text(window) == "Запущен: tool"
    finally:
        _close(window)


def test_failed_run_is_reported_in_the_status_bar(gtk_display, tmp_path: Path) -> None:
    from volna.launch import LaunchKind, LaunchResult

    (tmp_path / "tool").write_text("#!/bin/sh\n", encoding="utf-8")

    window = _main_window(
        tmp_path,
        launcher=lambda _path, _directory: LaunchResult(
            LaunchKind.RUN_FAILED, "Permission denied"
        ),
    )
    try:
        window.present()
        _activate_listed_row(window, "tool")

        assert _status_text(window) == "Не удалось запустить: tool"
    finally:
        _close(window)


def test_back_and_forward_walk_the_navigation_history(
    gtk_display, tmp_path: Path
) -> None:
    child = tmp_path / "child"
    grand = child / "grand"
    grand.mkdir(parents=True)

    window = _main_window(tmp_path)
    try:
        window.present()
        _activate_listed_row(window, "child")
        assert window._active_tab.path == child

        _activate_listed_row(window, "grand")
        assert window._active_tab.path == grand
        assert window._toolbar.back.get_sensitive()
        assert not window._toolbar.forward.get_sensitive()

        window._toolbar.back.emit("clicked")
        assert window._active_tab.path == child
        assert _path_label(window) == str(child)
        assert window._toolbar.forward.get_sensitive()

        window._toolbar.back.emit("clicked")
        assert window._active_tab.path == tmp_path
        assert not window._toolbar.back.get_sensitive()

        window._toolbar.forward.emit("clicked")
        assert window._active_tab.path == child
        window._toolbar.forward.emit("clicked")
        assert window._active_tab.path == grand
        assert not window._toolbar.forward.get_sensitive()
    finally:
        _close(window)


def test_new_navigation_after_back_drops_the_forward_branch(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "first").mkdir()
    (tmp_path / "second").mkdir()

    window = _main_window(tmp_path)
    try:
        window.present()
        _activate_listed_row(window, "first")
        window._toolbar.back.emit("clicked")
        assert window._active_tab.path == tmp_path
        assert window._toolbar.forward.get_sensitive()

        _activate_listed_row(window, "second")

        assert window._active_tab.path == tmp_path / "second"
        assert not window._toolbar.forward.get_sensitive()
    finally:
        _close(window)


def test_up_navigates_to_the_parent_and_back_returns(
    gtk_display, tmp_path: Path
) -> None:
    child = tmp_path / "child"
    child.mkdir()

    window = _main_window(child)
    try:
        assert window._toolbar.up.get_sensitive()

        window._toolbar.up.emit("clicked")

        assert window._active_tab.path == tmp_path
        assert _path_label(window) == str(tmp_path)
        assert window._tab_bar.title(window._active_tab) == tmp_path.name
        assert window._toolbar.back.get_sensitive()

        window._toolbar.back.emit("clicked")
        assert window._active_tab.path == child
        assert _path_label(window) == str(child)
    finally:
        _close(window)


def test_history_is_kept_per_tab(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    (first / "nested").mkdir(parents=True)
    second.mkdir()
    (second / "inside").mkdir()

    window = _main_window(first)
    try:
        window._open_tab(second)
        window._activate(window._tabs[0])
        window._navigate_active_tab(first / "nested")
        assert window._toolbar.back.get_sensitive()

        window._activate(window._tabs[1])
        assert not window._toolbar.back.get_sensitive()
        assert not window._toolbar.forward.get_sensitive()

        window.present()
        _activate_listed_row(window, "inside")
        assert window._tabs[1].path == second / "inside"

        window._activate(window._tabs[0])
        assert window._toolbar.back.get_sensitive()
        window._toolbar.back.emit("clicked")
        assert window._tabs[0].path == first

        assert window._tabs[1].path == second / "inside"
    finally:
        _close(window)


def test_path_edit_records_a_history_entry(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._path.start_edit()
        window._path.entry.set_text(str(second))
        window._path.entry.emit("activate")

        assert window._active_tab.path == second
        assert window._toolbar.back.get_sensitive()

        window._toolbar.back.emit("clicked")
        assert window._active_tab.path == first
        assert _path_label(window) == str(first)
    finally:
        _close(window)


def test_right_panel_is_hidden(gtk_display, tmp_path: Path) -> None:
    window = _main_window(tmp_path)
    try:
        assert _by_class(window, "volna-panel-right") == []
        assert len(_by_class(window, "volna-rail")) == 1

        titles = [
            label.get_text() for label in _by_class(window, "volna-panel-title-label")
        ]
        assert titles == ["Места"]
    finally:
        _close(window)


def test_left_panel_hides_and_returns_with_its_rail_button(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)

        panel = _by_class(window, "volna-panel-left")[0]
        editor = _by_class(window, "volna-editor")[0]
        assert panel.get_mapped()
        editor_width = editor.get_width()

        window._left.hide_button.emit("clicked")
        _pump_seconds(0.3)

        assert not panel.get_mapped()
        assert not window._left.header.get_mapped()
        assert editor.get_width() > editor_width
        assert window._rail.places.get_tooltip_text() == "Показать панель «Места»"

        window._rail.places.emit("clicked")
        _pump_seconds(0.3)

        assert panel.get_mapped()
        assert window._left.header.get_mapped()
        assert editor.get_width() == editor_width
        assert window._rail.places.get_tooltip_text() == "Скрыть панель «Места»"
    finally:
        _close(window)


def test_a_hidden_left_panel_clears_the_rail_selection(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)
        assert window._rail.places.has_css_class("is-active")

        window._left.hide_button.emit("clicked")
        _pump_seconds(0.3)

        assert not any(
            button.has_css_class("is-active")
            for button in window._rail.buttons.values()
        )

        window._rail.places.emit("clicked")
        _pump_seconds(0.3)

        assert window._rail.places.has_css_class("is-active")
    finally:
        _close(window)


def test_rail_places_toggles_the_left_panel(gtk_display, tmp_path: Path) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)

        panel = _by_class(window, "volna-panel-left")[0]
        assert panel.get_mapped()
        assert window._rail.places.get_tooltip_text() == "Скрыть панель «Места»"

        window._rail.places.emit("clicked")
        _pump_seconds(0.3)
        assert not panel.get_mapped()
        assert window._rail.places.get_tooltip_text() == "Показать панель «Места»"

        window._rail.places.emit("clicked")
        _pump_seconds(0.3)
        assert panel.get_mapped()
    finally:
        _close(window)


def test_left_panel_title_is_a_plain_label(gtk_display, tmp_path: Path) -> None:
    """The header title names the section; it is not a control."""
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)

        title = _by_class(window, "volna-panel-title-label")[0]
        assert title.get_text() == "Места"

        # The title is not a control: it hangs off the header band directly,
        # with no clickable widget between it and the band, and it carries no
        # tooltip or accessible action promising a click.
        assert title.get_parent() is window._left.header
        assert not title.get_has_tooltip()
        assert _by_class(window, "volna-panel-title") == []

        panel = _by_class(window, "volna-panel-left")[0]
        assert panel.get_mapped()

        # The rail still collapses the panel; the title cannot.
        window._rail.places.emit("clicked")
        _pump_seconds(0.3)
        assert not panel.get_mapped()
    finally:
        _close(window)


def test_the_left_header_shows_only_the_actions_the_section_owns(
    gtk_display, tmp_path: Path
) -> None:
    """Header actions belong to a section; there is no global refresh or «…».

    «Места» has neither a refresh nor a menu to offer yet, and «История» is
    rebuilt from the tab on every navigation, so a refresh there would be a
    no-op; only «Файлы» has a tree whose cached levels need a re-read. The
    bookmark toggle lives on the tab, not in the panel header.
    """
    from gi.repository import Gtk

    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)

        # Nothing in the header is an inert placeholder: every entry is a
        # button, «скрыть» closes the row in every section, and «Места» has
        # no action of its own.
        header_children = []
        child = window._left.actions_box.get_first_child()
        while child is not None:
            header_children.append(child)
            child = child.get_next_sibling()
        assert all(isinstance(action, Gtk.Button) for action in header_children)
        assert header_children[-1] is window._left.hide_button
        assert not any(
            action.get_visible()
            for action in header_children
            if action is not window._left.hide_button
        )

        window._rail.files.emit("clicked")
        _pump_seconds(0.2)

        assert "bookmark-add" not in window._left.buttons
        hidden = window._left.buttons["toggle-hidden"]
        refresh = window._left.buttons["refresh"]
        assert hidden.get_visible()
        assert hidden.get_tooltip_text() == "Скрыть скрытые каталоги"
        assert refresh.get_visible()
        assert refresh.get_tooltip_text() == "Обновить дерево"
        assert hidden is header_children[-3]
        assert refresh is header_children[-2]
        assert window._left.hide_button is header_children[-1]

        hidden.emit("clicked")
        assert hidden.get_tooltip_text() == "Показывать скрытые каталоги"

        window._rail.bookmarks.emit("clicked")
        _pump_seconds(0.2)

        assert not refresh.get_visible()
        assert [action for action in header_children if action.get_visible()] == [
            window._left.hide_button
        ]

        window._rail.history.emit("clicked")
        _pump_seconds(0.2)

        assert [action for action in header_children if action.get_visible()] == [
            window._left.hide_button
        ]
    finally:
        _close(window)


def test_the_files_panel_header_keeps_the_panel_width(
    gtk_display, tmp_path: Path
) -> None:
    """The header ends where the panel ends; the tabs start at that edge.

    «Файлы» is the widest header (locate, hide and two section actions).
    Gtk.CenterBox asked for twice its widest side, so the header grew past
    the panel and pushed the tab strip aside.
    """
    from volna.display import PanelState

    window = _main_window(
        tmp_path,
        panels=PanelState(left_open=True, left_section="files", bottom_open=True),
    )
    try:
        window.present()
        _pump_seconds(0.3)

        header_ok, header = window._left.header.compute_bounds(window)
        tabs_ok, tabs = window._tab_bar.compute_bounds(window)
        assert header_ok and tabs_ok

        assert header.get_width() == window._left.panel.get_width()
        assert tabs.get_x() == header.get_x() + header.get_width()
    finally:
        _close(window)


def test_the_files_header_refresh_reads_the_tree_again(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files_panel import DirectoryNode

    created = tmp_path / "created-later"
    window = _main_window(tmp_path)
    try:
        window.present()
        # Opening «Файлы» reveals the active tab; expand it, the way the
        # twisty does, so the refresh has a level of its own to re-read.
        window._rail.files.emit("clicked")
        _pump_seconds(0.5)

        panel = window._left.files_section.panel
        row = next(
            row
            for row in panel._selection.get_model()
            if isinstance(row.get_item(), DirectoryNode)
            and row.get_item().path == tmp_path
        )
        row.set_expanded(True)
        panel._load_node(row.get_item())
        _pump_seconds(0.1)
        assert created.name not in [
            child.path.name for child in row.get_item().children
        ]

        created.mkdir()
        window._left.buttons["refresh"].emit("clicked")
        _pump_seconds(0.2)

        row = next(
            row
            for row in panel._selection.get_model()
            if isinstance(row.get_item(), DirectoryNode)
            and row.get_item().path == tmp_path
        )
        assert row.get_expanded()
        assert created.name in [child.path.name for child in row.get_item().children]
    finally:
        _close(window)


def test_history_rail_switches_the_left_panel_section(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        assert _by_class(window, "volna-panel-title-label")[0].get_text() == "Места"
        assert window._rail.places.has_css_class("is-active")
        assert not window._rail.history.has_css_class("is-active")
        assert window._rail.history.get_tooltip_text() == "Открыть панель «История»"

        window._rail.history.emit("clicked")

        assert _by_class(window, "volna-panel-title-label")[0].get_text() == "История"
        assert window._left.stack.get_visible_child_name() == "history"
        assert window._rail.history.has_css_class("is-active")
        assert not window._rail.places.has_css_class("is-active")
        assert window._rail.history.get_tooltip_text() == "Скрыть панель «История»"
        assert window._rail.places.get_tooltip_text() == "Открыть панель «Места»"

        window._rail.places.emit("clicked")

        assert _by_class(window, "volna-panel-title-label")[0].get_text() == "Места"
        assert window._left.stack.get_visible_child_name() == "places"
        assert window._rail.places.has_css_class("is-active")
    finally:
        _close(window)


def test_the_left_panel_holds_the_editor_reflow_until_the_reveal_settles(
    gtk_display, tmp_path: Path
) -> None:
    """The reveal would stutter if the listing re-chunked on every frame.

    The active tab holds its reflow while the panel slides and re-chunks once at
    the final width (the toggle existed before but was slow).
    """
    window = _main_window(tmp_path)
    try:
        window.present()
        assert _pump_until(window.get_mapped)

        window._left.set_open(False)
        assert _pump_until(lambda: window._left.reflow_tab is None)

        window._left.set_open(True)
        assert window._left.reflow_tab is not None
        assert window._active_tab._reflow_view is not None

        assert _pump_until(lambda: window._left.reflow_tab is None)
        assert window._active_tab._reflow_view is None
    finally:
        _close(window)


def test_rail_history_hides_the_panel_showing_history(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window._rail.history.emit("clicked")
        assert window._left.open

        window._rail.history.emit("clicked")

        assert not window._left.open
        assert window._rail.history.get_tooltip_text() == "Показать панель «История»"

        window._rail.history.emit("clicked")

        assert window._left.open
        assert window._rail.history.get_tooltip_text() == "Скрыть панель «История»"
    finally:
        _close(window)


def test_history_lists_the_active_tab_visits(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    third = tmp_path / "third"
    for path in (first, second, third):
        path.mkdir()

    window = _main_window(first)
    try:
        window._navigate_active_tab(second)
        window._navigate_active_tab(third)
        window._rail.history.emit("clicked")

        assert _history_names(window) == ["third", "second", "first"]
        rows = _history_rows(window)
        assert [row.has_css_class("is-current") for row in rows] == [
            True,
            False,
            False,
        ]
    finally:
        _close(window)


def test_history_click_jumps_without_dropping_the_forward_branch(
    gtk_display, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    third = tmp_path / "third"
    for path in (first, second, third):
        path.mkdir()

    window = _main_window(first)
    try:
        window._navigate_active_tab(second)
        window._navigate_active_tab(third)
        window._rail.history.emit("clicked")

        _history_rows(window)[2].emit("clicked")

        assert window._active_tab.path == first
        assert _path_label(window) == str(first)
        assert window._active_tab.can_go_forward
        assert _history_names(window) == ["third", "second", "first"]
        assert [row.has_css_class("is-current") for row in _history_rows(window)] == [
            False,
            False,
            True,
        ]
    finally:
        _close(window)


def test_history_revisit_raises_the_row_without_duplicating_it(
    gtk_display, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._navigate_active_tab(second)
        window._navigate_active_tab(first)
        window._rail.history.emit("clicked")

        assert _history_names(window) == ["first", "second"]
        assert len(_history_rows(window)) == 2
        assert _history_rows(window)[0].has_css_class("is-current")
    finally:
        _close(window)


def test_history_follows_the_active_tab(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._open_tab(second)
        window._navigate_active_tab(first)
        window._rail.history.emit("clicked")
        assert _history_names(window) == ["first", "second"]

        window._activate(window._tabs[0])

        assert _history_names(window) == ["first"]
        assert _history_rows(window)[0].has_css_class("is-current")
    finally:
        _close(window)


def test_editor_star_keeps_and_opens_directories(gtk_display, tmp_path: Path) -> None:
    """The editor star, the rail and a row click form one bookmark flow."""
    from volna.bookmarks.store import MemoryBookmarkStore
    from volna.trash import TRASH_LOCATION

    project = tmp_path / "project"
    project.mkdir()
    store = MemoryBookmarkStore()
    window = _main_window(tmp_path, bookmark_store=store)
    try:
        window.present()
        _pump_seconds(0.2)

        item = _menu_item(window, "win.bookmark-add")
        assert _by_class(item, "volna-menu-label")[0].get_text() == (
            "Добавить в закладки"
        )
        assert _by_class(item, "volna-menu-shortcut")[0].get_text() == "Ctrl+B"

        mark = window._bookmarks.star
        assert mark.get_visible()
        assert not mark.has_css_class("is-marked")
        assert mark.get_tooltip_text() == "Добавить в закладки"

        mark.emit("clicked")
        _pump_seconds(0.2)
        assert [bookmark.path for bookmark in store.saved] == [tmp_path]
        assert mark.has_css_class("is-marked")
        assert mark.get_tooltip_text() == "Удалить из закладок"

        mark.emit("clicked")
        _pump_seconds(0.2)
        assert store.saved == ()
        assert not mark.has_css_class("is-marked")
        assert mark.get_tooltip_text() == "Добавить в закладки"

        # Add again for the panel-flow part of the test.
        mark.emit("clicked")
        _pump_seconds(0.2)
        window._rail.bookmarks.emit("clicked")
        _pump_seconds(0.2)
        assert window._left.section == "bookmarks"
        assert _by_class(window, "volna-panel-title-label")[0].get_text() == "Закладки"
        assert _bookmark_names(window) == [tmp_path.name]
        assert _bookmark_rows(window)[0].has_css_class("is-current")

        # The star follows the active directory: another tab's path is not
        # marked until it is added, and the window action adds it.
        window._navigate_active_tab(project)
        _pump_seconds(0.2)
        assert not mark.has_css_class("is-marked")
        assert window.activate_action("win.bookmark-add", None) is True
        _pump_seconds(0.2)
        assert [bookmark.path for bookmark in store.saved] == [tmp_path, project]
        assert mark.has_css_class("is-marked")

        # A row navigates back and does not become a duplicate.
        row = next(
            row for row in _bookmark_rows(window) if not row.has_css_class("is-current")
        )
        row.emit("clicked")
        _pump_seconds(0.2)
        assert window._active_tab.path == tmp_path
        assert _bookmark_rows(window)[0].has_css_class("is-current")

        window._bookmarks.section._remove(project)
        _pump_seconds(0.2)
        assert _bookmark_names(window) == [tmp_path.name]
        assert [bookmark.path for bookmark in store.saved] == [tmp_path]

        # The trash has no local directory to keep, so the star disappears.
        window._navigate_active_tab(TRASH_LOCATION)
        _pump_seconds(0.2)
        assert not mark.get_visible()
    finally:
        _close(window)

    # The store is the document the next launch reads.
    second = _main_window(tmp_path, bookmark_store=store)
    try:
        second.present()
        _pump_seconds(0.2)
        second._rail.bookmarks.emit("clicked")
        _pump_seconds(0.2)
        assert _bookmark_names(second) == [tmp_path.name]
    finally:
        _close(second)


def test_editor_star_follows_the_active_tab(gtk_display, tmp_path: Path) -> None:
    from volna.bookmarks.store import MemoryBookmarkStore

    (tmp_path / "other").mkdir()
    store = MemoryBookmarkStore()
    window = _main_window(tmp_path, bookmark_store=store)
    try:
        window.present()
        _pump_seconds(0.2)
        first = window._tabs[0]
        assert window.activate_action("win.bookmark-add", None) is True
        _pump_seconds(0.2)
        assert window._bookmarks.star.has_css_class("is-marked")

        window.activate_action("win.new-tab", None)
        _pump_seconds(0.2)
        window._navigate_active_tab(tmp_path / "other")
        _pump_seconds(0.2)
        assert not window._bookmarks.star.has_css_class("is-marked")

        window._activate(first)
        _pump_seconds(0.2)
        assert window._active_tab is first
        assert window._bookmarks.star.has_css_class("is-marked")
    finally:
        _close(window)


def test_tab_menu_toggles_the_bookmark(gtk_display, tmp_path: Path) -> None:
    from volna.bookmarks.store import MemoryBookmarkStore

    store = MemoryBookmarkStore()
    window = _main_window(tmp_path, bookmark_store=store)
    try:
        window.present()
        _pump_seconds(0.2)
        tab = window._active_tab

        window._bookmarks.open_tab_menu(tab, window._tab_bar.widget(tab), 0.0, 0.0)
        _pump_seconds(0.2)
        menu = window._bookmarks.menu
        assert menu is not None
        labels = _by_class(menu, "volna-menu-label")
        assert [label.get_text() for label in labels] == ["Добавить в закладки"]
        _by_class(menu, "volna-menu-item")[0].emit("clicked")
        _pump_seconds(0.2)
        assert [bookmark.path for bookmark in store.saved] == [tmp_path]
        assert window._bookmarks.star.has_css_class("is-marked")

        window._bookmarks.open_tab_menu(tab, window._tab_bar.widget(tab), 0.0, 0.0)
        _pump_seconds(0.2)
        menu = window._bookmarks.menu
        assert menu is not None
        labels = _by_class(menu, "volna-menu-label")
        assert [label.get_text() for label in labels] == ["Удалить из закладок"]
        _by_class(menu, "volna-menu-item")[0].emit("clicked")
        _pump_seconds(0.2)
        assert store.saved == ()
        assert not window._bookmarks.star.has_css_class("is-marked")
    finally:
        _close(window)


def test_directory_menu_toggles_the_bookmark(gtk_display, tmp_path: Path) -> None:
    from volna.bookmarks.store import MemoryBookmarkStore

    (tmp_path / "sub").mkdir()
    store = MemoryBookmarkStore()
    window = _main_window(tmp_path, bookmark_store=store)
    try:
        window.present()
        tab = _ready_tab(window)
        item = _entry_item(tab, "sub")
        _select_items(tab, "sub")

        assert tab._on_item_context(item, 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Добавить в закладки",
            "Пересчитать размер",
            "Переименовать…",
            "Удалить",
        ]
        _item_menu_button(tab, "Добавить в закладки").emit("clicked")
        _pump_seconds(0.2)
        assert [bookmark.path for bookmark in store.saved] == [tmp_path / "sub"]

        assert tab._on_item_context(item, 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Удалить из закладок",
            "Пересчитать размер",
            "Переименовать…",
            "Удалить",
        ]
        _item_menu_button(tab, "Удалить из закладок").emit("clicked")
        _pump_seconds(0.2)
        assert store.saved == ()
    finally:
        _close(window)


def test_devices_rail_switches_the_left_panel_section(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        assert _by_class(window, "volna-panel-title-label")[0].get_text() == "Места"
        assert window._rail.places.has_css_class("is-active")
        assert not window._rail.devices.has_css_class("is-active")
        assert window._rail.devices.get_tooltip_text() == "Открыть панель «Устройства»"

        window._rail.devices.emit("clicked")

        assert (
            _by_class(window, "volna-panel-title-label")[0].get_text() == "Устройства"
        )
        assert window._left.stack.get_visible_child_name() == "devices"
        assert window._rail.devices.has_css_class("is-active")
        assert not window._rail.places.has_css_class("is-active")
        assert window._rail.devices.get_tooltip_text() == "Скрыть панель «Устройства»"

        window._rail.devices.emit("clicked")
        assert not window._left.open

        window._rail.places.emit("clicked")
        assert window._left.stack.get_visible_child_name() == "places"
        assert window._rail.places.has_css_class("is-active")
    finally:
        _close(window)


def test_devices_section_lists_the_mounted_volumes(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceEntry, DeviceList

    home = DeviceEntry(Path("/home"), "home", 85.0, 85, 15, 100)
    target = tmp_path / "devtarget"
    target.mkdir()
    usb = DeviceEntry(target, "devtarget", 42.0, 42, 58, 100)
    monkeypatch.setattr(
        "volna.devices.section.read_devices", lambda: DeviceList((home, usb))
    )
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.3)

        # sorted by mount point: /home before the tmp_path/devtarget
        assert _device_names(window) == ["home", "devtarget"]
        assert len(_device_rows(window)) == 2
    finally:
        _close(window)


def test_devices_row_click_navigates_the_active_tab(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceEntry, DeviceList

    target = tmp_path / "devtarget"
    target.mkdir()
    monkeypatch.setattr(
        "volna.devices.section.read_devices",
        lambda: DeviceList((DeviceEntry(target, "devtarget", 42.0, 42, 58, 100),)),
    )
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.3)

        _device_rows(window)[0].emit("clicked")

        assert window._active_tab.path == target
    finally:
        _close(window)


def test_a_mount_event_updates_the_devices_section_and_the_places_group(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import places_rows as rows_module
    from volna import sections as sections_mod
    from volna.devices import DeviceEntry, DeviceList
    from volna.devices import watch as watch_module

    monitor = _FakeMountMonitor()
    monkeypatch.setattr(watch_module, "_platform_monitor", lambda: monitor)

    home = DeviceEntry(Path("/home"), "home", 85.0, 85, 15, 100)
    usb = DeviceEntry(tmp_path / "usb", "usb", 42.0, 42, 58, 100)
    volumes = [home]
    monkeypatch.setattr(
        "volna.devices.section.read_devices",
        lambda: DeviceList(tuple(volumes)),
    )
    monkeypatch.setattr(rows_module, "read_devices", lambda: DeviceList(tuple(volumes)))
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        assert _device_names(window) == ["home"]
        assert "home" in _place_group_names(window)

        volumes.append(usb)
        monitor.emit()
        assert _pump_until(lambda: _device_names(window) == ["home", "usb"])
        assert "usb" in _place_group_names(window)

        volumes.remove(usb)
        monitor.emit()
        assert _pump_until(lambda: _device_names(window) == ["home"])
        assert "usb" not in _place_group_names(window)
    finally:
        _close(window)

    assert monitor.disconnected


def test_an_unmounted_volume_mounts_and_opens_from_the_devices_section(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceList
    from volna.volumes import RemovableVolume

    volume = RemovableVolume("u-1", "stick", "USB disk", "/dev/sdb1")
    monkeypatch.setattr("volna.devices.section.read_devices", lambda: DeviceList())
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [volume])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [volume])
    calls = _patch_mount(monkeypatch, [volume])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)

        rows = _unmounted_device_rows(window)
        assert len(rows) == 1
        rows[0].emit("clicked")
        assert [call[0] for call in calls] == ["u-1"]

        target = tmp_path / "mounted"
        target.mkdir()
        calls[0][2](target, "")

        assert window._active_tab.path == target
        assert not window._volumes.busy
        operation = window._operations.operations()[0]
        assert operation.state.value == "done"
        assert operation.status == "Подключено"
        assert operation.detail == str(target)
    finally:
        _close(window)


def test_an_unmounted_volume_mounts_and_opens_from_the_places_group(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceList
    from volna.volumes import RemovableVolume

    volume = RemovableVolume("u-1", "stick", "USB disk", "/dev/sdb1")
    monkeypatch.setattr("volna.devices.section.read_devices", lambda: DeviceList())
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [volume])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [volume])
    calls = _patch_mount(monkeypatch, [volume])

    window = _main_window(tmp_path)
    try:
        assert "stick" in _place_group_names(window)

        _place_row_named(window, "stick").emit("clicked")
        assert [call[0] for call in calls] == ["u-1"]

        target = tmp_path / "mounted"
        target.mkdir()
        calls[0][2](target, "")

        assert window._active_tab.path == target
    finally:
        _close(window)


def test_a_cancelled_volume_mount_is_a_note_not_an_error(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceList
    from volna.volumes import MOUNT_CANCELLED, RemovableVolume

    volume = RemovableVolume("u-1", "stick", "USB disk", "/dev/sdb1")
    monkeypatch.setattr("volna.devices.section.read_devices", lambda: DeviceList())
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [volume])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [volume])
    calls = _patch_mount(monkeypatch, [volume])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _unmounted_device_rows(window)[0].emit("clicked")
        calls[0][2](None, MOUNT_CANCELLED)

        assert _status_text(window) == MOUNT_CANCELLED
        operation = window._operations.operations()[0]
        assert operation.state.value == "cancelled"
        assert operation.status == "Отменено"
        assert not window._volumes.busy
        assert not [
            event
            for event in window._journal.events()
            if event.source == "devices" and event.message == MOUNT_CANCELLED
        ]
    finally:
        _close(window)


def test_a_failed_volume_mount_reaches_the_journal(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceList
    from volna.volumes import RemovableVolume

    volume = RemovableVolume("u-1", "stick", "USB disk", "/dev/sdb1")
    monkeypatch.setattr("volna.devices.section.read_devices", lambda: DeviceList())
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [volume])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [volume])
    calls = _patch_mount(monkeypatch, [volume])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _unmounted_device_rows(window)[0].emit("clicked")
        calls[0][2](None, "Не удалось подключить «stick»: нет прав")

        assert "нет прав" in _status_text(window)
        events = [
            event
            for event in window._journal.events()
            if event.source == "devices" and "нет прав" in event.message
        ]
        assert len(events) == 1
        assert events[0].level.value == "error"
        operation = window._operations.operations()[0]
        assert operation.state.value == "failed"
        assert operation.status == "Не удалось"
        assert "нет прав" in operation.detail
    finally:
        _close(window)


def test_mounting_a_volume_is_a_running_operation(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceList
    from volna.volumes import RemovableVolume

    volume = RemovableVolume("u-1", "stick", "USB disk", "/dev/sdb1")
    monkeypatch.setattr("volna.devices.section.read_devices", lambda: DeviceList())
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [volume])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [volume])
    _patch_mount(monkeypatch, [volume])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _unmounted_device_rows(window)[0].emit("clicked")

        operation = window._operations.operations()[0]
        assert operation.title == "Подключение: stick"
        assert operation.state.value == "running"
        assert operation.status == "Ожидание ответа"
        assert operation.total == 0
        assert operation.percent_text == "—"
        assert operation.cancel is not None
        assert _status_text(window) == "Подключение: stick…"
    finally:
        _close(window)


def test_the_mount_operation_cancels_the_gio_mount(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceList
    from volna.volumes import RemovableVolume

    volume = RemovableVolume("u-1", "stick", "USB disk", "/dev/sdb1")
    monkeypatch.setattr("volna.devices.section.read_devices", lambda: DeviceList())
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [volume])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [volume])
    calls = _patch_mount(monkeypatch, [volume])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _unmounted_device_rows(window)[0].emit("clicked")

        operation = window._operations.operations()[0]
        cancellable = calls[0][3]
        assert cancellable is not None
        assert not cancellable.is_cancelled()

        operation.cancel()

        assert cancellable.is_cancelled()
        assert operation.status == "Отмена…"
        assert _status_text(window) == "Подключение: stick…"
    finally:
        _close(window)


def _unmount_rig(monkeypatch, tmp_path: Path, *, can_stop: bool = False):
    """A mounted USB-like volume plus a window-independent mount record."""
    from volna import sections as sections_mod
    from volna.devices import DeviceEntry, DeviceList
    from volna.volumes import MountedVolume

    usb = tmp_path / "usb"
    usb.mkdir()
    entry = DeviceEntry(usb, "usb", 42.0, 42, 58, 100)
    mounted = MountedVolume(
        usb, "u-1", "usb", "USB disk", "/dev/sdb1", can_stop=can_stop
    )
    monkeypatch.setattr(
        "volna.devices.section.read_devices", lambda: DeviceList((entry,))
    )
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [])
    monkeypatch.setattr("volna.devices.section.read_mounted_volumes", lambda: [mounted])
    calls = _patch_unmount(monkeypatch, [mounted])
    return usb, mounted, calls


def _patch_stop(monkeypatch, drive_name: str, paths) -> list[tuple[object, ...]]:
    """Record drive stops instead of powering off a device in a widget test."""
    import volna.volume_actions as volume_module

    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(
        volume_module,
        "stoppable_drive_mounts",
        lambda _path: (drive_name, tuple(paths)),
    )

    def stop(
        path: Path,
        operation: object,
        on_done: object,
        *,
        cancellable: object = None,
    ) -> None:
        calls.append((path, operation, on_done, cancellable))

    monkeypatch.setattr(volume_module, "stop_drive", stop)
    return calls


def _open_unmount_menu(window, path: Path) -> list[object]:
    panel = window._left.sections["devices"].panel
    rows = _by_class(window, "volna-device-row")
    panel._open_menu(rows[0], path)
    _pump_seconds(0.05)
    assert panel._menu is not None
    return _by_class(panel._menu.get_child(), "volna-menu-item")


def test_a_mounted_volume_menu_starts_an_unmount(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    usb, _mounted, calls = _unmount_rig(monkeypatch, tmp_path)

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        items = _open_unmount_menu(window, usb)
        assert len(items) == 1
        labels = _by_class(items[0], "volna-menu-label")
        assert [label.get_text() for label in labels] == ["Отмонтировать"]

        items[0].emit("clicked")

        assert [call[0] for call in calls] == ["u-1"]
        operation = window._operations.operations()[0]
        assert operation.title == "Отмонтирование: usb"
        assert operation.state.value == "running"
        assert operation.cancel is not None
        assert _status_text(window) == "Отмонтирование: usb…"
    finally:
        _close(window)


def test_a_row_without_a_volume_has_no_unmount_menu(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    _usb, _mounted, _calls = _unmount_rig(monkeypatch, tmp_path)

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        panel = window._left.sections["devices"].panel
        row = _by_class(window, "volna-device-row")[0]

        panel._open_menu(row, tmp_path / "not-mounted")

        assert panel._menu is None
    finally:
        _close(window)


def test_the_safe_remove_item_stops_the_drive(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    usb, _mounted, _ = _unmount_rig(monkeypatch, tmp_path, can_stop=True)
    stop_calls = _patch_stop(monkeypatch, "USB disk", [usb])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        row = _by_class(window, "volna-device-row")[0]
        assert "безопасно извлечь" in row.get_tooltip_markup()

        items = _open_unmount_menu(window, usb)
        texts = [_by_class(item, "volna-menu-label")[0].get_text() for item in items]
        assert texts == ["Отмонтировать", "Безопасно извлечь"]
        assert "останется подключённым" in items[0].get_tooltip_text()
        assert "снять питание" in items[1].get_tooltip_text()

        items[1].emit("clicked")

        assert [call[0] for call in stop_calls] == [usb]
        operation = window._operations.operations()[0]
        assert operation.title == "Извлечение: USB disk"
        assert operation.state.value == "running"
        assert operation.cancel is not None
        assert _status_text(window) == "Извлечение: USB disk…"
    finally:
        _close(window)


def test_a_stopped_drive_moves_the_tab_out_of_any_of_its_mounts(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    second = tmp_path / "usb2"
    second.mkdir()
    usb, _mounted, _ = _unmount_rig(monkeypatch, tmp_path, can_stop=True)
    stop_calls = _patch_stop(monkeypatch, "USB disk", [usb, second])

    window = _main_window(tmp_path)
    try:
        window._navigate_active_tab(second)
        _pump_seconds(0.1)
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        _open_unmount_menu(window, usb)[1].emit("clicked")

        stop_calls[0][2]("")

        assert window._active_tab.path == tmp_path
        operation = window._operations.operations()[0]
        assert operation.state.value == "done"
        assert operation.status == "Извлечено"
        assert str(usb) in operation.detail
        assert str(second) in operation.detail
    finally:
        _close(window)


def test_a_failed_drive_stop_reaches_the_journal(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    usb, _mounted, _ = _unmount_rig(monkeypatch, tmp_path, can_stop=True)
    stop_calls = _patch_stop(monkeypatch, "USB disk", [usb])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        _open_unmount_menu(window, usb)[1].emit("clicked")

        stop_calls[0][2]("Не удалось извлечь «USB disk»: device is busy")

        operation = window._operations.operations()[0]
        assert operation.state.value == "failed"
        assert operation.status == "Не удалось"
        assert "device is busy" in operation.detail
        events = [
            event
            for event in window._journal.events()
            if event.source == "devices" and "device is busy" in event.message
        ]
        assert len(events) == 1
    finally:
        _close(window)


def test_an_unmount_moves_the_tab_out_of_the_mount(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    usb, _mounted, calls = _unmount_rig(monkeypatch, tmp_path)

    window = _main_window(tmp_path)
    try:
        window._navigate_active_tab(usb)
        _pump_seconds(0.1)
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        items = _open_unmount_menu(window, usb)
        items[0].emit("clicked")

        calls[0][2]("")

        assert window._active_tab.path == tmp_path
        operation = window._operations.operations()[0]
        assert operation.state.value == "done"
        assert operation.status == "Отмонтировано"
        assert operation.detail == str(usb)
        assert not window._volumes.busy
    finally:
        _close(window)


def test_a_cancelled_unmount_is_not_an_error(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.volumes import UNMOUNT_CANCELLED

    usb, _mounted, calls = _unmount_rig(monkeypatch, tmp_path)

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        _open_unmount_menu(window, usb)[0].emit("clicked")

        calls[0][2](UNMOUNT_CANCELLED)

        operation = window._operations.operations()[0]
        assert operation.state.value == "cancelled"
        assert operation.status == "Отменено"
        assert _status_text(window) == UNMOUNT_CANCELLED
        assert not [
            event
            for event in window._journal.events()
            if event.source == "devices" and event.message == UNMOUNT_CANCELLED
        ]
    finally:
        _close(window)


def test_a_failed_unmount_reaches_the_journal(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    usb, _mounted, calls = _unmount_rig(monkeypatch, tmp_path)

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        _open_unmount_menu(window, usb)[0].emit("clicked")

        calls[0][2]("Не удалось отмонтировать «usb»: target is busy")

        operation = window._operations.operations()[0]
        assert operation.state.value == "failed"
        assert operation.status == "Не удалось"
        assert "target is busy" in operation.detail
        events = [
            event
            for event in window._journal.events()
            if event.source == "devices" and "target is busy" in event.message
        ]
        assert len(events) == 1
    finally:
        _close(window)


def test_a_volume_event_updates_the_unmounted_rows(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceList
    from volna.devices import watch as watch_module
    from volna.volumes import RemovableVolume

    monitor = _FakeMountMonitor()
    monkeypatch.setattr(watch_module, "_platform_volume_monitor", lambda: monitor)
    monkeypatch.setattr("volna.devices.section.read_devices", lambda: DeviceList())
    volumes: list[RemovableVolume] = []
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: list(volumes))
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: list(volumes))
    monkeypatch.setattr("volna.volume_actions.mount_volume", lambda *_args: None)

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        _pump_seconds(0.1)
        assert _unmounted_device_rows(window) == []

        volumes.append(RemovableVolume("u-1", "stick", "USB disk", "/dev/sdb1"))
        monitor.emit(object())
        assert _pump_until(lambda: len(_unmounted_device_rows(window)) == 1)
        assert "stick" in _place_group_names(window)

        volumes.clear()
        monitor.emit(object())
        assert _pump_until(lambda: _unmounted_device_rows(window) == [])
        assert "stick" not in _place_group_names(window)
    finally:
        _close(window)


def test_a_missing_volume_monitor_reaches_the_journal(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.devices import watch as watch_module

    monkeypatch.setattr(watch_module, "_platform_volume_monitor", lambda: None)

    window = _main_window(tmp_path)
    try:
        events = [
            event
            for event in window._journal.events()
            if event.source == "devices" and "несмонтированных" in event.message
        ]
        assert len(events) == 1
        assert events[0].detail
    finally:
        _close(window)


def test_an_unreadable_mount_table_reaches_the_journal_once(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna import sections as sections_mod
    from volna.devices import DeviceList

    monkeypatch.setattr(
        "volna.devices.section.read_devices",
        lambda: DeviceList(error="Не удалось прочитать список томов"),
    )
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [])

    window = _main_window(tmp_path)
    try:
        window._rail.devices.emit("clicked")
        window._left.sections["devices"].refresh(None)
        window._left.sections["devices"].refresh(None)

        assert _device_rows(window) == []
        events = [
            event for event in window._journal.events() if event.source == "devices"
        ]
        assert len(events) == 1
        assert "Не удалось прочитать" in events[0].message
        assert "/proc/mounts" in events[0].detail
        assert events[0].level.value == "warning"
    finally:
        _close(window)


def test_a_missing_mount_monitor_reaches_the_journal(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.devices import watch as watch_module

    monkeypatch.setattr(watch_module, "_platform_monitor", lambda: None)

    window = _main_window(tmp_path)
    try:
        events = [
            event for event in window._journal.events() if event.source == "devices"
        ]
        assert len(events) == 1
        assert "обновление" in events[0].message
        assert events[0].detail
    finally:
        _close(window)


def test_network_rail_switches_the_left_panel_section(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.network import NetworkView

    monkeypatch.setattr(
        "volna.network.section.read_network", lambda _volume=None: NetworkView()
    )
    window = _main_window(tmp_path)
    try:
        assert not window._rail.network.has_css_class("is-active")
        assert window._rail.network.get_tooltip_text() == "Открыть панель «Сеть»"

        window._rail.network.emit("clicked")
        _pump_seconds(0.3)

        assert _by_class(window, "volna-panel-title-label")[0].get_text() == "Сеть"
        assert window._left.stack.get_visible_child_name() == "network"
        assert window._rail.network.has_css_class("is-active")
        assert not window._rail.places.has_css_class("is-active")
        assert window._rail.network.get_tooltip_text() == "Скрыть панель «Сеть»"

        window._rail.network.emit("clicked")
        assert not window._left.open
    finally:
        _close(window)


def test_network_section_lists_mounted_and_discovered_places(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.network import NetworkPlace, NetworkView

    share = tmp_path / "share"
    share.mkdir()
    view = NetworkView(
        places=(
            NetworkPlace(share.as_uri(), "share", "Подключено", share),
            NetworkPlace("smb://nas/", "nas", "SMB"),
        )
    )
    monkeypatch.setattr("volna.network.section.read_network", lambda _volume=None: view)

    window = _main_window(tmp_path)
    try:
        window._rail.network.emit("clicked")
        _pump_seconds(0.3)

        assert _network_names(window) == ["share", "nas"]
        assert len(_network_rows(window)) == 2
    finally:
        _close(window)


def test_network_row_click_opens_a_mounted_place(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.network import NetworkPlace, NetworkView

    share = tmp_path / "share"
    share.mkdir()
    view = NetworkView(
        places=(NetworkPlace(share.as_uri(), "share", "Подключено", share),)
    )
    monkeypatch.setattr("volna.network.section.read_network", lambda _volume=None: view)

    window = _main_window(tmp_path)
    try:
        window._rail.network.emit("clicked")
        _pump_seconds(0.3)

        _network_rows(window)[0].emit("clicked")

        assert window._active_tab.path == share
    finally:
        _close(window)


def test_network_row_click_mounts_and_opens(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.network import NetworkPlace, NetworkView

    share = tmp_path / "mounted"
    share.mkdir()
    place = NetworkPlace("smb://nas/", "nas", "SMB")
    monkeypatch.setattr(
        "volna.network.section.read_network",
        lambda _volume=None: NetworkView(places=(place,)),
    )
    calls: list[NetworkPlace] = []

    def mount(current, _operation, on_done):
        calls.append(current)
        on_done(share, "")

    monkeypatch.setattr("volna.network.section.mount_place", mount)

    window = _main_window(tmp_path)
    try:
        window._rail.network.emit("clicked")
        _pump_seconds(0.3)

        _network_rows(window)[0].emit("clicked")
        _pump_seconds(0.3)

        assert calls == [place]
        assert window._active_tab.path == share
    finally:
        _close(window)


def test_network_mount_error_is_shown_in_the_status_bar(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.network import NetworkView

    monkeypatch.setattr(
        "volna.network.section.read_network", lambda _volume=None: NetworkView()
    )
    window = _main_window(tmp_path)
    try:
        window._left.network_section._on_mounted(
            None, "Не удалось подключить «nas»: нет доступа"
        )

        assert "нет доступа" in _status_text(window)
    finally:
        _close(window)


def test_network_timeout_stops_the_loading_state(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.network import NetworkView

    monkeypatch.setattr(
        "volna.network.section.read_network", lambda _volume=None: NetworkView()
    )
    window = _main_window(tmp_path)
    try:
        window._left.network_section._loading = True
        window._left.network_section._request = 7

        window._left.network_section._slow(7)

        assert not window._left.network_section._loading
        assert _by_class(window, "volna-network-empty-title")[0].get_text() == (
            "Сеть не отвечает"
        )
    finally:
        _close(window)


def test_a_restored_network_section_fills_on_startup(
    gtk_display, monkeypatch, tmp_path: Path
) -> None:
    from volna.display import PanelState
    from volna.network import NetworkPlace, NetworkView

    view = NetworkView(places=(NetworkPlace("smb://nas/", "nas", "SMB"),))
    monkeypatch.setattr("volna.network.section.read_network", lambda _volume=None: view)

    window = _main_window(tmp_path, panels=PanelState(left_section="network"))
    try:
        _pump_seconds(0.3)

        assert window._left.stack.get_visible_child_name() == "network"
        assert _network_names(window) == ["nas"]
    finally:
        _close(window)


def test_files_rail_switches_the_left_panel_section(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        assert not window._left.locate_button.get_visible()

        window._rail.files.emit("clicked")

        assert _by_class(window, "volna-panel-title-label")[0].get_text() == "Файлы"
        assert window._left.stack.get_visible_child_name() == "files"
        assert window._rail.files.has_css_class("is-active")
        assert not window._rail.places.has_css_class("is-active")
        assert window._left.locate_button.get_visible()

        window._rail.history.emit("clicked")

        assert not window._left.locate_button.get_visible()
    finally:
        _close(window)


def test_files_section_reveals_the_active_directory(
    gtk_display, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    target.mkdir()

    window = _main_window(target)
    try:
        window._rail.files.emit("clicked")
        _pump_seconds(0.3)

        assert window._left.files_section.panel.selected_path() == target
    finally:
        _close(window)


def test_files_tree_does_not_follow_tab_switches(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._open_tab(second)
        window._rail.files.emit("clicked")
        _pump_seconds(0.3)
        assert window._left.files_section.panel.selected_path() == second

        window._activate(window._tabs[0])
        _pump_seconds(0.3)
        assert window._left.files_section.panel.selected_path() == second
        assert window._left.files_section.panel.active_path() == first

        window._left.locate_button.emit("clicked")
        _pump_seconds(0.3)
        assert window._left.files_section.panel.selected_path() == first
    finally:
        _close(window)


def test_the_focus_button_shows_hidden_directories_when_it_needs_them(
    gtk_display, tmp_path: Path
) -> None:
    child = tmp_path / ".hidden" / "child"
    child.mkdir(parents=True)

    window = _main_window(child)
    try:
        window._rail.files.emit("clicked")
        _pump_seconds(0.3)
        panel = window._left.files_section.panel
        # Opening the section reveals the active directory, so it lifts the
        # filter instead of stopping at the hidden component.
        assert panel.show_hidden() is True
        assert panel.selected_path() == child

        window._left.buttons["toggle-hidden"].emit("clicked")
        _pump_seconds(0.2)
        assert panel.show_hidden() is False
        assert panel.selected_path() is None

        window._left.locate_button.emit("clicked")
        _pump_seconds(0.3)

        assert panel.show_hidden() is True
        assert panel.selected_path() == child
        assert window._left.buttons["toggle-hidden"].get_tooltip_text() == (
            "Скрыть скрытые каталоги"
        )
    finally:
        _close(window)


def test_files_row_activation_navigates_the_active_tab(
    gtk_display, tmp_path: Path
) -> None:
    target = tmp_path / "target"
    target.mkdir()

    window = _main_window(tmp_path)
    try:
        window._rail.files.emit("clicked")
        _pump_seconds(0.3)
        assert window._left.files_section.panel.reveal(target) is True

        position = window._left.files_section.panel._selection.get_selected()
        assert position is not None
        window._left.files_section.panel._view.emit("activate", position)

        assert window._active_tab.path == target
    finally:
        _close(window)


def test_statusbar_shows_the_active_filesystem(gtk_display, tmp_path: Path) -> None:
    from volna.devices import free_space, mount_for
    from volna.views.format import format_size

    window = _main_window(tmp_path)
    try:
        mount = mount_for(tmp_path)
        assert mount is not None
        free = free_space(tmp_path)
        assert free is not None

        assert window._status_free.get_text() == f"свободно {format_size(free)}"
        assert window._status_device.get_text() == mount.short_name
        assert window._status_free.get_visible()
        assert window._status_device.get_visible()
    finally:
        _close(window)


def _bounds(widget: object, root: object):
    found, rect = widget.compute_bounds(root)
    assert found, f"widget is not allocated: {widget}"
    return rect


def _assert_bottom_junction(window: object) -> None:
    """The bottom window spans the centre and meets the left panel (issue #61)."""
    rail = _bounds(_by_class(window, "volna-rail")[0], window)
    left = _bounds(_by_class(window, "volna-panel-left")[0], window)
    editor = _bounds(_by_class(window, "volna-editor")[0], window)
    splitter = _bounds(_by_class(window, "volna-splitter-y")[0], window)
    bottom = _bounds(_by_class(window, "volna-bottom")[0], window)

    # Full width between the rails: the panel is not shifted to the editor.
    assert bottom.origin.x == rail.origin.x + rail.size.width
    # The left panel reaches the bottom window: no empty band at the junction.
    assert bottom.origin.y == left.origin.y + left.size.height
    # The grip is only over the editor, where its divider is drawn.
    assert splitter.origin.x == editor.origin.x
    assert splitter.size.width == editor.size.width
    assert splitter.origin.y + splitter.size.height == bottom.origin.y


def test_bottom_panel_meets_the_left_panel_without_a_gap(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)
        _assert_bottom_junction(window)

        # The junction follows a live resize, both ways.
        before = window.get_width()
        window.set_default_size(1000, 700)
        _pump_seconds(0.3)
        assert window.get_width() != before
        _assert_bottom_junction(window)

        window.set_default_size(before, 900)
        _pump_seconds(0.3)
        assert window.get_width() == before
        _assert_bottom_junction(window)

        # A collapsed bottom panel keeps the same junction.
        window._bottom.toggle.emit("clicked")
        _pump_seconds(0.3)
        _assert_bottom_junction(window)
        window._bottom.toggle.emit("clicked")
        _pump_seconds(0.3)
        _assert_bottom_junction(window)

        # A hidden left panel leaves the bottom window at the rail edge.
        window._rail.places.emit("clicked")
        _pump_seconds(0.3)
        rail = _bounds(_by_class(window, "volna-rail")[0], window)
        bottom = _bounds(_by_class(window, "volna-bottom")[0], window)
        assert bottom.origin.x == rail.origin.x + rail.size.width

        window._rail.places.emit("clicked")
        _pump_seconds(0.3)
        _assert_bottom_junction(window)
    finally:
        _close(window)


def test_bottom_panel_collapses_to_its_header(gtk_display, tmp_path: Path) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)

        bottom = _by_class(window, "volna-bottom")[0]
        header = _by_class(window, "volna-bottom-header")[0]
        content = _by_class(window, "volna-bottom-content")[0]
        assert content.get_mapped()
        expanded = bottom.get_height()
        assert expanded > header.get_height()

        window._bottom.toggle.emit("clicked")
        _pump_seconds(0.3)

        assert not content.get_mapped()
        assert bottom.get_height() == header.get_height()
        assert window._bottom.toggle.get_tooltip_text() == "Развернуть панель"

        window._bottom.toggle.emit("clicked")
        _pump_seconds(0.3)

        assert content.get_mapped()
        assert bottom.get_height() == expanded
        assert window._bottom.toggle.get_tooltip_text() == "Свернуть панель"
    finally:
        _close(window)


def test_many_operations_scroll_without_growing_the_bottom(
    gtk_display, tmp_path: Path
) -> None:
    """A vexpand child leaked through compute_expand once; keep the 180 px band."""
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)
        bottom = _by_class(window, "volna-bottom")[0]
        content = _by_class(window, "volna-bottom-content")[0]
        height = bottom.get_height()

        for index in range(12):
            window._operations.add("trash", f"Удаление объекта {index}", total=1)
        _pump_seconds(0.3)

        assert content.get_height() == px(140)
        assert bottom.get_height() == height
        assert window._operations.has_finished is False
        assert not window._bottom.clear_button.get_sensitive()
    finally:
        _close(window)


def test_panel_layout_survives_a_restart(gtk_display, tmp_path: Path) -> None:
    """The next start reopens the panels and their section as left (D36, D36b)."""
    from volna.display import JsonViewSettingsStore, SettingsPaths, ViewSettings
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )

    first = MainWindow(
        snapshot=WindowSnapshot(start_path=tmp_path, view=ViewSettings()),
        services=WindowServices(settings_store=JsonViewSettingsStore(paths)),
    )
    try:
        first.present()
        _pump_seconds(0.3)
        assert first._left.open
        assert first._left.section == "places"
        assert first._bottom.open

        first._rail.devices.emit("clicked")
        _pump_seconds(0.3)
        assert first._left.section == "devices"
        assert _by_class(first, "volna-panel-title-label")[0].get_text() == "Устройства"

        first._left.hide_button.emit("clicked")
        first._bottom.toggle.emit("clicked")
        _pump_seconds(0.3)
        assert not first._left.open
        assert not first._bottom.open

        first._on_close_request()
    finally:
        first.destroy()

    document = JsonViewSettingsStore(paths).load()
    assert not document.panels.left_open
    assert document.panels.left_section == "devices"
    assert not document.panels.bottom_open

    # What ``main.py`` does on the next start: the stored document feeds the
    # window, which starts with the saved panel layout.
    second = MainWindow(
        snapshot=WindowSnapshot(
            start_path=tmp_path,
            view=document.view or ViewSettings(),
            columns=document.columns,
            panels=document.panels,
        ),
        services=WindowServices(settings_store=JsonViewSettingsStore(paths)),
    )
    try:
        second.present()
        _pump_seconds(0.3)

        assert second._left.section == "devices"
        assert second._left.stack.get_visible_child_name() == "devices"
        assert not _by_class(second, "volna-panel-left")[0].get_mapped()
        assert not _by_class(second, "volna-bottom-content")[0].get_mapped()
        assert (
            _by_class(second, "volna-panel-title-label")[0].get_text() == "Устройства"
        )
        assert not second._rail.devices.has_css_class("is-active")
        assert second._rail.devices.get_tooltip_text() == "Показать панель «Устройства»"
        assert _device_rows(second), "the restored section did not load its content"
        assert second._bottom.toggle.get_tooltip_text() == "Развернуть панель"
    finally:
        _close(second)


def test_restored_files_section_reveals_the_active_directory(
    gtk_display, tmp_path: Path
) -> None:
    """A restored «Файлы» section opens like a rail click would (D34, D36b)."""
    from volna.display import MemoryViewSettingsStore, PanelState, ViewSettings
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    window = MainWindow(
        snapshot=WindowSnapshot(
            start_path=tmp_path,
            view=ViewSettings(),
            panels=PanelState(left_open=True, left_section="files", bottom_open=True),
        ),
        services=WindowServices(settings_store=MemoryViewSettingsStore()),
    )
    try:
        window.present()
        _pump_seconds(0.3)

        assert window._left.stack.get_visible_child_name() == "files"
        assert _by_class(window, "volna-panel-title-label")[0].get_text() == "Файлы"
        assert window._left.locate_button.get_visible()
        assert window._left.files_section.panel.selected_path() == tmp_path
    finally:
        _close(window)


def test_path_edit_navigates_active_tab(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._path.start_edit()
        window._path.entry.set_text(str(second))
        window._path.entry.emit("activate")

        assert _path_label(window) == str(second)
        assert window._active_tab.path == second
        assert window._left.files_section.panel.active_path() == second
        assert _by_class(window, "volna-tab-label")[0].get_text() == "second"
        assert window._path.stack.get_visible_child_name() == "display"
    finally:
        _close(window)


def test_path_edit_only_changes_the_active_tab(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    third = tmp_path / "third"
    for path in (first, second, third):
        path.mkdir()

    window = _main_window(first)
    try:
        window._open_tab(second)
        window._activate(window._tabs[0])

        window._path.start_edit()
        window._path.entry.set_text(str(third))
        window._path.entry.emit("activate")

        assert window._tabs[0].path == third
        assert window._tabs[1].path == second
        assert _path_label(window) == str(third)
    finally:
        _close(window)


def test_invalid_path_keeps_the_directory_and_reports_it(
    gtk_display, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    first.mkdir()

    window = _main_window(first)
    try:
        window._path.start_edit()
        window._path.entry.set_text(str(tmp_path / "missing"))
        window._path.entry.emit("activate")

        assert _path_label(window) == str(first)
        assert window._active_tab.path == first
        assert window._path.stack.get_visible_child_name() == "display"
        assert _status_text(window) == "Путь недоступен"

        path_widget = _by_class(window, "volna-path")[0]
        assert path_widget.has_css_class("is-invalid")
        window._clear_status_note()
        assert not path_widget.has_css_class("is-invalid")
        assert _status_text(window) != "Путь недоступен"
    finally:
        _close(window)


def test_a_path_too_long_to_stat_is_unavailable_not_a_crash(
    gtk_display, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    first.mkdir()
    overlong = tmp_path / ("x" * 300)

    window = _main_window(first)
    try:
        window._path.start_edit()
        window._path.entry.set_text(str(overlong))
        window._path.entry.emit("activate")

        assert window._active_tab.path == first
        assert window._path.stack.get_visible_child_name() == "display"
        assert _status_text(window) == "Путь недоступен"
    finally:
        _close(window)


def test_starting_a_new_edit_clears_invalid_highlight(
    gtk_display, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    first.mkdir()

    window = _main_window(first)
    try:
        window._path.start_edit()
        window._path.entry.set_text(str(tmp_path / "missing"))
        window._path.entry.emit("activate")

        path_widget = _by_class(window, "volna-path")[0]
        assert path_widget.has_css_class("is-invalid")

        window._path.start_edit()
        assert not path_widget.has_css_class("is-invalid")
    finally:
        _close(window)


def test_escape_cancels_path_edit(gtk_display, tmp_path: Path) -> None:
    import gi

    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk

    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._path.start_edit()
        window._path.entry.set_text(str(second))

        assert window._path._on_key_pressed(None, Gdk.KEY_Escape, 0, 0) is True
        assert window._path.stack.get_visible_child_name() == "display"
        assert _path_label(window) == str(first)
        assert window._active_tab.path == first
    finally:
        _close(window)


def test_path_edit_accepts_relative_path(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    nested = first / "nested"
    nested.mkdir(parents=True)

    window = _main_window(first)
    try:
        window._path.start_edit()
        window._path.entry.set_text("nested")
        window._path.entry.emit("activate")

        assert window._active_tab.path == nested
        assert _path_label(window) == str(nested)
    finally:
        _close(window)


def _path_context_item(window: object):
    """The «Копировать путь» row of the path field's context menu."""
    for item in _by_class(window._path.context_menu, "volna-menu-item"):
        labels = _by_class(item, "volna-menu-label")
        if labels and labels[0].get_text() == "Копировать путь":
            return item
    raise AssertionError("«Копировать путь» is missing from the path context menu")


def _open_path_context_menu(window: object) -> None:
    """Right click the path label, the way a pointer does."""
    x, y = _root_point(window, window._path.label)
    _fake_click(x, y, button=3)
    _pump_seconds(0.3)


def _clipboard_text() -> str | None:
    """Default clipboard text; the read is async, so the loop is pumped."""
    import gi

    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk

    display = Gdk.Display.get_default()
    assert display is not None

    result: dict[str, str | None] = {}

    def on_read(source: object, res: object) -> None:
        result["text"] = source.read_text_finish(res)

    display.get_clipboard().read_text_async(None, on_read)
    assert _pump_until(lambda: "text" in result)
    return result["text"]


def test_path_field_has_no_location_dropdown(gtk_display, tmp_path: Path) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)

        assert _by_class(window, "volna-path-menu") == []
        assert _by_class(window, "volna-path-item") == []

        x, y = _root_point(window, window._path.label)
        _fake_click(x, y)
        _pump_seconds(0.2)
        assert not window._path.context_menu.visible()
    finally:
        _close(window)


def test_right_click_on_the_path_opens_a_context_menu(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)
        assert not window._path.context_menu.visible()

        _open_path_context_menu(window)

        assert window._path.context_menu.visible()
        assert _window_menu(window) is None
    finally:
        _close(window)


def test_path_context_menu_copies_the_active_path(gtk_display, tmp_path: Path) -> None:
    target = tmp_path / "first" / "nested"
    target.mkdir(parents=True)

    window = _main_window(target)
    try:
        window.present()
        # The initial scan ends with its own status line; let it land first.
        assert _pump_until(lambda: _status_text(window) == "Готово.")
        assert window._path.stack.get_visible_child_name() == "display"

        _open_path_context_menu(window)
        _path_context_item(window).emit("clicked")
        _pump_seconds(0.2)

        assert _clipboard_text() == str(target)
        assert not window._path.context_menu.visible()
        assert window._path.stack.get_visible_child_name() == "display"
        assert _status_text(window) == "Путь скопирован"

        window._clear_status_note()
        assert _status_text(window) != "Путь скопирован"
    finally:
        _close(window)


def test_copy_path_of_the_root_is_a_single_slash(gtk_display) -> None:
    window = _main_window(Path("/"))
    try:
        window.present()
        _pump_seconds(0.3)
        _open_path_context_menu(window)
        _path_context_item(window).emit("clicked")

        assert _clipboard_text() == "/"
    finally:
        _close(window)


def test_copy_path_follows_the_active_tab(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    third = tmp_path / "third"
    for path in (first, second, third):
        path.mkdir()

    window = _main_window(first)
    try:
        window.present()
        _pump_seconds(0.3)

        window._open_tab(second)
        _pump_seconds(0.2)
        _open_path_context_menu(window)
        _path_context_item(window).emit("clicked")
        assert _clipboard_text() == str(second)

        window._activate(window._tabs[0])
        _pump_seconds(0.2)
        _open_path_context_menu(window)
        _path_context_item(window).emit("clicked")
        assert _clipboard_text() == str(first)

        window._navigate_active_tab(third)
        _pump_seconds(0.2)
        assert _clipboard_text() == str(first)
    finally:
        _close(window)


def test_copy_path_keeps_the_tab_and_history(gtk_display, tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    for path in (first, second):
        path.mkdir()

    window = _main_window(first)
    try:
        window.present()
        _pump_seconds(0.3)
        window._navigate_active_tab(second)
        _pump_seconds(0.2)

        tab = window._active_tab
        before = (tab.path, tab.can_go_back, tab.can_go_forward, len(window._tabs))

        for _ in range(2):
            _open_path_context_menu(window)
            _path_context_item(window).emit("clicked")
            _pump_seconds(0.2)

        after = (tab.path, tab.can_go_back, tab.can_go_forward, len(window._tabs))
        assert after == before
        assert tab.path == second
        assert _path_label(window) == str(second)
        assert _clipboard_text() == str(second)
    finally:
        _close(window)


def _pump_until(condition, timeout: float = 5.0) -> bool:
    """Run the GTK main loop until ``condition`` holds (listing is async)."""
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


def _name_cell_rows(window: object) -> dict[str, str]:
    """Map a visible row label to the file name of its type glyph."""
    import gi

    from volna.glyph import icon_path, nearest_icon_size, texture
    from volna.size import px

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    rows: dict[str, str] = {}
    for image in _by_class(window, "volna-dt-icon"):
        cell = image.get_parent()
        label = cell.get_last_child()
        name = label.get_text()
        if not name:
            # The recycled name cell bound to a date caption: the group branch
            # is shown and the entry branch keeps an empty, hidden label.
            continue
        item = cell.get_parent().volna_item
        assert item is not None
        assert image.get_pixel_size() == px(16)
        assert Gtk.test_accessible_has_property(image, Gtk.AccessibleProperty.LABEL)
        # The cell paints the cached texture of the shipped glyph for the row's
        # kind; the texture is decoded from the nearest-size SVG.
        assert image.get_property("paintable") is texture(item.icon_name, px(16))
        path = icon_path(item.icon_name, px(16))
        assert path.parent.name == str(nearest_icon_size(px(16)))
        rows[name] = path.name

    return rows


def test_details_rows_show_kind_icons(gtk_display, tmp_path: Path) -> None:
    """Our glyphs per kind, with the type icons of the theme switched off."""
    (tmp_path / "alpha").mkdir()
    (tmp_path / "beta.txt").write_text("x", encoding="utf-8")
    (tmp_path / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "run.sh").chmod(0o755)

    window = _main_window(tmp_path, file_icons=FileIcons.OWN)
    try:
        window.present()
        assert _pump_until(lambda: len(_by_class(window, "volna-dt-icon")) >= 3), (
            "the details rows were not rendered"
        )

        assert _name_cell_rows(window) == {
            "alpha": "folder-filled.svg",
            "beta.txt": "file.svg",
            "run.sh": "file-exec.svg",
        }
    finally:
        _close(window)


def test_row_glyph_accessible_name_tracks_the_bound_kind(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    (tmp_path / "alpha").mkdir()
    (tmp_path / "beta.txt").write_text("x", encoding="utf-8")

    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    # Gtk.Accessible exposes no getter for a property it was given, so the test
    # records what the view hands it and checks that value against the row.
    labels: dict[object, str] = {}
    original_update = Gtk.Image.update_property

    def update_spy(
        image: Gtk.Image,
        properties: list[Gtk.AccessibleProperty],
        values: list[str],
    ) -> None:
        if image.has_css_class("volna-dt-icon"):
            for prop, value in zip(properties, values, strict=True):
                if prop is Gtk.AccessibleProperty.LABEL:
                    labels[image] = value
        original_update(image, properties, values)

    monkeypatch.setattr(Gtk.Image, "update_property", update_spy)

    # The glyph kind is this test's subject: with type icons on, a plain file
    # takes its label from the MIME description instead of this function.
    window = _main_window(tmp_path, file_icons=FileIcons.OWN)
    try:
        window.present()
        assert _pump_until(lambda: len(_by_class(window, "volna-dt-icon")) >= 2), (
            "the row glyphs were not rendered"
        )

        seen: dict[str, str] = {}
        for image in _by_class(window, "volna-dt-icon"):
            cell = image.get_parent()
            name = cell.get_last_child().get_text()
            if not name:
                # A recycled cell bound to a date caption; no row of its own.
                continue
            item = cell.get_parent().volna_item
            assert item is not None
            assert labels.get(image) == item.icon_label, (
                f"the glyph of {name} has another accessible name"
            )
            seen[name] = labels[image]

        assert seen == {"alpha": "Папка", "beta.txt": "Файл"}
    finally:
        _close(window)


def _entry_rows(window: object) -> list[object]:
    """The entry rows of the active listing: date captions are not entries.

    Grouping is on by default, so the details store is heterogeneous: it holds
    ``GroupRow`` captions between the ``ListingItem`` rows (grouping.md D5).
    """
    from volna.views.item import ListingItem

    store = _details_view(window).store
    return [
        row
        for row in (store.get_item(index) for index in range(store.get_n_items()))
        if isinstance(row, ListingItem)
    ]


def _listed_names(window: object) -> list[str]:
    return [row.name for row in _entry_rows(window)]


def _wait_for_listing(window: object, *names: str) -> None:
    assert _pump_until(lambda: all(name in _listed_names(window) for name in names)), (
        f"rows {names} never appeared in {_listed_names(window)}"
    )


def _activate_listed_row(window: object, name: str) -> None:
    """Emit the ColumnView activation GTK sends for a double click / Enter."""
    from volna.views.item import ListingItem

    store = _details_view(window).store
    _wait_for_listing(window, name)
    position = next(
        index
        for index in range(store.get_n_items())
        if isinstance(store.get_item(index), ListingItem)
        and store.get_item(index).name == name
    )
    _details_view(window)._column_view.emit("activate", position)


def test_navigation_clears_the_old_listing(gtk_display, tmp_path: Path) -> None:
    child = tmp_path / "child"
    child.mkdir()
    (child / "inner").mkdir()

    window = _main_window(tmp_path)
    try:
        window.present()
        _wait_for_listing(window, "child")
        view = _details_view(window)
        assert view.store.get_n_items() > 0

        window._navigate_active_tab(child)

        assert window._active_tab.path == child
        assert view.store.get_n_items() == 0
    finally:
        _close(window)


def test_activation_of_a_row_from_the_previous_listing_is_ignored(
    gtk_display, tmp_path: Path
) -> None:
    alpha = tmp_path / "alpha"
    beta = tmp_path / "beta"
    alpha.mkdir()
    beta.mkdir()

    window = _main_window(tmp_path)
    try:
        window.present()
        _wait_for_listing(window, "beta")
        stale = next(row for row in _entry_rows(window) if row.name == "beta")

        window._navigate_active_tab(alpha)
        window._active_tab._on_item_activated(stale)

        assert window._active_tab.path == alpha
    finally:
        _close(window)


def _pump_seconds(seconds: float) -> None:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


_X11_LIBRARIES = None


def _x11_libraries():
    """Load libX11/libXtst and declare prototypes; skip without them."""
    global _X11_LIBRARIES

    if _X11_LIBRARIES is not None:
        return _X11_LIBRARIES

    import ctypes
    import ctypes.util

    x11_path = ctypes.util.find_library("X11")
    xtst_path = ctypes.util.find_library("Xtst")
    if x11_path is None or xtst_path is None:
        pytest.skip("libX11/libXtst are not installed")

    x11 = ctypes.CDLL(x11_path)
    xtst = ctypes.CDLL(xtst_path)

    # Display* is a 64-bit pointer: without restype ctypes truncates it to
    # c_int, which crashes on PIE builds where the address does not fit.
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XCloseDisplay.restype = ctypes.c_int
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XDefaultScreen.restype = ctypes.c_int
    x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
    x11.XFlush.restype = ctypes.c_int
    x11.XFlush.argtypes = [ctypes.c_void_p]
    x11.XTranslateCoordinates.restype = ctypes.c_int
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
    xtst.XTestFakeMotionEvent.restype = ctypes.c_int
    xtst.XTestFakeMotionEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    xtst.XTestFakeButtonEvent.restype = ctypes.c_int
    xtst.XTestFakeButtonEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    x11.XKeysymToKeycode.restype = ctypes.c_ubyte
    x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    xtst.XTestFakeKeyEvent.restype = ctypes.c_int
    xtst.XTestFakeKeyEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_ulong,
    ]

    _X11_LIBRARIES = (x11, xtst)
    return _X11_LIBRARIES


def _root_point(window, widget, dx: float = 0.0, dy: float = 0.0) -> tuple[int, int]:
    """Center of ``widget`` in X11 root coordinates (for XTestFake*)."""
    import ctypes

    import gi

    gi.require_version("GdkX11", "4.0")
    gi.require_version("Graphene", "1.0")
    from gi.repository import GdkX11, Graphene

    x11, _xtst = _x11_libraries()
    display = x11.XOpenDisplay(None)
    assert display, "cannot open the X display"
    try:
        root = x11.XDefaultRootWindow(display)
        origin_x = ctypes.c_int()
        origin_y = ctypes.c_int()
        child = ctypes.c_ulong()
        surface = window.get_native().get_surface()
        x11.XTranslateCoordinates(
            display,
            GdkX11.X11Surface.get_xid(surface),
            root,
            0,
            0,
            ctypes.byref(origin_x),
            ctypes.byref(origin_y),
            ctypes.byref(child),
        )
        surface_x, surface_y = window.get_native().get_surface_transform()
        center = Graphene.Point().init(
            widget.get_width() / 2 + dx, widget.get_height() / 2 + dy
        )
        result = widget.compute_point(window, center)
        point = result[1] if isinstance(result, tuple) else result

        return (
            origin_x.value + int(surface_x + point.x),
            origin_y.value + int(surface_y + point.y),
        )
    finally:
        x11.XCloseDisplay(display)


def _fake_click(
    x: int,
    y: int,
    count: int = 1,
    button: int = 1,
    *,
    shift: bool = False,
) -> None:
    """Send real X11 button events (the pointer press path GTK handles)."""
    x11, xtst = _x11_libraries()
    display = x11.XOpenDisplay(None)
    assert display, "cannot open the X display"
    shift_keycode = x11.XKeysymToKeycode(display, 0xFFE1)  # XK_Shift_L
    try:
        screen = x11.XDefaultScreen(display)
        if shift:
            xtst.XTestFakeKeyEvent(display, shift_keycode, True, 0)
            x11.XFlush(display)
            _pump_seconds(0.05)
        xtst.XTestFakeMotionEvent(display, screen, x, y, 0)
        x11.XFlush(display)
        _pump_seconds(0.05)
        for _ in range(count):
            xtst.XTestFakeButtonEvent(display, button, True, 0)
            xtst.XTestFakeButtonEvent(display, button, False, 0)
            x11.XFlush(display)
            _pump_seconds(0.08)
    finally:
        if shift:
            xtst.XTestFakeKeyEvent(display, shift_keycode, False, 0)
            x11.XFlush(display)
        x11.XCloseDisplay(display)


def _details_label(window, text: str):
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    for widget in _walk(window):
        if (
            isinstance(widget, Gtk.Label)
            and widget.get_text() == text
            and "volna-dt-name" in widget.get_css_classes()
        ):
            return widget
    raise AssertionError(f"row {text!r} is not rendered")


@pytest.mark.slow
def test_real_double_click_opens_a_directory(gtk_display, tmp_path: Path) -> None:
    """The GTK gesture, not just ColumnView::activate: one click vs two."""
    (tmp_path / "child").mkdir()

    window = _main_window(tmp_path)
    try:
        window.present()
        _wait_for_listing(window, "child")
        _pump_seconds(0.2)

        status = _by_class(window, "volna-status")[0]
        _fake_click(*_root_point(window, status))
        _pump_seconds(0.3)

        x, y = _root_point(window, _details_label(window, "child"))

        _fake_click(x, y)
        _pump_seconds(0.4)
        assert window._active_tab.path == tmp_path

        _fake_click(x, y, count=2)
        _pump_seconds(0.8)
        assert window._active_tab.path == tmp_path / "child"
        assert _path_label(window) == str(tmp_path / "child")
    finally:
        _close(window)


def _window_menu(window):
    """The window menu Gtk.WindowHandle builds when no WM answers it."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    for widget in _walk(window):
        if not isinstance(widget, Gtk.PopoverMenu) or not widget.get_visible():
            continue
        # The fallback window menu is parented to the handle itself; an entry's
        # context menu also lives under the handle, but deeper in the tree.
        if isinstance(widget.get_parent(), Gtk.WindowHandle):
            return widget
    return None


def _entry_menu(window):
    """The text context menu of an entry, likewise a GtkPopoverMenu."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    for widget in _walk(window):
        if not isinstance(widget, Gtk.PopoverMenu) or not widget.get_visible():
            continue
        node = widget.get_parent()
        while node is not None:
            if isinstance(node, Gtk.Entry):
                return widget
            node = node.get_parent()
    return None


def _pointer_grabbed() -> bool:
    import gi

    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk

    display = Gdk.Display.get_default()
    seat = display.get_default_seat()
    return display.device_is_grabbed(seat.get_pointer())


def _header_controls(window) -> dict[str, object]:
    window_buttons = _by_class(window, "volna-win")
    assert len(window_buttons) == 3
    return {
        "main menu": window._toolbar.menu_button,
        "back": window._toolbar.back,
        "forward": window._toolbar.forward,
        "up": window._toolbar.up,
        "view": window._view_panel.trigger(),
        "path": window._path,
        "path pencil": window._path.edit_button,
        "minimize": window_buttons[0],
        "maximize": window_buttons[1],
        "close": window_buttons[2],
    }


def test_right_click_on_header_controls_keeps_the_window_menu_away(
    gtk_display, tmp_path: Path
) -> None:
    """Issue #20: only free header space is a title bar, controls are not."""
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)

        for name, control in _header_controls(window).items():
            x, y = _root_point(window, control)
            _fake_click(x, y, button=3)
            _pump_seconds(0.2)

            assert _window_menu(window) is None, name
            if name == "path":
                # The path field opens its own context menu (#21); an open
                # popover takes the pointer grab on purpose.
                assert window._path.context_menu.visible()
                window._path.context_menu.popdown()
                _pump_seconds(0.1)
            assert not _pointer_grabbed(), name
    finally:
        _close(window)


def test_right_click_on_the_view_trigger_does_not_eat_the_next_click(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)
        trigger = window._view_panel.trigger()

        x, y = _root_point(window, trigger)
        _fake_click(x, y, button=3)
        assert _window_menu(window) is None
        assert not _pointer_grabbed()

        _fake_click(x, y)
        _pump_seconds(0.3)
        assert window._view_panel.popover.get_visible()
    finally:
        _close(window)


def test_right_click_on_free_header_space_opens_the_window_menu(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)
        trigger = window._view_panel.trigger()

        # The 8 px gap between the view trigger and the path field.
        x, y = _root_point(window, trigger, dx=trigger.get_width() / 2 + 4)
        _fake_click(x, y, button=3)
        _pump_seconds(0.3)

        menu = _window_menu(window)
        assert menu is not None
        assert _pointer_grabbed()

        menu.popdown()
        _pump_seconds(0.2)
        assert not _pointer_grabbed()
    finally:
        _close(window)


def test_right_click_on_the_path_entry_keeps_its_own_menu(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.3)
        window._path.start_edit()
        _pump_seconds(0.3)

        x, y = _root_point(window, window._path.entry)
        _fake_click(x, y, button=3)
        _pump_seconds(0.3)

        assert _window_menu(window) is None
        assert _entry_menu(window) is not None
    finally:
        _close(window)


# -- interface scale ----------------------------------------------------------

_THEME_PX = 14.0  # the compact grid at 100 % (design/spec/02 §10)


def _load_theme(font_px: float):
    """Load ``theme.css`` plus the root font size the app sets at startup."""
    from gi.repository import Gdk, Gtk

    theme = Path(__file__).resolve().parents[1] / "src" / "volna" / "theme.css"
    providers = []
    for css in (
        theme.read_text(encoding="utf-8"),
        f".volna-window {{ font-size: {font_px}px; }}",
    ):
        provider = Gtk.CssProvider()
        provider.load_from_string(css)
        providers.append(provider)

    display = Gdk.Display.get_default()
    for provider in providers:
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    return display, providers


def _toolbar_height(tmp_path: Path, font_px: float) -> int:
    from gi.repository import Gtk

    display, providers = _load_theme(font_px)
    window = _main_window(tmp_path)
    try:
        window.present()
        toolbar = _by_class(window, "volna-toolbar")[0]
        assert _pump_until(lambda: toolbar.get_height() > 0)
        return toolbar.get_height()
    finally:
        _close(window)
        for provider in providers:
            Gtk.StyleContext.remove_provider_for_display(display, provider)


def test_interface_scale_comes_from_the_root_font(gtk_display, tmp_path: Path) -> None:
    """The stylesheet is one compact em grid; the root font selects the preset.

    ``main`` resolves the desktop scale into a root font size (14 px on a
    100 % desktop, 17.5 px on 125 %), so the same rules must render the compact
    and the design's wide chrome from that value alone.
    """
    assert _toolbar_height(tmp_path, _THEME_PX) == px(40)
    assert _toolbar_height(tmp_path, 17.5) == round(px(40) * 1.25)


def _gear_button(window: object) -> object:
    for widget in _walk(window):
        if widget.get_has_tooltip() and widget.get_tooltip_text() == "Настройки":
            return widget
    raise AssertionError("the settings gear button is missing")


def test_language_setting_is_saved_and_asks_for_restart(
    gtk_display, tmp_path: Path
) -> None:
    from volna.display import InterfaceLanguage, MemoryViewSettingsStore

    store = MemoryViewSettingsStore()
    window = _main_window(tmp_path, settings_store=store)
    try:
        window.present()
        _pump_seconds(0.1)
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        select = settings._language_select
        assert select.current is InterfaceLanguage.SYSTEM
        assert select.value.get_text() == "Системный"
        assert select.hint.get_text() == "Следовать языку системной локали."
        assert [
            label.get_text()
            for label in _by_class(select.list, "volna-select-item-name")
        ] == ["Системный", "Русский", "English"]
        assert "Новый язык применяется после перезапуска." in [
            label.get_text() for label in _by_class(settings, "volna-settings-hint")
        ]

        row = next(
            row for row, mode in select.rows.items() if mode is InterfaceLanguage.RU
        )
        select.list.emit("row-activated", row)
        _pump_seconds(0.05)

        assert store.load().language is InterfaceLanguage.RU
        assert window._language is InterfaceLanguage.RU
        assert _status_text(window) == "Язык интерфейса изменится после перезапуска."

        settings.close()
        _gear_button(window).emit("clicked")
        _pump_seconds(0.05)
        reopened = window._settings_window
        assert reopened is not None
        assert reopened._language_select.current is InterfaceLanguage.RU
    finally:
        _close(window)


def test_a_main_popup_dismisses_the_settings_window(
    gtk_display, tmp_path: Path
) -> None:
    """A popover grabs the seat, so a second toplevel cannot be clicked.

    The modeless settings window must not stay open under a main-window popup:
    clicks on it are swallowed by the grab and neither surface can be closed.
    """
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.1)
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        assert settings.get_visible()

        window._view_panel.open()
        _pump_seconds(0.1)

        assert window._view_panel.popover.get_visible()
        assert not settings.get_visible()
    finally:
        window._view_panel.close()
        _close(window)


def _theme_menu(settings: object) -> object:
    menus = _by_class(settings, "volna-theme-select")
    assert len(menus) == 1
    return menus[0]


def _theme_labels(settings: object) -> list[str]:
    return [label.get_text() for label in _by_class(settings, "volna-theme-item-name")]


def _theme_groups(settings: object) -> list[str]:
    return [label.get_text() for label in _by_class(settings, "volna-theme-group")]


def _choose_theme(settings: object, theme: object) -> None:
    for label in _by_class(settings, "volna-theme-item-name"):
        if label.get_text() == _(theme.label):
            row = label.get_parent().get_parent()
            settings._theme_list.emit("row-activated", row)
            return

    raise AssertionError(f"theme row for {theme.id!r} not found")


def _choose_mode(select: object, mode: object) -> None:
    for row, row_mode in select.rows.items():
        if row_mode is mode:
            select.list.emit("row-activated", row)
            return

    raise AssertionError(f"icon-mode row for {mode!r} not found")


def test_opening_settings_shows_the_theme_switch(gtk_display, tmp_path: Path) -> None:

    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.1)

        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        assert settings.get_visible()
        menu = _theme_menu(settings)
        dark = [_(theme.label) for theme in THEMES if theme.is_dark]
        light = [_(theme.label) for theme in THEMES if not theme.is_dark]
        assert _theme_labels(settings) == dark + light
        assert _theme_groups(settings) == ["Тёмные", "Светлые"]

        # The captions split the list; they are not palettes to pick.
        groups = _by_class(settings, "volna-theme-group-row")
        assert [row.get_activatable() for row in groups] == [False, False]

        assert settings._theme_name.get_text() == _(DEFAULT_THEME.label)
        assert menu.get_popover() is not None
        assert not settings._theme_popover.get_visible()

        # «Тёмная» is our own palette: there is no source to attribute.
        source = _by_class(settings, "volna-theme-source")[0]
        assert not source.get_visible()
    finally:
        _close(window)


def test_low_space_threshold_is_configurable_and_reaches_the_device_list(
    gtk_display, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The settings choice persists and repaints the device rows immediately."""
    from volna import sections as sections_module
    from volna.devices import DeviceEntry, DeviceList
    from volna.display import MemoryViewSettingsStore

    gib = 1024**3
    device = DeviceEntry(Path("/mnt/card"), "card", 85.0, 85 * gib, 15 * gib, 100 * gib)
    monkeypatch.setattr(
        "volna.devices.section.read_devices", lambda: DeviceList((device,))
    )
    monkeypatch.setattr("volna.devices.section.read_mounted_volumes", lambda: ())
    monkeypatch.setattr(sections_module, "read_volumes", lambda: ())
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: ())

    store = MemoryViewSettingsStore()
    window = _main_window(tmp_path, settings_store=store)
    try:
        window.present()
        _pump_seconds(0.1)

        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)
        settings = window._settings_window
        assert settings is not None
        select = settings._low_space_select
        assert [
            label.get_text()
            for label in _by_class(select.list, "volna-select-item-name")
        ] == [threshold.label for threshold in LOW_SPACE_THRESHOLDS]
        assert select.value.get_text() == LowSpaceThreshold.TEN.label

        _choose_mode(select, LowSpaceThreshold.FIFTY)
        _pump_seconds(0.1)

        # The choice rebuilds the rows: 15 GiB free is low at a 50 GiB
        # threshold, and the hint states the new rule.
        labels = _by_class(
            window._left.sections["devices"].panel.widget, "volna-device-free-space"
        )
        assert [label.get_text() for label in labels] == ["15,0 ГиБ"]
        assert [label.has_css_class("is-low") for label in labels] == [True]
        assert "не больше 50 ГиБ" in select.hint.get_text()
        assert store.load().low_space_gib == 50
        assert select.value.get_text() == LowSpaceThreshold.FIFTY.label

        # Reopening the settings window shows the stored choice.
        window._settings_window.close()
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)
        assert window._settings_window._low_space_select.value.get_text() == (
            LowSpaceThreshold.FIFTY.label
        )
    finally:
        _close(window)


def test_settings_window_has_appearance_behavior_and_places_tabs(
    gtk_display, tmp_path: Path
) -> None:
    """Each scope has its own tab: appearance, startup and the long «Места»."""
    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.1)
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        tabs = settings._settings_tabs
        assert [page.get_title() for page in tabs.get_pages()] == [
            "Оформление",
            "Поведение",
            "Места",
            "Папки",
        ]
        assert settings._settings_switcher.get_stack() is tabs
        assert settings._settings_switcher.get_visible()

        # The appearance tab is shown first; the places switches are mapped
        # only after switching to their tab.
        assert tabs.get_visible_child_name() == "appearance"
        assert settings._theme_menu.get_mapped()
        assert not settings._place_checks["home"].get_mapped()

        tabs.set_visible_child_name("places")
        _pump_seconds(0.05)

        assert tabs.get_visible_child_name() == "places"
        assert settings._place_checks["home"].get_mapped()
        assert not settings._theme_menu.get_mapped()

        # The modeless window keeps the chosen tab when it is reopened.
        settings.close()
        _gear_button(window).emit("clicked")
        _pump_seconds(0.05)
        reopened = window._settings_window
        assert reopened is not None
        assert reopened._settings_tabs.get_visible_child_name() == "places"
    finally:
        _close(window)


def test_switching_to_light_theme_applies_and_persists(
    gtk_display, tmp_path: Path
) -> None:
    """One selection is the whole switch: it applies at once and is stored."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.appearance import ThemeManager
    from volna.display import MemoryViewSettingsStore

    store = MemoryViewSettingsStore()
    manager = ThemeManager()
    window = _main_window(tmp_path, settings_store=store, theme_manager=manager)
    try:
        window.present()
        _pump_seconds(0.1)
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        settings._theme_menu.set_active(True)
        _pump_seconds(0.05)
        assert settings._theme_popover.get_visible()

        _choose_theme(settings, THEMES_BY_ID["light"])
        _pump_seconds(0.05)
        assert not settings._theme_popover.get_visible()

        assert window._theme is THEMES_BY_ID["light"]
        assert manager.theme is THEMES_BY_ID["light"]
        assert store.load().theme is THEMES_BY_ID["light"]
        gtk_settings = Gtk.Settings.get_default()
        assert gtk_settings is not None
        assert gtk_settings.get_property("gtk-application-prefer-dark-theme") is False

        # Closing and reopening the settings window shows the stored choice.
        window._settings_window.close()
        _gear_button(window).emit("clicked")
        _pump_seconds(0.05)
        reopened = window._settings_window
        assert reopened is not None
        assert reopened._theme is THEMES_BY_ID["light"]
        assert reopened._theme_name.get_text() == _(THEMES_BY_ID["light"].label)
    finally:
        _close(window)
        manager.apply(DEFAULT_THEME)


def test_an_inspired_palette_shows_its_source(gtk_display, tmp_path: Path) -> None:
    """A palette after an Omarchy theme names and links where it came from."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.appearance import ThemeManager
    from volna.display import MemoryViewSettingsStore

    store = MemoryViewSettingsStore()
    manager = ThemeManager()
    window = _main_window(tmp_path, settings_store=store, theme_manager=manager)
    try:
        window.present()
        _pump_seconds(0.1)
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        _choose_theme(settings, THEMES_BY_ID["bebop"])
        _pump_seconds(0.05)

        source = THEMES_BY_ID["bebop"].source
        assert source is not None
        assert window._theme is THEMES_BY_ID["bebop"]
        assert manager.theme is THEMES_BY_ID["bebop"]
        assert store.load().theme is THEMES_BY_ID["bebop"]
        gtk_settings = Gtk.Settings.get_default()
        assert gtk_settings is not None
        assert gtk_settings.get_property("gtk-application-prefer-dark-theme") is True

        row = _by_class(settings, "volna-theme-source")[0]
        assert row.get_visible()
        link = _by_class(settings, "volna-theme-source-link")[0]
        assert link.get_uri() == source.url
        assert link.get_label() == _(THEMES_BY_ID["bebop"].label)
        author = _by_class(settings, "volna-theme-source-author")[0]
        assert author.get_text() == f"— {source.author}"
    finally:
        _close(window)
        manager.apply(DEFAULT_THEME)


def _hex(colour: tuple[int, int, int]) -> str:
    return f"#{colour[0]:02x}{colour[1]:02x}{colour[2]:02x}"


def test_reopening_settings_after_the_close_button_renders_again(
    gtk_display, x11_pixels, tmp_path: Path
) -> None:
    """The gear must show a working settings window again after the user closes it.

    The window is modeless, so the user closes it with the title-bar button and
    later reopens it with the gear. A plain ``Gtk.Window`` is destroyed by that
    button (``hide-on-close`` defaults to false); presenting the destroyed object
    afterwards leaves it in an inconsistent state: it reports itself visible and
    has a surface, but every pixel stays black. No widget property shows that,
    so the check reads what the window actually paints.
    """
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.1)

        _gear_button(window).emit("clicked")
        _pump_seconds(0.3)
        first = window._settings_window
        assert first is not None
        assert first.get_visible()
        first_surface = first.get_surface()
        assert first_surface is not None, "the settings window has no surface"
        first_colours = x11_pixels(first_surface)
        background = first_colours.most_common(1)[0][0]
        assert background != (0, 0, 0), (
            "the first settings window is painted black: "
            f"{[_hex(colour) for colour, _ in first_colours.most_common(3)]}"
        )

        # Gtk.Window.close() is the request the title-bar close button makes.
        Gtk.Window.close(first)
        _pump_seconds(0.3)
        assert not first.get_visible(), "the close button did not close the window"

        _gear_button(window).emit("clicked")
        _pump_seconds(0.3)
        reopened = window._settings_window
        assert reopened is not None
        assert reopened.get_visible()
        surface = reopened.get_surface()
        assert surface is not None, "the reopened settings window has no surface"

        colours = x11_pixels(surface)
        dominant = colours.most_common(1)[0][0]
        assert dominant == background, (
            f"the reopened settings window is painted {_hex(dominant)}, "
            f"not {_hex(background)}; its colours are "
            f"{[_hex(colour) for colour, _ in colours.most_common(3)]}"
        )
    finally:
        _close(window)


def _dialog_button(root: object, label: str):
    for widget in _walk(root):
        if widget.has_css_class("volna-preset-dialog-button") and (
            widget.get_label() == label
        ):
            return widget
    raise AssertionError(f"dialog button {label!r} not found")


def test_trash_rail_opens_the_virtual_location(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState
    from volna.trash import TRASH_LOCATION, TRASH_URI

    start = tmp_path / "start"
    start.mkdir()
    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "deleted.txt").write_text("x")

    window = _main_window(start, trash_uri=trash.as_uri())
    try:
        window.present()
        _pump_seconds(0.2)

        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)

        assert tab.path == TRASH_LOCATION
        assert tab.location_label == TRASH_URI
        assert _path_label(window) == TRASH_URI
        assert tab.title == "Корзина"
        assert tab.icon_name == "trash"
        assert not window._toolbar.up.get_sensitive()
        before_up = len(tab.history_entries)
        assert not tab.go_up()
        assert tab.path == TRASH_LOCATION
        assert len(tab.history_entries) == before_up
        assert window._left.section == "places"
        assert window._rail.places.has_css_class("is-active")
        assert not window._trash.rail_button.has_css_class("is-active")
        assert [entry.name for entry in tab.model.entries()] == ["deleted.txt"]
        assert not window._status_free.get_visible()
        assert not window._status_device.get_visible()
        assert window._trash.restore_all_button.get_visible()
        assert window._trash.restore_all_button.get_sensitive()
        assert window._trash.empty_button.get_visible()
        assert window._trash.empty_button.get_sensitive()

        before = len(tab.history_entries)
        window._trash.rail_button.emit("clicked")
        assert len(tab.history_entries) == before

        window._toolbar.back.emit("clicked")
        assert window._active_tab.path == start
        assert not window._trash.restore_all_button.get_visible()
        assert not window._trash.empty_button.get_visible()
    finally:
        _close(window)


def test_trash_path_edit_accepts_the_uri_and_leaves_it(
    gtk_display, tmp_path: Path
) -> None:
    from volna.trash import TRASH_LOCATION, TRASH_URI

    start = tmp_path / "start"
    start.mkdir()
    trash = tmp_path / "trash"
    trash.mkdir()

    window = _main_window(start, trash_uri=trash.as_uri())
    try:
        window._trash.rail_button.emit("clicked")
        assert window._active_tab.path == TRASH_LOCATION

        window._path.start_edit()
        assert window._path.entry.get_text() == TRASH_URI
        window._path.entry.set_text(str(start))
        window._path.entry.emit("activate")
        assert window._active_tab.path == start

        window._path.start_edit()
        window._path.entry.set_text(TRASH_URI)
        window._path.entry.emit("activate")
        assert window._active_tab.path == TRASH_LOCATION
    finally:
        _close(window)


def test_trash_scan_error_uses_the_trash_status(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState
    from volna.trash import TRASH_LOCATION

    window = _main_window(tmp_path, trash_uri=(tmp_path / "missing").as_uri())
    try:
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.ERROR)
        assert tab.path == TRASH_LOCATION
        assert _status_text(window) == "Не удалось прочитать корзину"
    finally:
        _close(window)


def test_restore_all_confirms_and_restores_every_item(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.operations import OperationState
    from volna.trash.restore import RestoreOutcome, RestoreResult

    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a")
    (trash / "b.txt").write_text("b")
    (trash / ".hidden").write_text("h")

    calls = []

    def restorer(targets):
        calls.append(tuple(targets))
        return tuple(
            RestoreResult(target, RestoreOutcome.RESTORED) for target in targets
        )

    window = _main_window(tmp_path, trash_uri=trash.as_uri(), restorer=restorer)
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)

        for entry in tab.model.all_entries():
            entry.origin = str(tmp_path / "restored" / entry.name)

        window._trash.restore_all_button.emit("clicked")
        assert window._trash.restore_dialog.is_open
        text = _by_class(
            window._trash.restore_dialog.widget, "volna-preset-dialog-text"
        )[0]
        assert "Будет восстановлено объектов: 3" in text.get_text()
        assert "скрытых: 1" in text.get_text()
        assert 'weight="600"' in text.get_label()
        assert ">3</span>" in text.get_label()

        _dialog_button(window._trash.restore_dialog.widget, "Восстановить всё").emit(
            "clicked"
        )
        assert _pump_until(lambda: len(calls) == 3)
        assert {target.name for call in calls for target in call} == {
            "a.txt",
            "b.txt",
            ".hidden",
        }
        assert _pump_until(lambda: _status_text(window) == "Восстановлено: 3")
        assert not window._trash.restore_dialog.is_open
        operations = window._operations_panel.rows
        assert len(operations) == 1
        assert operations[0].operation.state is OperationState.DONE
        assert operations[0].operation.title == "Восстановление: 3 объекта"
        assert operations[0]._status.get_text() == "Готово"
    finally:
        _close(window)


def test_context_menu_restores_one_item(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState
    from volna.operations import OperationState
    from volna.trash.restore import RestoreOutcome, RestoreResult

    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a")

    calls = []

    def restorer(targets):
        calls.append(tuple(targets))
        return tuple(
            RestoreResult(target, RestoreOutcome.RESTORED) for target in targets
        )

    window = _main_window(tmp_path, trash_uri=trash.as_uri(), restorer=restorer)
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        _pump_seconds(0.2)

        entry = tab.model.entries()[0]
        entry.origin = str(tmp_path / "restored" / entry.name)
        item = tab._item(entry)
        _select_items(tab, entry.name)
        assert tab._on_item_context(item, 10.0, 10.0)
        assert tab._context_popover is not None
        assert _pump_until(lambda: tab._context_popover.get_visible())

        menu = _by_class(tab._context_popover, "volna-menu-item")
        assert len(menu) == 1
        assert _pump_until(lambda: menu[0].get_child().get_text() == "Восстановить")
        menu[0].emit("clicked")
        _pump_seconds(0.2)

        assert window._trash.restore_dialog.is_open
        text = _by_class(
            window._trash.restore_dialog.widget, "volna-preset-dialog-text"
        )[0]
        assert str(tmp_path / "restored" / "a.txt") in text.get_text()
        assert 'font_family="monospace"' in text.get_label()
        _dialog_button(window._trash.restore_dialog.widget, "Восстановить").emit(
            "clicked"
        )
        assert _pump_until(lambda: bool(calls))
        assert calls[0][0].name == "a.txt"
        assert _pump_until(lambda: _status_text(window) == "Восстановлено: a.txt")
        operations = window._operations_panel.rows
        assert len(operations) == 1
        assert operations[0].operation.state is OperationState.DONE
        assert operations[0].operation.title == "Восстановление a.txt"
        assert operations[0]._status.get_text() == "Готово"
    finally:
        _close(window)


def test_a_second_restore_waits_in_the_operations_queue(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.operations import OperationState
    from volna.trash.restore import RestoreOutcome, RestoreResult, RestoreTarget

    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a")
    (trash / "b.txt").write_text("b")
    calls: list[str] = []
    release_first = threading.Event()
    release_second = threading.Event()

    def restorer(targets):
        name = targets[0].name
        calls.append(name)
        (release_first if len(calls) == 1 else release_second).wait(5)
        return tuple(
            RestoreResult(target, RestoreOutcome.RESTORED) for target in targets
        )

    window = _main_window(tmp_path, trash_uri=trash.as_uri(), restorer=restorer)
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)

        targets = tuple(
            RestoreTarget(
                uri=(trash / name).as_uri(),
                name=name,
                origin=str(tmp_path / "restored" / name),
            )
            for name in ("a.txt", "b.txt")
        )
        window._trash.start_restore((targets[0],))
        window._trash.start_restore((targets[1],))

        assert _pump_until(lambda: len(window._operations_panel.rows) == 2)
        second, first = window._operations_panel.rows  # новее выше
        assert first.operation.state is OperationState.RUNNING
        assert second.operation.state is OperationState.QUEUED
        assert second._status.get_text() == "В очереди"
        assert calls == ["a.txt"]

        release_first.set()
        assert _pump_until(lambda: first.operation.state is OperationState.DONE)
        assert _pump_until(lambda: second.operation.state is OperationState.RUNNING)
        assert calls == ["a.txt", "b.txt"]

        release_second.set()
        assert _pump_until(lambda: second.operation.state is OperationState.DONE)
        assert second._status.get_text() == "Готово"
    finally:
        release_first.set()
        release_second.set()
        _close(window)


def test_restore_cancel_does_not_run(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState

    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a")
    calls = []

    def restorer(targets):
        calls.append(tuple(targets))
        return ()

    window = _main_window(tmp_path, trash_uri=trash.as_uri(), restorer=restorer)
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        for entry in tab.model.all_entries():
            entry.origin = str(tmp_path / "restored" / entry.name)

        window._trash.restore_all_button.emit("clicked")
        assert window._trash.restore_dialog.is_open
        _dialog_button(window._trash.restore_dialog.widget, "Отмена").emit("clicked")
        assert not window._trash.restore_dialog.is_open
        _pump_seconds(0.2)
        assert calls == []
    finally:
        _close(window)


def test_restore_all_without_origins_disables_confirm(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState

    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a")

    window = _main_window(tmp_path, trash_uri=trash.as_uri())
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)

        window._trash.restore_all_button.emit("clicked")
        assert window._trash.restore_dialog.is_open
        text = _by_class(
            window._trash.restore_dialog.widget, "volna-preset-dialog-text"
        )[0]
        assert "Без корректного исходного пути: 1" in text.get_text()
        confirm = _dialog_button(
            window._trash.restore_dialog.widget, "Восстановить всё"
        )
        assert not confirm.get_sensitive()
        window._trash.restore_dialog.cancel()
    finally:
        _close(window)


def _remove_trash_contents(trash: Path) -> tuple:
    """Delete the test trash and describe what the emptier removed."""
    import shutil

    from volna.trash.empty import EmptyOutcome, EmptyResult, EmptyTarget

    paths = list(trash.iterdir())
    results = tuple(
        EmptyResult(
            EmptyTarget(path.as_uri(), path.name),
            EmptyOutcome.REMOVED,
        )
        for path in paths
    )
    for path in paths:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    return results


def test_trash_rail_icon_probes_on_startup(gtk_display, tmp_path: Path) -> None:
    start = tmp_path / "start"
    start.mkdir()
    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "deleted.txt").write_text("x")
    calls = []

    def probe(uri):
        calls.append(uri)
        return True

    window = _main_window(start, trash_uri=trash.as_uri(), trash_probe=probe)
    try:
        window.present()
        assert _pump_until(lambda: _trash_icon_name(window) == "trash-full.svg")
        assert calls == [trash.as_uri()]
    finally:
        _close(window)


def test_trash_rail_icon_follows_a_monitor_change(gtk_display, tmp_path: Path) -> None:
    start = tmp_path / "start"
    start.mkdir()
    trash = tmp_path / "trash"
    trash.mkdir()
    calls = []

    def probe(uri):
        calls.append(uri)
        return any(trash.iterdir())

    window = _main_window(start, trash_uri=trash.as_uri(), trash_probe=probe)
    try:
        window.present()
        assert _pump_until(lambda: calls)
        assert _trash_icon_name(window) == "trash.svg"

        (trash / "deleted.txt").write_text("x")
        assert _pump_until(lambda: _trash_icon_name(window) == "trash-full.svg")
        assert _trash_icon_name(window) == "trash-full.svg"
    finally:
        _close(window)


def test_empty_trash_confirms_and_removes_every_item(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.operations import OperationState

    start = tmp_path / "start"
    start.mkdir()
    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a")
    (trash / ".hidden").write_text("h")
    (trash / "folder").mkdir()

    calls = []

    def emptier(uri):
        calls.append(uri)
        return _remove_trash_contents(trash)

    window = _main_window(start, trash_uri=trash.as_uri(), emptier=emptier)
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        assert _trash_icon_name(window) == "trash-full.svg"

        window._trash.empty_button.emit("clicked")
        assert window._trash.empty_dialog.is_open
        text = _by_class(window._trash.empty_dialog.widget, "volna-preset-dialog-text")[
            0
        ]
        assert "безвозвратно" in text.get_text()
        assert "нельзя отменить" in text.get_text()
        confirm = _dialog_button(window._trash.empty_dialog.widget, "Очистить корзину")
        assert confirm.has_css_class("is-danger")

        confirm.emit("clicked")
        assert _pump_until(lambda: bool(calls))
        assert calls == [trash.as_uri()]
        assert _pump_until(lambda: _status_text(window) == "Корзина очищена: 3")
        assert _pump_until(
            lambda: tab.model.state is ScanState.READY and not tab.model.all_entries()
        )
        assert not window._trash.empty_dialog.is_open
        assert not window._trash.empty_button.get_sensitive()
        assert _pump_until(lambda: _trash_icon_name(window) == "trash.svg")
        operations = window._operations_panel.rows
        assert len(operations) == 1
        assert operations[0].operation.state is OperationState.DONE
        assert operations[0].operation.title == "Очистка корзины"
        assert operations[0]._status.get_text() == "Готово"
    finally:
        _close(window)


def test_empty_trash_cancel_does_not_run(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState

    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a")
    calls = []

    def emptier(uri):
        calls.append(uri)
        return ()

    window = _main_window(tmp_path, trash_uri=trash.as_uri(), emptier=emptier)
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)

        window._trash.empty_button.emit("clicked")
        assert window._trash.empty_dialog.is_open
        _dialog_button(window._trash.empty_dialog.widget, "Отмена").emit("clicked")
        assert not window._trash.empty_dialog.is_open
        _pump_seconds(0.2)
        assert calls == []
    finally:
        _close(window)


def test_trash_menu_empties_from_another_tab(gtk_display, tmp_path: Path) -> None:
    start = tmp_path / "start"
    start.mkdir()
    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a")
    calls = []

    def emptier(uri):
        calls.append(uri)
        return _remove_trash_contents(trash)

    window = _main_window(start, trash_uri=trash.as_uri(), emptier=emptier)
    try:
        window.present()
        _pump_seconds(0.2)
        assert window._active_tab is not None
        assert window._active_tab.path == start

        window._trash.open_menu()
        assert _pump_until(lambda: window._trash.menu.get_visible())
        labels = [
            item.get_child().get_text()
            for item in _by_class(window._trash.menu, "volna-menu-item")
        ]
        assert labels == ["Открыть корзину", "Очистить корзину"]

        empty_item = _by_class(window._trash.menu, "volna-menu-item")[1]
        empty_item.emit("clicked")
        _pump_seconds(0.2)
        assert window._trash.empty_dialog.is_open
        _dialog_button(window._trash.empty_dialog.widget, "Очистить корзину").emit(
            "clicked"
        )

        assert _pump_until(lambda: bool(calls))
        assert _pump_until(lambda: _status_text(window) == "Корзина очищена: 1")
        assert window._active_tab.path == start
        assert _pump_until(lambda: not any(trash.iterdir()))
    finally:
        _close(window)


def test_empty_trash_failure_keeps_the_status_note(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState

    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a")

    def emptier(_uri):
        raise RuntimeError("gvfs is gone")

    window = _main_window(tmp_path, trash_uri=trash.as_uri(), emptier=emptier)
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)

        window._trash.empty_button.emit("clicked")
        _dialog_button(window._trash.empty_dialog.widget, "Очистить корзину").emit(
            "clicked"
        )

        assert _pump_until(
            lambda: _status_text(window) == "Не удалось очистить корзину"
        )
        assert window._trash.empty_dialog.is_open is False
    finally:
        _close(window)


def test_a_failed_launch_lands_in_the_journal(gtk_display, tmp_path: Path) -> None:
    from volna.journal import Journal, Level, MemoryJournalStore
    from volna.launch import LaunchKind, LaunchResult

    journal = Journal(MemoryJournalStore())

    def failing(_path: Path, _directory: Path) -> LaunchResult:
        return LaunchResult(LaunchKind.OPEN_FAILED, "no default application")

    window = _main_window(tmp_path, launcher=failing, journal=journal)
    try:
        window.present()
        _pump_seconds(0.3)
        target = tmp_path / "report.pdf"
        target.write_text("x", encoding="utf-8")

        window._on_file_activated(target, tmp_path)

        events = journal.events()
        assert len(events) == 1
        assert events[0].level is Level.ERROR
        assert events[0].source == "launch"
        assert events[0].message == "Не удалось открыть: report.pdf"
        assert events[0].detail == f"{target}: no default application"

        assert window._bottom.clear_button.get_visible()
        window._bottom.tab_buttons["journal"].emit("clicked")
        _pump_seconds(0.2)

        panel = window._journal_panel
        assert window._bottom.stack.get_visible_child_name() == "journal"
        assert panel.controls.get_visible()
        assert not window._bottom.clear_button.get_visible()
        assert panel._rows.get_n_items() == 1
        assert panel._count_label.get_text() == "1 событие · 1 ошибка"

        window._bottom.toggle.emit("clicked")
        _pump_seconds(0.2)
        assert not panel.controls.get_visible()
        assert not window._bottom.clear_button.get_visible()
        window._bottom.toggle.emit("clicked")
        _pump_seconds(0.2)
        assert panel.controls.get_visible()

        window._bottom.toggle.emit("clicked")
        _pump_seconds(0.2)
        assert not window._bottom.open
        window._bottom.tab_buttons["journal"].emit("clicked")
        _pump_seconds(0.2)
        assert window._bottom.open
        assert panel.controls.get_visible()

        window._bottom.tab_buttons["ops"].emit("clicked")
        _pump_seconds(0.2)
        assert not panel.controls.get_visible()
        assert window._bottom.clear_button.get_visible()
        assert window._bottom.stack.get_visible_child_name() == "ops"
    finally:
        _close(window)


def test_startup_settings_issues_are_journaled(gtk_display, tmp_path: Path) -> None:
    from volna.journal import Journal, Level, MemoryJournalStore

    journal = Journal(MemoryJournalStore())
    window = _main_window(
        tmp_path,
        journal=journal,
        startup_issues=("Файл настроек повреждён",),
    )
    try:
        events = journal.events()
        assert len(events) == 1
        assert events[0].level is Level.WARNING
        assert events[0].source == "settings"
        assert events[0].message == "Файл настроек повреждён"
    finally:
        _close(window)


def test_a_directory_read_error_is_journaled(gtk_display, tmp_path: Path) -> None:
    import os

    from volna.journal import Journal, Level, MemoryJournalStore

    if os.getuid() == 0:
        pytest.skip("root reads any directory")

    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    journal = Journal(MemoryJournalStore())
    window = _main_window(locked, journal=journal)
    try:
        window.present()
        assert _pump_until(
            lambda: any(event.source == "scan" for event in journal.events())
        )

        event = next(event for event in journal.events() if event.source == "scan")
        assert event.level is Level.ERROR
        assert event.message == f"Не удалось прочитать каталог: {locked}"
        assert event.detail
    finally:
        locked.chmod(0o700)
        _close(window)


def test_clearing_the_journal_from_the_header(gtk_display, tmp_path: Path) -> None:
    from volna.journal import Journal, Level, MemoryJournalStore

    journal = Journal(MemoryJournalStore())
    journal.record(Level.WARNING, "settings", "Не удалось сохранить пресеты")
    window = _main_window(tmp_path, journal=journal)
    try:
        window.present()
        _pump_seconds(0.2)
        window._bottom.tab_buttons["journal"].emit("clicked")
        _pump_seconds(0.2)

        panel = window._journal_panel
        panel._clear.emit("clicked")
        assert panel._dialog.is_open
        panel._dialog._confirm.emit("clicked")
        _pump_seconds(0.2)

        assert [event.message for event in journal.events()] == ["Журнал очищен"]
        assert panel._rows.get_n_items() == 1
    finally:
        _close(window)


def test_successful_opens_and_runs_are_not_journaled(
    gtk_display, tmp_path: Path
) -> None:
    from volna.journal import Journal, MemoryJournalStore
    from volna.launch import LaunchKind, LaunchResult

    journal = Journal(MemoryJournalStore())
    outcomes = [LaunchResult(LaunchKind.OPENED), LaunchResult(LaunchKind.RAN)]

    def happy(_path: Path, _directory: Path) -> LaunchResult:
        return outcomes.pop(0)

    window = _main_window(tmp_path, launcher=happy, journal=journal)
    try:
        window.present()
        _pump_seconds(0.2)
        target = tmp_path / "report.pdf"
        target.write_text("x", encoding="utf-8")

        window._on_file_activated(target, tmp_path)
        window._on_file_activated(target, tmp_path)

        assert journal.events() == ()
    finally:
        _close(window)


def test_the_journal_context_menu_opens_on_a_real_right_click(
    gtk_display, tmp_path: Path
) -> None:
    from volna.journal import Journal, Level, MemoryJournalStore

    journal = Journal(MemoryJournalStore())
    journal.record(Level.ERROR, "launch", "Не удалось открыть: report.pdf", "boom")
    window = _main_window(tmp_path, journal=journal)
    try:
        window.present()
        _pump_seconds(0.3)
        window._bottom.tab_buttons["journal"].emit("clicked")
        _pump_seconds(0.3)

        rows = _by_class(window, "volna-journal-row")
        assert rows
        x, y = _root_point(window, rows[0])
        _fake_click(x, y, button=3)
        _pump_seconds(0.3)

        panel = window._journal_panel
        assert panel._context_menu.is_open
        popover = panel._context_menu.popover
        assert popover is not None
        labels = _by_class(popover, "volna-menu-label")
        assert [label.get_text() for label in labels] == ["Копировать"]
    finally:
        window._journal_panel._context_menu.close()
        _close(window)


def _ready_tab(window: object):
    from volna.core import ScanState

    tab = window._active_tab
    assert tab is not None
    assert _pump_until(lambda: tab.model.state is ScanState.READY)
    return tab


def _entry_item(tab: object, name: str):
    entry = next(entry for entry in tab.model.entries() if entry.name == name)
    return tab._item(entry)


def _select_items(tab: object, *names: str) -> None:
    """Put the named entries into the tab's selection, as clicks would."""
    from volna.views.base import ItemPress

    for index, name in enumerate(names):
        tab._on_item_pressed(ItemPress(_entry_item(tab, name), ctrl=index > 0))


def _item_menu_labels(tab: object) -> list[str]:
    assert tab._context_popover is not None
    assert _pump_until(lambda: tab._context_popover.get_visible())
    buttons = _by_class(tab._context_popover, "volna-menu-item")
    return [button.get_child().get_text() for button in buttons]


def _item_menu_button(tab: object, label: str):
    """The row menu's item that reads ``label``, whatever its position."""
    buttons = _by_class(tab._context_popover, "volna-menu-item")
    for button in buttons:
        if button.get_child().get_text() == label:
            return button

    raise AssertionError(
        f"no row menu item {label!r} in "
        f"{[button.get_child().get_text() for button in buttons]}"
    )


def test_context_menu_opens_a_file_and_moves_it_to_the_trash(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import Event, ScanState
    from volna.files.delete import DeleteKind, DeleteResult
    from volna.launch import LaunchKind, LaunchResult

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    opened: list[tuple[Path, Path]] = []
    calls: list[tuple[tuple[object, ...], Path, bool]] = []

    def launcher(path: Path, directory: Path) -> LaunchResult:
        opened.append((path, directory))
        return LaunchResult(LaunchKind.OPENED)

    def deleter(targets, directory, permanent):
        calls.append((tuple(targets), directory, permanent))
        for target in targets:
            target.path.unlink()
        return tuple(DeleteResult(target, DeleteKind.TRASHED) for target in targets)

    window = _main_window(tmp_path, launcher=launcher, deleter=deleter)
    try:
        window.present()
        tab = _ready_tab(window)
        item = _entry_item(tab, "a.txt")
        _select_items(tab, "a.txt")
        states: list[object] = []
        tab.model.subscribe(Event.SCAN_STATE, lambda state, _gen: states.append(state))

        assert tab._on_item_context(item, 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Переименовать…",
            "Удалить",
        ]
        _item_menu_button(tab, "Открыть").emit("clicked")
        _pump_seconds(0.1)
        assert opened == [(tmp_path / "a.txt", tmp_path)]

        assert tab._on_item_context(item, 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Переименовать…",
            "Удалить",
        ]
        _item_menu_button(tab, "Удалить").emit("clicked")

        assert _pump_until(lambda: bool(calls))
        targets, directory, permanent = calls[0]
        assert [target.name for target in targets] == ["a.txt"]
        assert directory == tmp_path
        assert permanent is False
        assert _pump_until(lambda: _status_text(window) == "В корзину: a.txt")
        # A rescan would clear and refill the view; the delete updates the
        # loaded model instead, so a large listing does not blink.
        assert ScanState.SCANNING not in states
    finally:
        _close(window)


def test_shift_context_menu_deletes_permanently_after_confirmation(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files.delete import DeleteKind, DeleteResult

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    calls: list[tuple[tuple[object, ...], Path, bool]] = []

    def deleter(targets, directory, permanent):
        calls.append((tuple(targets), directory, permanent))
        for target in targets:
            target.path.unlink()
        return tuple(DeleteResult(target, DeleteKind.REMOVED) for target in targets)

    window = _main_window(tmp_path, deleter=deleter)
    try:
        window.present()
        tab = _ready_tab(window)
        item = _entry_item(tab, "a.txt")
        _select_items(tab, "a.txt")

        assert tab._on_item_context(item, 10.0, 10.0, shift=True)
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Переименовать…",
            "Удалить безвозвратно",
        ]
        _item_menu_button(tab, "Удалить безвозвратно").emit("clicked")
        _pump_seconds(0.1)

        assert window._deletes.dialog.is_open
        text = _by_class(window._deletes.dialog.widget, "volna-preset-dialog-text")[0]
        assert "безвозвратно" in text.get_text()
        assert "нельзя отменить" in text.get_text()
        _dialog_button(window._deletes.dialog.widget, "Отмена").emit("clicked")
        _pump_seconds(0.1)
        assert calls == []

        assert tab._on_item_context(item, 10.0, 10.0, shift=True)
        _item_menu_button(tab, "Удалить безвозвратно").emit("clicked")
        _pump_seconds(0.1)
        _dialog_button(window._deletes.dialog.widget, "Удалить").emit("clicked")

        assert _pump_until(lambda: bool(calls))
        assert calls[0][2] is True
        assert _pump_until(lambda: _status_text(window) == "Удалено: a.txt")
    finally:
        _close(window)


def test_a_context_menu_in_the_trash_selects_its_target(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.display import ViewMode
    from volna.selection import Selection

    trash = tmp_path / "trash"
    trash.mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (trash / name).write_text(name, encoding="utf-8")

    window = _main_window(tmp_path, trash_uri=trash.as_uri())
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)

        for mode in (ViewMode.DETAILS, ViewMode.ICONS, ViewMode.COLUMNS):
            tab.update_view_settings(view_mode=mode)
            assert _pump_until(lambda mode=mode: tab.view_mode is mode)
            _pump_seconds(0.2)
            entries = {entry.name: entry for entry in tab.model.entries()}
            first, second, third = entries["a.txt"], entries["b.txt"], entries["c.txt"]
            _select_items(tab, first.name, second.name)
            assert tab.selected_paths == frozenset({first.path, second.path})

            assert tab._on_item_context(tab._item(third), 10.0, 10.0), mode
            assert tab.selection == Selection().clicked(third.path), mode
            assert _item_menu_labels(tab) == ["Восстановить"], mode
            tab._popdown_item_menu()
            _pump_seconds(0.1)

            _select_items(tab, first.name, second.name, third.name)
            assert tab._on_item_context(tab._item(first), 10.0, 10.0), mode
            assert tab.selected_paths == frozenset(
                {first.path, second.path, third.path}
            ), mode
            assert _item_menu_labels(tab) == ["Восстановить"], mode
            tab._popdown_item_menu()
            _pump_seconds(0.1)
    finally:
        _close(window)


def test_a_delete_is_listed_in_the_operations_panel(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files.delete import DeleteKind, DeleteResult, DeleteTarget
    from volna.operations import OperationState

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    started = threading.Event()
    release = threading.Event()

    def deleter(targets, directory, permanent):
        started.set()
        release.wait(5)
        for target in targets:
            target.path.unlink()
        return tuple(DeleteResult(target, DeleteKind.TRASHED) for target in targets)

    window = _main_window(tmp_path, deleter=deleter)
    try:
        window.present()
        _ready_tab(window)
        target = DeleteTarget(tmp_path / "a.txt", "a.txt", False)
        window._deletes.start((target,), tmp_path, False)

        assert started.wait(5)
        row = window._operations_panel.rows[0]
        assert row.operation.state is OperationState.RUNNING
        assert row._name.get_text() == "Удаление a.txt"
        assert row._status.get_text() == "В работе"
        assert window._bottom.operations_tab.get_label() == "Операции (1)"
        assert not window._bottom.clear_button.get_sensitive()

        release.set()
        assert _pump_until(lambda: row.operation.state is OperationState.DONE)
        assert row._status.get_text() == "В корзину"
        assert row._percent.get_text() == "100 %"
        assert window._bottom.operations_tab.get_label() == "Операции"
        assert window._bottom.clear_button.get_sensitive()

        window._bottom.clear_button.emit("clicked")
        _pump_seconds(0.1)
        assert window._operations_panel.rows == ()
        assert window._operations_panel.widget.get_visible_child_name() == "empty"
    finally:
        release.set()
        _close(window)


def test_a_second_delete_waits_in_the_operations_queue(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files.delete import DeleteKind, DeleteResult, DeleteTarget
    from volna.operations import OperationState

    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    calls: list[str] = []
    release_first = threading.Event()
    release_second = threading.Event()

    def deleter(targets, directory, permanent):
        name = targets[0].name
        calls.append(name)
        (release_first if len(calls) == 1 else release_second).wait(5)
        for target in targets:
            target.path.unlink()
        return tuple(DeleteResult(target, DeleteKind.TRASHED) for target in targets)

    window = _main_window(tmp_path, deleter=deleter)
    try:
        window.present()
        _ready_tab(window)
        window._deletes.start(
            (DeleteTarget(tmp_path / "a.txt", "a.txt", False),), tmp_path, False
        )
        window._deletes.start(
            (DeleteTarget(tmp_path / "b.txt", "b.txt", False),), tmp_path, False
        )

        assert _pump_until(lambda: len(window._operations_panel.rows) == 2)
        assert window._bottom.operations_tab.get_label() == "Операции (2)"
        second, first = window._operations_panel.rows  # новее выше
        assert first.operation.state is OperationState.RUNNING
        assert second.operation.state is OperationState.QUEUED
        assert second._status.get_text() == "В очереди"
        assert second._percent.get_text() == "0 %"
        assert calls == ["a.txt"]

        release_first.set()
        assert _pump_until(lambda: first.operation.state is OperationState.DONE)
        assert _pump_until(lambda: second.operation.state is OperationState.RUNNING)
        assert calls == ["a.txt", "b.txt"]

        release_second.set()
        assert _pump_until(lambda: second.operation.state is OperationState.DONE)
        assert second._status.get_text() == "В корзину"
        assert _pump_until(lambda: _status_text(window) == "В корзину: b.txt")
    finally:
        release_first.set()
        release_second.set()
        _close(window)


def test_context_menu_names_run_for_an_executable(gtk_display, tmp_path: Path) -> None:
    script = tmp_path / "run.sh"
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(0o755)

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        item = _entry_item(tab, "run.sh")
        _select_items(tab, "run.sh")

        assert tab._on_item_context(item, 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Запустить",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Переименовать…",
            "Удалить",
        ]
    finally:
        _close(window)


def test_context_menu_opens_a_directory(gtk_display, tmp_path: Path) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        item = _entry_item(tab, "folder")
        _select_items(tab, "folder")

        assert tab._on_item_context(item, 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Добавить в закладки",
            "Пересчитать размер",
            "Переименовать…",
            "Удалить",
        ]
        _item_menu_button(tab, "Открыть").emit("clicked")

        assert _pump_until(lambda: tab.path == folder)
        assert _path_label(window) == str(folder)
    finally:
        _close(window)


def test_context_menu_refuses_an_item_from_another_directory(
    gtk_display, tmp_path: Path
) -> None:
    from volna.views.item import ListingItem

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        stale = ListingItem("outside.txt", "/elsewhere/outside.txt", "1 Б", "", False)

        assert not tab._on_item_context(stale, 10.0, 10.0)
        assert tab._context_popover is None
    finally:
        _close(window)


def test_a_context_menu_on_a_selected_row_acts_on_the_whole_selection(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files.delete import DeleteKind, DeleteResult

    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    calls: list[tuple[tuple[object, ...], Path, bool]] = []

    def deleter(targets, directory, permanent):
        calls.append((tuple(targets), directory, permanent))
        for target in targets:
            target.path.unlink()
        return tuple(DeleteResult(target, DeleteKind.TRASHED) for target in targets)

    window = _main_window(tmp_path, deleter=deleter)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt", "b.txt", "c.txt")

        assert tab._on_item_context(_entry_item(tab, "b.txt"), 10.0, 10.0)
        # A rename names one object, so a multi-item selection has no such item.
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имена",
            "Удалить",
        ]
        _item_menu_button(tab, "Удалить").emit("clicked")
        _pump_seconds(0.1)

        assert _pump_until(lambda: len(calls) == 3)
        assert sorted(target.name for targets, _, _ in calls for target in targets) == [
            "a.txt",
            "b.txt",
            "c.txt",
        ]
        assert all(permanent is False for _, _, permanent in calls)
        assert _pump_until(lambda: _status_text(window) == "В корзину: 3")
    finally:
        _close(window)


def test_a_context_menu_on_an_unselected_row_selects_it_and_opens_its_menu(
    gtk_display, tmp_path: Path
) -> None:
    from volna.selection import Selection

    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text(name, encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt", "b.txt")

        assert tab._on_item_context(_entry_item(tab, "a.txt"), 10.0, 10.0)
        assert tab._context_popover is not None

        assert tab._on_item_context(_entry_item(tab, "c.txt"), 10.0, 10.0)
        assert tab._context_popover is not None
        assert tab.selection == Selection().clicked(str(tmp_path / "c.txt"))
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Переименовать…",
            "Удалить",
        ]
        tab._popdown_item_menu()
        assert tab.selection == Selection().clicked(str(tmp_path / "c.txt"))
    finally:
        _close(window)


def test_a_mixed_selection_shows_only_what_applies_to_every_object(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "sub", "a.txt")

        # «Открыть» cannot serve a folder and a file together, and a file
        # cannot be bookmarked: only «Удалить» is left.
        assert tab._on_item_context(_entry_item(tab, "sub"), 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Копировать",
            "Вырезать",
            "Копировать имена",
            "Удалить",
        ]
    finally:
        _close(window)


def test_a_selection_of_directories_bookmarks_all_of_them(
    gtk_display, tmp_path: Path
) -> None:
    from volna.bookmarks.store import MemoryBookmarkStore

    for name in ("d1", "d2", "d3"):
        (tmp_path / name).mkdir()
    store = MemoryBookmarkStore()
    window = _main_window(tmp_path, bookmark_store=store)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "d1", "d2", "d3")

        # A set of directories has no single «Открыть»: one tab opens one folder.
        assert tab._on_item_context(_entry_item(tab, "d1"), 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Копировать",
            "Вырезать",
            "Копировать имена",
            "Добавить в закладки",
            "Пересчитать размеры",
            "Удалить",
        ]
        _by_class(tab._context_popover, "volna-menu-item")[3].emit("clicked")
        _pump_seconds(0.2)
        assert sorted(bookmark.path.name for bookmark in store.saved) == [
            "d1",
            "d2",
            "d3",
        ]

        assert tab._on_item_context(_entry_item(tab, "d2"), 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Копировать",
            "Вырезать",
            "Копировать имена",
            "Удалить из закладок",
            "Пересчитать размеры",
            "Удалить",
        ]
        _by_class(tab._context_popover, "volna-menu-item")[3].emit("clicked")
        _pump_seconds(0.2)
        assert store.saved == ()
    finally:
        _close(window)


def test_a_partly_bookmarked_selection_adds_only_the_missing_directories(
    gtk_display, tmp_path: Path
) -> None:
    from volna.bookmarks.store import MemoryBookmarkStore

    for name in ("d1", "d2"):
        (tmp_path / name).mkdir()
    store = MemoryBookmarkStore()
    window = _main_window(tmp_path, bookmark_store=store)
    try:
        window.present()
        tab = _ready_tab(window)
        window._bookmarks.toggle(tmp_path / "d1")
        _pump_seconds(0.1)
        _select_items(tab, "d1", "d2")

        # d1 is already kept: adding must not remove it.
        assert tab._on_item_context(_entry_item(tab, "d2"), 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Копировать",
            "Вырезать",
            "Копировать имена",
            "Добавить в закладки",
            "Пересчитать размеры",
            "Удалить",
        ]
        _by_class(tab._context_popover, "volna-menu-item")[3].emit("clicked")
        _pump_seconds(0.2)
        assert sorted(bookmark.path.name for bookmark in store.saved) == ["d1", "d2"]
    finally:
        _close(window)


def test_opening_a_selection_of_files_opens_each_of_them(
    gtk_display, tmp_path: Path
) -> None:
    from volna.launch import LaunchKind, LaunchResult

    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    opened: list[Path] = []

    def launcher(path: Path, directory: Path) -> LaunchResult:
        opened.append(path)
        return LaunchResult(LaunchKind.OPENED)

    window = _main_window(tmp_path, launcher=launcher)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt", "b.txt", "c.txt")

        assert tab._on_item_context(_entry_item(tab, "b.txt"), 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имена",
            "Удалить",
        ]
        _by_class(tab._context_popover, "volna-menu-item")[0].emit("clicked")

        assert _pump_until(lambda: len(opened) == 3)
        assert sorted(path.name for path in opened) == ["a.txt", "b.txt", "c.txt"]
    finally:
        _close(window)


def test_running_a_selection_of_executables_launches_all_of_them(
    gtk_display, tmp_path: Path
) -> None:
    from volna.launch import LaunchKind, LaunchResult

    for name in ("run1.sh", "run2.sh"):
        script = tmp_path / name
        script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        script.chmod(0o755)
    opened: list[Path] = []

    def launcher(path: Path, directory: Path) -> LaunchResult:
        opened.append(path)
        return LaunchResult(LaunchKind.RAN)

    window = _main_window(tmp_path, launcher=launcher)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "run1.sh", "run2.sh")

        assert tab._on_item_context(_entry_item(tab, "run1.sh"), 10.0, 10.0)
        assert _item_menu_labels(tab) == [
            "Запустить",
            "Копировать",
            "Вырезать",
            "Копировать имена",
            "Удалить",
        ]
        _by_class(tab._context_popover, "volna-menu-item")[0].emit("clicked")

        assert _pump_until(lambda: len(opened) == 2)
        assert sorted(path.name for path in opened) == ["run1.sh", "run2.sh"]
    finally:
        _close(window)


def test_permanent_delete_of_a_selection_confirms_once_for_the_set(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files.delete import DeleteKind, DeleteResult

    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text(name, encoding="utf-8")
    calls: list[tuple[tuple[object, ...], Path, bool]] = []

    def deleter(targets, directory, permanent):
        calls.append((tuple(targets), directory, permanent))
        return tuple(DeleteResult(target, DeleteKind.REMOVED) for target in targets)

    window = _main_window(tmp_path, deleter=deleter)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt", "b.txt", "c.txt")

        assert tab._on_item_context(_entry_item(tab, "a.txt"), 10.0, 10.0, shift=True)
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имена",
            "Удалить безвозвратно",
        ]
        _item_menu_button(tab, "Удалить безвозвратно").emit("clicked")
        _pump_seconds(0.1)

        assert window._deletes.dialog.is_open
        title = _by_class(window._deletes.dialog.widget, "volna-preset-dialog-title")[0]
        assert title.get_text() == "Удалить объекты?"
        text = _by_class(window._deletes.dialog.widget, "volna-preset-dialog-text")[0]
        assert "3" in text.get_text()
        assert "нельзя отменить" in text.get_text()
        _dialog_button(window._deletes.dialog.widget, "Отмена").emit("clicked")
        _pump_seconds(0.1)
        assert calls == []

        assert tab._on_item_context(_entry_item(tab, "a.txt"), 10.0, 10.0, shift=True)
        _item_menu_button(tab, "Удалить безвозвратно").emit("clicked")
        _pump_seconds(0.1)
        _dialog_button(window._deletes.dialog.widget, "Удалить").emit("clicked")

        assert _pump_until(lambda: len(calls) == 3)
        assert all(permanent is True for _, _, permanent in calls)
        assert sorted(target.name for targets, _, _ in calls for target in targets) == [
            "a.txt",
            "b.txt",
            "c.txt",
        ]
        assert _pump_until(lambda: _status_text(window) == "Удалено: 3")
    finally:
        _close(window)


def test_the_trash_menu_restores_the_selection(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState
    from volna.trash.restore import RestoreOutcome, RestoreResult

    trash = tmp_path / "trash"
    trash.mkdir()
    for name in ("a.txt", "b.txt"):
        (trash / name).write_text(name, encoding="utf-8")
    calls = []

    def restorer(targets):
        calls.append(tuple(targets))
        return tuple(
            RestoreResult(target, RestoreOutcome.RESTORED) for target in targets
        )

    window = _main_window(tmp_path, trash_uri=trash.as_uri(), restorer=restorer)
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        _pump_seconds(0.2)
        entries = tab.model.entries()
        for entry in entries:
            entry.origin = str(tmp_path / "restored" / entry.name)
        _select_items(tab, *[entry.name for entry in entries])

        assert tab._on_item_context(tab._item(entries[0]), 10.0, 10.0)
        assert _item_menu_labels(tab) == ["Восстановить"]
        _by_class(tab._context_popover, "volna-menu-item")[0].emit("clicked")
        _pump_seconds(0.2)

        assert window._trash.restore_dialog.is_open
        title = _by_class(
            window._trash.restore_dialog.widget, "volna-preset-dialog-title"
        )[0]
        assert title.get_text() == "Восстановить объекты?"
        text = _by_class(
            window._trash.restore_dialog.widget, "volna-preset-dialog-text"
        )[0]
        assert "2" in text.get_text()
        _dialog_button(window._trash.restore_dialog.widget, "Восстановить").emit(
            "clicked"
        )

        assert _pump_until(lambda: len(calls) == 2)
        assert sorted(target.name for call in calls for target in call) == [
            "a.txt",
            "b.txt",
        ]
    finally:
        _close(window)


def test_permanent_delete_dialog_keeps_cancel_as_the_safe_default(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files.delete import DeleteKind, DeleteResult

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    calls: list[tuple[tuple[object, ...], Path, bool]] = []

    def deleter(targets, directory, permanent):
        calls.append((tuple(targets), directory, permanent))
        return tuple(DeleteResult(target, DeleteKind.REMOVED) for target in targets)

    window = _main_window(tmp_path, deleter=deleter)
    try:
        window.present()
        tab = _ready_tab(window)
        item = _entry_item(tab, "a.txt")
        _select_items(tab, "a.txt")

        assert tab._on_item_context(item, 10.0, 10.0, shift=True)
        _item_menu_button(tab, "Удалить безвозвратно").emit("clicked")
        _pump_seconds(0.1)

        dialog = window._deletes.dialog
        assert dialog.is_open
        assert dialog._root.get_default_widget() is dialog._cancel_button
        assert calls == []
    finally:
        _close(window)


def test_shift_right_click_offers_permanent_delete(gtk_display, tmp_path: Path) -> None:
    """Shift is read from the real press, not from a test-injected argument."""
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt")
        _pump_seconds(0.2)

        marked = next(
            widget
            for widget in _walk(window)
            if getattr(widget, "volna_item", None) is not None
        )
        x, y = _root_point(window, marked)
        _fake_click(x, y, button=3, shift=True)

        assert _pump_until(
            lambda: (
                tab._context_popover is not None and tab._context_popover.get_visible()
            )
        )
        labels = _by_class(tab._context_popover, "volna-menu-label")
        assert [label.get_text() for label in labels] == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Переименовать…",
            "Удалить безвозвратно",
        ]
    finally:
        _close(window)


def test_permanent_delete_runs_the_real_backend(gtk_display, tmp_path: Path) -> None:
    """The confirmation reaches Gio.File.delete, not only the test seam."""
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        item = _entry_item(tab, "a.txt")
        _select_items(tab, "a.txt")

        assert tab._on_item_context(item, 10.0, 10.0, shift=True)
        _item_menu_button(tab, "Удалить безвозвратно").emit("clicked")
        _pump_seconds(0.1)
        _dialog_button(window._deletes.dialog.widget, "Удалить").emit("clicked")

        assert _pump_until(lambda: not file.exists())
        assert _pump_until(lambda: _status_text(window) == "Удалено: a.txt")
    finally:
        _close(window)


def _listing_item(window: object, name: str):
    """The active tab's presentation item for ``name``, or ``None``."""
    for section in window._active_tab._sections():
        for item in section.items:
            if item.name == name:
                return item

    return None


def test_the_file_icon_mode_repaints_the_listing_and_is_persisted(
    gtk_display, tmp_path: Path
) -> None:
    """One choice in «Настройки»: every tab follows, the mode is stored.

    The listing is asked directly: the painted face depends on the desktop's
    icon theme, while ``mime`` and the generic flag are the tab's decision (the
    painting itself is covered in ``test_file_icons``).
    """
    from volna.display import MemoryViewSettingsStore

    (tmp_path / "report.pdf").write_text("pdf", encoding="utf-8")
    (tmp_path / "blob.bin").write_text("x", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "run.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "run.sh").chmod(0o755)
    store = MemoryViewSettingsStore()
    window = _main_window(tmp_path, settings_store=store)
    try:
        window.present()
        assert _pump_until(lambda: _listing_item(window, "report.pdf") is not None)

        typed = _listing_item(window, "report.pdf")
        assert typed.mime == "application/pdf"
        assert typed.generic_icons is False
        assert _listing_item(window, "blob.bin").mime is None

        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        assert settings.get_visible()
        assert settings._file_icons is FileIcons.TYPES

        # The field names the current variant, the list holds all of them, and
        # the hint explains the chosen one instead of the whole setting.
        menu = settings._file_icons_select.menu
        assert menu.get_popover() is settings._file_icons_select.popover
        assert not settings._file_icons_select.popover.get_visible()
        assert settings._file_icons_select.value.get_text() == FileIcons.TYPES.label
        assert settings._file_icons_select.hint.get_text() == FileIcons.TYPES.hint
        assert [
            label.get_text()
            for label in _by_class(
                settings._file_icons_select.list, "volna-select-item-name"
            )
        ] == [mode.label for mode in FileIcons]

        # The field opens the list and a row closes it with the new choice.
        menu.set_active(True)
        _pump_seconds(0.05)
        assert settings._file_icons_select.popover.get_visible()

        _choose_mode(settings._file_icons_select, FileIcons.OWN)
        _pump_seconds(0.1)
        assert not settings._file_icons_select.popover.get_visible()

        assert window._file_icons is FileIcons.OWN
        assert store.load().file_icons is FileIcons.OWN
        assert settings._file_icons_select.value.get_text() == FileIcons.OWN.label
        assert settings._file_icons_select.hint.get_text() == FileIcons.OWN.hint
        assert _listing_item(window, "report.pdf").mime is None

        _choose_mode(settings._file_icons_select, FileIcons.ALL)
        _pump_seconds(0.1)

        assert window._file_icons is FileIcons.ALL
        assert store.load().file_icons is FileIcons.ALL
        assert settings._file_icons_select.value.get_text() == FileIcons.ALL.label
        assert settings._file_icons_select.hint.get_text() == FileIcons.ALL.hint
        # «Все из темы»: a file with no type of its own still asks the theme
        # for its generic face, while the type itself stays unknown.
        untyped = _listing_item(window, "blob.bin")
        assert untyped.mime is None
        assert untyped.generic_icons is True

        # A folder and an executable are not files of unknown type: the theme
        # must not paint over the listing's landmarks even in «все из темы».
        folder = _listing_item(window, "docs")
        assert folder.mime is None
        assert folder.generic_icons is False
        assert folder.icon_name == "folder-filled"
        runnable = _listing_item(window, "run.sh")
        assert runnable.generic_icons is False
        assert runnable.icon_name == "file-exec"

        # Folders are their own choice: the theme's folder replaces our blue
        # glyph for directories only, and the file mode stays where it was.
        folder_select = settings._folder_icons_select
        assert settings._folder_icons is FolderIcons.OWN
        assert folder_select.value.get_text() == FolderIcons.OWN.label
        assert folder_select.hint.get_text() == FolderIcons.OWN.hint
        assert [
            label.get_text()
            for label in _by_class(folder_select.list, "volna-select-item-name")
        ] == [mode.label for mode in FolderIcons]

        _choose_mode(folder_select, FolderIcons.THEME)
        _pump_seconds(0.1)

        assert window._folder_icons is FolderIcons.THEME
        assert store.load().folder_icons is FolderIcons.THEME
        assert folder_select.value.get_text() == FolderIcons.THEME.label
        assert folder_select.hint.get_text() == FolderIcons.THEME.hint
        themed_folder = _listing_item(window, "docs")
        assert themed_folder.mime == "inode/directory"
        assert themed_folder.icon_name == "folder-filled"
        assert themed_folder.icon_label == "Папка"
        # The file mode does not follow the folder choice.
        assert _listing_item(window, "report.pdf").mime == "application/pdf"

        # The choice follows the modeless window: reopening it shows the mode
        # the user left, not the one the window was built with.
        window._settings_window.close()
        _gear_button(window).emit("clicked")
        _pump_seconds(0.05)
        reopened = window._settings_window
        assert reopened is not None
        assert reopened._file_icons is FileIcons.ALL
        assert reopened._file_icons_select.value.get_text() == FileIcons.ALL.label
        assert reopened._file_icons_select.hint.get_text() == FileIcons.ALL.hint
        assert reopened._folder_icons is FolderIcons.THEME
        assert reopened._folder_icons_select.value.get_text() == FolderIcons.THEME.label
        assert reopened._folder_icons_select.hint.get_text() == FolderIcons.THEME.hint
    finally:
        _close(window)


def test_the_places_panel_lists_the_registry_in_order(
    gtk_display, tmp_path: Path
) -> None:
    places = _fake_places(tmp_path)
    window = _main_window(tmp_path, places=places)
    try:
        assert window._left.stack.get_visible_child_name() == "places"
        assert _places_names(window) == ["Домашняя папка", "docs"]
        assert len(_places_rows(window)) == 2
    finally:
        _close(window)


def test_a_place_row_navigates_the_active_tab(gtk_display, tmp_path: Path) -> None:
    places = _fake_places(tmp_path)
    window = _main_window(tmp_path, places=places)
    try:
        _places_rows(window)[1].emit("clicked")

        assert window._active_tab.path == places[1].path
    finally:
        _close(window)


def test_stored_hidden_places_start_hidden(gtk_display, tmp_path: Path) -> None:
    places = _fake_places(tmp_path)
    window = _main_window(
        tmp_path,
        places=places,
        places_state=PlacesState(hidden=frozenset({"documents"})),
    )
    try:
        assert _places_names(window) == ["Домашняя папка"]
    finally:
        _close(window)


def test_settings_hide_a_place_at_once_and_persist_it(
    gtk_display, tmp_path: Path
) -> None:
    from volna.display import MemoryViewSettingsStore

    places = _fake_places(tmp_path)
    store = MemoryViewSettingsStore()
    window = _main_window(tmp_path, places=places, settings_store=store)
    try:
        window.present()
        _pump_seconds(0.1)
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        settings._settings_tabs.set_visible_child_name("places")
        _pump_seconds(0.05)
        assert list(settings._place_checks) == ["home", "documents"]
        assert all(check.get_active() for check in settings._place_checks.values())

        settings._place_checks["documents"].set_active(False)
        _pump_seconds(0.05)

        assert _places_names(window) == ["Домашняя папка"]
        hidden = PlacesState(hidden=frozenset({"documents"}))
        assert window._places_state == hidden
        assert store.load().places == hidden

        # The modeless window reopens with the stored state, not its initial one.
        settings.close()
        _gear_button(window).emit("clicked")
        _pump_seconds(0.05)
        reopened = window._settings_window
        assert reopened is not None
        assert reopened._place_checks["documents"].get_active() is False

        reopened._place_checks["documents"].set_active(True)
        _pump_seconds(0.05)

        assert _places_names(window) == ["Домашняя папка", "docs"]
        assert store.load().places == PlacesState()
    finally:
        _close(window)


def _patch_place_groups(monkeypatch, tmp_path: Path) -> tuple[Place, Place]:
    """Deterministic devices and network rows for the «Места» group tests."""
    import volna.sections as sections_mod

    device = Place("device:/", "Диск", tmp_path, "drive")
    network = Place("network:/share", "share", tmp_path / "share", "network")
    monkeypatch.setattr(sections_mod, "device_rows", lambda: (device,))
    monkeypatch.setattr(sections_mod, "network_rows", lambda: (network,))
    # This machine's real sticks are not part of the fixture.
    monkeypatch.setattr(sections_mod, "read_volumes", lambda: [])
    monkeypatch.setattr("volna.devices.section.read_volumes", lambda: [])
    return device, network


def test_places_groups_render_bookmarks_devices_and_network(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    from volna.bookmarks import Bookmark
    from volna.bookmarks.store import MemoryBookmarkStore

    _patch_place_groups(monkeypatch, tmp_path)
    documents = tmp_path / "docs"
    documents.mkdir()
    store = MemoryBookmarkStore((Bookmark(documents, "Проект"),))

    window = _main_window(
        tmp_path,
        places=_fake_places(tmp_path),
        bookmark_store=store,
    )
    try:
        assert _place_group_titles(window) == ["Закладки", "Устройства", "Сеть"]
        assert _place_group_names(window) == ["Проект", "Диск", "share"]
        # The fixed places stay above the groups.
        assert _places_names(window) == ["Домашняя папка", "docs"]
    finally:
        _close(window)


def test_settings_switch_a_place_group_off_and_persist(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    from volna.display import MemoryViewSettingsStore

    _patch_place_groups(monkeypatch, tmp_path)
    store = MemoryViewSettingsStore()
    window = _main_window(
        tmp_path,
        places=_fake_places(tmp_path),
        settings_store=store,
    )
    try:
        window.present()
        _pump_seconds(0.1)
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        settings._settings_tabs.set_visible_child_name("places")
        _pump_seconds(0.05)
        assert list(settings._group_checks) == ["bookmarks", "devices", "network"]
        assert all(check.get_active() for check in settings._group_checks.values())

        settings._group_checks["devices"].set_active(False)
        _pump_seconds(0.05)

        assert _place_group_titles(window) == ["Закладки", "Сеть"]
        assert "Диск" not in _place_group_names(window)
        assert not store.load().places.is_group_enabled("devices")

        settings.close()
        _gear_button(window).emit("clicked")
        _pump_seconds(0.05)
        reopened = window._settings_window
        assert reopened is not None
        assert reopened._group_checks["devices"].get_active() is False

        reopened._group_checks["devices"].set_active(True)
        _pump_seconds(0.05)

        assert _place_group_titles(window) == ["Закладки", "Устройства", "Сеть"]
        assert store.load().places.is_group_enabled("devices")
    finally:
        _close(window)


def test_a_new_bookmark_appears_in_the_places_group(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    from volna.bookmarks.store import MemoryBookmarkStore

    _patch_place_groups(monkeypatch, tmp_path)
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(
        tmp_path,
        places=_fake_places(tmp_path),
        bookmark_store=MemoryBookmarkStore(),
    )
    try:
        window._bookmarks.toggle(first)
        _pump_seconds(0.05)
        assert _place_group_names(window)[0] == "first"

        window._bookmarks.toggle(second)
        _pump_seconds(0.05)
        assert _place_group_names(window)[:2] == ["first", "second"]

        window._bookmarks.toggle(first)
        _pump_seconds(0.05)
        assert _place_group_names(window)[0] == "second"
    finally:
        _close(window)


def test_main_menu_can_refresh_the_active_directory(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        item = _menu_item(window, "win.reload")
        assert [label.get_text() for label in _by_class(item, "volna-menu-label")] == [
            "Обновить"
        ]
        assert [
            label.get_text() for label in _by_class(item, "volna-menu-shortcut")
        ] == ["Ctrl+R"]
    finally:
        _close(window)


def test_the_reload_action_reads_the_directory_without_a_scan(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState

    window = _main_window(tmp_path)
    try:
        tab = window._active_tab
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        (tmp_path / "late.txt").write_text("x")
        _pump_seconds(0.2)
        assert "late.txt" not in {entry.name for entry in tab.model.entries()}

        assert window.activate_action("win.reload", None) is True

        assert _pump_until(
            lambda: "late.txt" in {entry.name for entry in tab.model.entries()}
        )
        assert tab.model.state is ScanState.READY
    finally:
        _close(window)


def test_a_background_refresh_does_not_cut_a_status_note(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.watching import create_watcher

    window = _main_window(tmp_path, watch_factory=create_watcher)
    try:
        tab = window._active_tab
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        window._show_status_note("В корзину")
        (tmp_path / "late.txt").write_text("x")

        assert _pump_until(
            lambda: "late.txt" in {entry.name for entry in tab.model.entries()}
        )
        assert _status_text(window) == "В корзину"
        # The note timeout stays armed; _close removes its source.
    finally:
        _close(window)


def test_switching_tabs_marks_the_outgoing_tab_inactive(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import ScanState
    from volna.watching import create_watcher

    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()
    window = _main_window(one, watch_factory=create_watcher)
    try:
        first = window._active_tab
        assert _pump_until(lambda: first.model.state is ScanState.READY)
        assert window.activate_action("win.new-tab", None) is True
        second = window._active_tab
        assert second is not first
        assert first._active is False
        assert second._active is True

        window._navigate_active_tab(two)
        assert _pump_until(lambda: second.model.state is ScanState.READY)
        (two / "in-two.txt").write_text("x")
        (one / "in-one.txt").write_text("x")

        assert _pump_until(
            lambda: "in-two.txt" in {entry.name for entry in second.model.entries()}
        )
        assert _pump_until(
            lambda: "in-one.txt" in {entry.name for entry in first.model.entries()}
        )
        assert first._render_pending

        window._activate(first)

        assert _pump_until(lambda: first._active is True and not first._render_pending)
        view = first._active_view
        assert any(
            getattr(view.store.get_item(index), "path", None) == str(one / "in-one.txt")
            for index in range(view.store.get_n_items())
        )
    finally:
        _close(window)


def test_a_live_patch_keeps_the_reading_position(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState
    from volna.display import Grouping, SortKey, ViewMode, ViewSettings
    from volna.watching import create_watcher

    for index in range(200):
        (tmp_path / f"f{index:04d}.txt").write_text("x")
    settings = ViewSettings(
        view_mode=ViewMode.DETAILS,
        grouping=Grouping.NONE,
        sort_key=SortKey.NAME,
        reverse=False,
        show_thumbnails=False,
    )
    window = _main_window(tmp_path, watch_factory=create_watcher, settings=settings)
    try:
        window.set_default_size(900, 600)
        window.present()
        tab = window._active_tab
        view = tab._active_view
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        assert _pump_until(lambda: view.reading_position() is not None)
        _pump_seconds(0.3)

        adjustment = view._scroll_adjustment()
        assert adjustment is not None
        assert adjustment.get_upper() > adjustment.get_page_size()
        last = adjustment.get_upper() - adjustment.get_page_size()
        adjustment.set_value(last * 0.4)
        _pump_seconds(0.3)

        anchor = view.reading_position()
        assert anchor is not None
        assert anchor.offset is not None
        assert adjustment.get_value() > 0
        created = tmp_path / "0000-created.txt"
        created.write_text("x")
        assert _pump_until(
            lambda: created.name in {entry.name for entry in tab.model.entries()}
        )
        assert _pump_until(
            lambda: (
                view.reading_position() is not None
                and view.reading_position().path == anchor.path
            )
        )
        _pump_seconds(0.3)

        restored = view.reading_position()
        assert restored is not None
        assert restored.path == anchor.path
        assert restored.offset is not None
        assert abs(restored.offset - anchor.offset) <= 2
    finally:
        _close(window)


def test_a_broken_monitor_reaches_the_journal(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState

    def factory(*_args: object) -> object:
        raise RuntimeError("no monitor here")

    window = _main_window(tmp_path, watch_factory=factory)
    try:
        tab = window._active_tab
        assert _pump_until(lambda: tab.model.state is ScanState.READY)

        events = [
            event for event in window._journal.events() if event.source == "watch"
        ]
        assert len(events) == 1
        assert "следить" in events[0].message
        assert events[0].level.value == "warning"
    finally:
        _close(window)


def test_status_free_space_is_not_requeried_on_every_patch(
    gtk_display, tmp_path: Path, monkeypatch
) -> None:
    import volna.window as window_module
    from volna.core import ScanState

    calls: list[Path] = []
    real_free_space = window_module.free_space

    def counting(path: Path) -> int | None:
        calls.append(path)
        return real_free_space(path)

    monkeypatch.setattr(window_module, "free_space", counting)
    window = _main_window(tmp_path)
    try:
        tab = window._active_tab
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        window._status_device_at = time.monotonic()
        calls.clear()

        window._update_active_status()
        assert calls == [], "a status update inside the interval hit statvfs"

        window._status_device_at = 0.0
        window._update_active_status()
        window._update_active_status()
        assert len(calls) == 1
    finally:
        _close(window)


def test_settings_window_offers_startup_directory_choice(
    gtk_display, tmp_path: Path
) -> None:
    from volna.display import (
        DEFAULT_STARTUP_DIRECTORY,
        MemoryViewSettingsStore,
        StartupDirectory,
    )

    store = MemoryViewSettingsStore()
    window = _main_window(tmp_path, settings_store=store)
    try:
        window.present()
        _pump_seconds(0.1)
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        tabs = settings._settings_tabs
        assert "behavior" in [page.get_name() for page in tabs.get_pages()]
        tabs.set_visible_child_name("behavior")
        _pump_seconds(0.05)

        select = settings._startup_directory_select
        labels = [
            label.get_text()
            for label in _by_class(select.widget, "volna-select-item-name")
        ]
        assert labels == [mode.label for mode in StartupDirectory]
        assert select.current is DEFAULT_STARTUP_DIRECTORY

        _choose_mode(select, StartupDirectory.LAST)
        _pump_seconds(0.05)
        assert window._startup_directory is StartupDirectory.LAST
        assert store.load().startup_directory is StartupDirectory.LAST
        assert select.value.get_text() == StartupDirectory.LAST.label

        settings.close()
        _gear_button(window).emit("clicked")
        _pump_seconds(0.05)
        reopened = window._settings_window
        assert reopened is not None
        assert reopened._startup_directory is StartupDirectory.LAST
        assert reopened._startup_directory_select.current is StartupDirectory.LAST
    finally:
        _close(window)


def test_settings_window_controls_folder_size_calculation(
    gtk_display, tmp_path: Path
) -> None:
    from volna.display import (
        DEFAULT_FOLDER_SIZE_DEPTH,
        FolderSizeDepth,
        MemoryViewSettingsStore,
    )

    store = MemoryViewSettingsStore()
    window = _main_window(tmp_path, settings_store=store)
    try:
        window.present()
        _pump_seconds(0.1)
        _gear_button(window).emit("clicked")
        _pump_seconds(0.1)

        settings = window._settings_window
        assert settings is not None
        settings._settings_tabs.set_visible_child_name("behavior")
        _pump_seconds(0.05)

        check = settings._folder_size_check
        spin = settings._folder_size_depth_spin
        assert settings._folder_size_depth_title.get_text() == "Глубина вложенности"
        assert "приблизительн" not in settings._folder_size_hint.get_text()
        assert "сортировке" in settings._folder_size_hint.get_text()
        dependent = settings._folder_size_depth_title.get_parent()
        assert dependent.has_css_class("volna-settings-dependent")
        assert settings._folder_size_depth_spin.get_parent() is dependent
        assert spin.get_value_as_int() == 3
        assert spin.get_adjustment().get_lower() == 1
        assert spin.get_adjustment().get_upper() == 5
        assert not check.get_active()
        assert not spin.get_sensitive()
        assert "включ" in settings._folder_size_depth_hint.get_text()

        check.set_active(True)
        _pump_seconds(0.05)
        assert window._folder_size_enabled is True
        assert window._folder_size_depth is DEFAULT_FOLDER_SIZE_DEPTH
        assert spin.get_sensitive()
        assert store.load().folder_size_enabled is True

        spin.set_value(5)
        _pump_seconds(0.05)
        assert window._folder_size_depth is FolderSizeDepth.FIVE
        assert store.load().folder_size_depth is FolderSizeDepth.FIVE
        tab = _ready_tab(window)
        assert tab._folder_size_enabled is True
        assert tab._folder_size_depth == 5

        check.set_active(False)
        _pump_seconds(0.05)
        assert not window._folder_size_enabled
        assert not spin.get_sensitive()
        _pump_seconds(0.05)
        assert store.load().folder_size_enabled is False

        settings.close()
        _gear_button(window).emit("clicked")
        _pump_seconds(0.05)
        reopened = window._settings_window
        assert reopened is not None
        assert not reopened._folder_size_check.get_active()
        assert reopened._folder_size_depth_spin.get_value_as_int() == 5
    finally:
        _close(window)


def test_folder_size_settings_reach_existing_and_new_tabs(
    gtk_display, tmp_path: Path
) -> None:
    from volna.display import FolderSizeDepth

    window = _main_window(
        tmp_path,
        folder_size_enabled=True,
        folder_size_depth=FolderSizeDepth.FIVE,
    )
    try:
        window.present()
        tab = _ready_tab(window)
        assert tab._folder_size_enabled is True
        assert tab._folder_size_depth == 5

        second = window._open_tab(tmp_path)
        assert second._folder_size_enabled is True
        assert second._folder_size_depth == 5
    finally:
        _close(window)


def test_active_directory_is_saved_and_reopened(gtk_display, tmp_path: Path) -> None:
    """With «Последняя папка» the next window opens where the last one closed."""
    from volna.display import (
        JsonViewSettingsStore,
        SettingsPaths,
        StartupDirectory,
        ViewSettings,
    )
    from volna.startup import startup_path
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )
    work = tmp_path / "work"
    work.mkdir()
    nested = work / "nested"
    nested.mkdir()

    first = MainWindow(
        snapshot=WindowSnapshot(
            start_path=work,
            view=ViewSettings(),
            startup_directory=StartupDirectory.LAST,
        ),
        services=WindowServices(settings_store=JsonViewSettingsStore(paths)),
    )
    try:
        first.present()
        _pump_seconds(0.1)
        first._open_tab(nested)
        _pump_seconds(0.1)
        assert first._active_tab.path == nested
        first._on_close_request()
    finally:
        first.destroy()

    document = JsonViewSettingsStore(paths).load()
    assert document.startup_directory is StartupDirectory.LAST
    assert document.last_directory == str(nested)

    start = startup_path(document.startup_directory, document.last_directory)
    assert start == nested

    second = MainWindow(
        snapshot=WindowSnapshot(
            start_path=start,
            view=document.view or ViewSettings(),
            startup_directory=document.startup_directory,
        ),
        services=WindowServices(settings_store=JsonViewSettingsStore(paths)),
    )
    try:
        second.present()
        _pump_seconds(0.1)
        assert second._active_tab.path == nested
    finally:
        _close(second)


def test_closing_in_the_trash_keeps_the_last_real_directory(
    gtk_display, tmp_path: Path
) -> None:
    """The virtual trash is not a directory: it must not erase the memory."""
    from volna.display import JsonViewSettingsStore, SettingsPaths
    from volna.trash import is_trash_location

    paths = SettingsPaths(
        directory=tmp_path / "config", file=tmp_path / "config" / "settings.json"
    )
    work = tmp_path / "work"
    work.mkdir()
    trash = tmp_path / "trash"
    trash.mkdir()

    window = _main_window(
        work,
        trash_uri=trash.as_uri(),
        settings_store=JsonViewSettingsStore(paths),
    )
    try:
        window.present()
        _pump_seconds(0.1)
        window._trash.rail_button.emit("clicked")
        _pump_seconds(0.1)
        assert is_trash_location(window._active_tab.path)
    finally:
        _close(window)

    document = JsonViewSettingsStore(paths).load()
    assert document.last_directory == str(work)


# -- renaming a listing entry (issue #80) ------------------------------------


def _rename_window(window: object):
    return window._renames.window


def _rename_entry_field(window: object):
    fields = _by_class(_rename_window(window).widget, "volna-preset-dialog-entry")
    assert len(fields) == 1
    return fields[0]


def _rename_note(window: object) -> str:
    texts = _by_class(_rename_window(window).widget, "volna-preset-dialog-text")
    assert texts
    return texts[0].get_text()


def _press_key(widget: object, keyval: int) -> bool:
    """Deliver a key press to the widget's key controller (the real handler)."""
    for controller in widget.observe_controllers():
        if type(controller).__name__ == "EventControllerKey":
            return bool(controller.emit("key-pressed", keyval, 0, 0))

    raise AssertionError("the widget has no key controller")


def _open_rename(tab: object, name: str) -> None:
    _select_items(tab, name)
    assert tab._on_item_context(_entry_item(tab, name), 10.0, 10.0)
    _item_menu_button(tab, "Переименовать…").emit("clicked")
    _pump_seconds(0.1)


def _entry_names(tab: object) -> list[str]:
    return sorted(entry.name for entry in tab.model.entries())


def test_the_row_menu_names_the_rename_before_delete(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt")
        assert tab._on_item_context(_entry_item(tab, "a.txt"), 10.0, 10.0)

        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Переименовать…",
            "Удалить",
        ]
    finally:
        _close(window)


def test_the_trash_menu_has_no_rename(gtk_display, tmp_path: Path) -> None:
    from volna.core import ScanState

    trash = tmp_path / "trash"
    trash.mkdir()
    (trash / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path, trash_uri=trash.as_uri())
    try:
        window.present()
        window._trash.rail_button.emit("clicked")
        tab = window._active_tab
        assert tab is not None
        assert _pump_until(lambda: tab.model.state is ScanState.READY)
        entry = tab.model.entries()[0]
        _select_items(tab, entry.name)

        assert tab._on_item_context(tab._item(entry), 10.0, 10.0)
        assert _item_menu_labels(tab) == ["Восстановить"]
    finally:
        _close(window)


def test_the_rename_window_is_modeless_and_starts_on_the_current_name(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")

        rename = _rename_window(window)
        assert rename.is_open
        assert not rename._root.get_modal(), "the window must not block the main one"
        assert _rename_entry_field(window).get_text() == "a.txt"
        # A modeless window must be movable: that needs a title bar.
        assert rename._root.get_decorated()
        assert rename._root.get_title() == "Переименовать"
    finally:
        _close(window)


def test_the_initial_selection_covers_the_stem_of_a_file(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "archive.tar.gz").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "archive.tar.gz")
        _pump_seconds(0.2)

        field = _rename_entry_field(window)
        assert field.get_selection_bounds() == (0, len("archive.tar"))
    finally:
        _close(window)


def test_a_directory_is_selected_whole_in_the_rename_window(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "photos.2026").mkdir()

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "photos.2026")
        _pump_seconds(0.2)

        field = _rename_entry_field(window)
        assert field.get_selection_bounds() == (0, len("photos.2026"))
    finally:
        _close(window)


def test_an_unchanged_name_closes_the_window_without_a_write(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")

        _rename_entry_field(window).emit("activate")

        assert not _rename_window(window).is_open
        assert (tmp_path / "a.txt").exists()
        assert not [
            event for event in window._journal.events() if event.source == "files"
        ]
    finally:
        _close(window)


def test_escape_closes_the_window_without_a_write(gtk_display, tmp_path: Path) -> None:
    from gi.repository import Gdk

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        field = _rename_entry_field(window)
        field.set_text("b.txt")

        assert _press_key(field, Gdk.KEY_Escape)

        assert not _rename_window(window).is_open
        assert (tmp_path / "a.txt").exists()
        assert not (tmp_path / "b.txt").exists()
    finally:
        _close(window)


def test_a_second_request_raises_the_open_window_and_keeps_its_state(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        _rename_entry_field(window).set_text("typed")

        _open_rename(tab, "b.txt")

        assert _rename_window(window).is_open
        assert _rename_entry_field(window).get_text() == "typed"
    finally:
        _close(window)


def test_the_window_keeps_its_target_across_a_navigation(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        _rename_entry_field(window).set_text("b.txt")

        assert tab.navigate(tmp_path / "sub")
        assert _pump_until(lambda: tab.path == tmp_path / "sub")
        # A tab switch must not change the target either.
        window._open_tab(tmp_path)
        _pump_seconds(0.2)

        _rename_entry_field(window).emit("activate")

        assert _pump_until(lambda: (tmp_path / "b.txt").exists())
        assert not (tmp_path / "a.txt").exists()
    finally:
        _close(window)


def test_the_listing_shows_the_new_name_without_a_rescan(
    gtk_display, tmp_path: Path
) -> None:
    from volna.core import Event, ScanState

    (tmp_path / "a.txt").write_text("payload", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        states: list[object] = []
        tab.model.subscribe(Event.SCAN_STATE, lambda state, _gen: states.append(state))
        _open_rename(tab, "a.txt")
        _rename_entry_field(window).set_text("b.txt")

        _rename_entry_field(window).emit("activate")

        assert _pump_until(lambda: "b.txt" in _entry_names(tab))
        _pump_seconds(0.2)
        assert _entry_names(tab) == ["b.txt"]
        assert ScanState.SCANNING not in states
        assert not _rename_window(window).is_open
    finally:
        _close(window)


def test_the_rename_is_one_journal_row_and_no_operation_or_status_line(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        _rename_entry_field(window).set_text("b.txt")

        _rename_entry_field(window).emit("activate")

        assert _pump_until(lambda: not _rename_window(window).is_open)
        rows = [event for event in window._journal.events() if event.source == "files"]
        assert len(rows) == 1
        assert rows[0].message == "Переименовано: a.txt → b.txt"
        assert window._operations.operations() == ()
        assert _status_text(window) != "Переименовано: a.txt → b.txt"
    finally:
        _close(window)


def test_a_rejected_name_keeps_the_text_and_says_why(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")

        for typed, reason in (
            ("", "Имя не может быть пустым"),
            ("..", "Служебное имя"),
            ("a/b", "«/»"),
        ):
            field = _rename_entry_field(window)
            field.set_text(typed)
            field.emit("activate")

            assert _rename_window(window).is_open
            assert reason in _rename_note(window)
            assert _rename_entry_field(window).get_text() == typed
            assert (tmp_path / "a.txt").exists()
    finally:
        _close(window)


def test_an_occupied_name_is_refused_and_the_error_stays_in_the_window(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("source", encoding="utf-8")
    (tmp_path / "b.txt").write_text("target", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        _rename_entry_field(window).set_text("b.txt")

        _rename_entry_field(window).emit("activate")

        assert _pump_until(lambda: "занято" in _rename_note(window))
        assert _rename_window(window).is_open
        assert _rename_entry_field(window).get_text() == "b.txt"
        assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "source"
        assert (tmp_path / "b.txt").read_text(encoding="utf-8") == "target"
    finally:
        _close(window)


def test_the_window_waits_while_the_rename_runs(gtk_display, tmp_path: Path) -> None:
    import threading

    from volna.files.rename import RenameKind, RenameResult

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    started = threading.Event()
    release = threading.Event()

    def renamer(target, directory, new_name):
        started.set()
        release.wait(5)
        (directory / target.name).rename(directory / new_name)
        return RenameResult(target, RenameKind.RENAMED, directory / new_name)

    window = _main_window(tmp_path, renamer=renamer)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        field = _rename_entry_field(window)
        field.set_text("b.txt")
        field.emit("activate")

        assert started.wait(5)
        _pump_seconds(0.1)
        assert _rename_window(window).is_busy
        assert not _rename_entry_field(window).get_sensitive()
        assert _rename_note(window) == "Переименование…"

        # A second request while the job runs must not open anything new.
        _open_rename(tab, "a.txt")
        assert _rename_window(window).is_open

        release.set()
        assert _pump_until(lambda: not _rename_window(window).is_open)
        assert (tmp_path / "b.txt").exists()
    finally:
        release.set()
        _close(window)


def test_renaming_a_directory_moves_the_open_tabs_and_their_history(
    gtk_display, tmp_path: Path
) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "2026").mkdir()
    (photos / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        # A tab inside the directory, and its history remembers the directory.
        assert tab.navigate(photos)
        assert _pump_until(lambda: tab.path == photos)
        assert tab.navigate(photos / "2026")
        assert _pump_until(lambda: tab.path == photos / "2026")

        back = tab
        back.navigate(tmp_path)
        assert _pump_until(lambda: back.path == tmp_path)
        _pump_seconds(0.2)

        _open_rename(back, "photos")
        _rename_entry_field(window).set_text("pictures")
        _rename_entry_field(window).emit("activate")

        assert _pump_until(lambda: (tmp_path / "pictures").exists())
        assert _pump_until(lambda: back.path == tmp_path)
        _pump_seconds(0.2)
        assert [entry.name for entry in back.model.entries()] == ["pictures"]
        # The history kept the trail and moved the path with the directory.
        assert _pump_until(lambda: (tmp_path / "pictures" / "2026").is_dir())
        assert _pump_until(
            lambda: (
                back._history.entries
                == (
                    tmp_path,
                    tmp_path / "pictures",
                    tmp_path / "pictures" / "2026",
                    tmp_path,
                )
            )
        )
    finally:
        _close(window)


def test_renaming_a_directory_moves_the_bookmark_and_saves_it(
    gtk_display, tmp_path: Path
) -> None:
    from volna.bookmarks.store import MemoryBookmarkStore

    photos = tmp_path / "photos"
    photos.mkdir()
    store = MemoryBookmarkStore()

    window = _main_window(tmp_path, bookmark_store=store)
    try:
        window.present()
        tab = _ready_tab(window)
        window._bookmarks.toggle(photos)
        _pump_seconds(0.1)
        assert [bookmark.path for bookmark in store.saved] == [photos]

        _open_rename(tab, "photos")
        _rename_entry_field(window).set_text("pictures")
        _rename_entry_field(window).emit("activate")

        assert _pump_until(lambda: (tmp_path / "pictures").exists())
        assert _pump_until(
            lambda: (
                [bookmark.path for bookmark in store.saved] == [tmp_path / "pictures"]
            )
        )
        assert store.saved[0].label == "photos"
    finally:
        _close(window)


def test_a_rename_keeps_the_object_selected(gtk_display, tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt")
        _open_rename(tab, "a.txt")
        _rename_entry_field(window).set_text("b.txt")
        _rename_entry_field(window).emit("activate")

        assert _pump_until(lambda: not _rename_window(window).is_open)
        assert tab.selected_paths == frozenset({str(tmp_path / "b.txt")})
    finally:
        _close(window)


def test_the_rename_item_and_window_work_in_all_three_view_modes(
    gtk_display, tmp_path: Path
) -> None:
    from volna.display import ViewMode

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        for mode in (ViewMode.DETAILS, ViewMode.ICONS, ViewMode.COLUMNS):
            tab.update_view_settings(view_mode=mode)
            _pump_seconds(0.2)
            assert tab._settings.view_mode is mode
            _open_rename(tab, "a.txt")
            assert _rename_window(window).is_open, mode
            assert _rename_entry_field(window).get_text() == "a.txt", mode
            _rename_window(window).cancel()
            _pump_seconds(0.1)
    finally:
        _close(window)


def test_a_failed_rename_keeps_the_window_and_writes_an_error_row(
    gtk_display, tmp_path: Path
) -> None:
    """The object vanished while the window was open: nothing changes, and the
    window keeps the typed name while the journal explains the failure."""
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        field = _rename_entry_field(window)
        field.set_text("b.txt")
        (tmp_path / "a.txt").unlink()

        field.emit("activate")

        assert _pump_until(lambda: "исчез" in _rename_note(window))
        assert _rename_window(window).is_open
        assert _rename_entry_field(window).get_text() == "b.txt"
        assert not (tmp_path / "b.txt").exists()
        rows = [event for event in window._journal.events() if event.source == "files"]
        assert len(rows) == 1
        assert rows[0].level == "error"
        assert rows[0].message == "Не удалось переименовать: a.txt → b.txt"
        assert rows[0].detail
    finally:
        _close(window)


def test_an_error_from_the_backend_is_shown_and_journalled(
    gtk_display, tmp_path: Path
) -> None:
    from volna.files.rename import RenameKind, RenameResult, RenameTarget

    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    def renamer(target, _directory, _new_name):
        return RenameResult(
            RenameTarget(target.path, target.name, False),
            RenameKind.FAILED,
            error="Каталог доступен только для чтения",
            detail="EACCES: Permission denied",
        )

    window = _main_window(tmp_path, renamer=renamer)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        field = _rename_entry_field(window)
        field.set_text("b.txt")
        field.emit("activate")

        assert _pump_until(lambda: "только для чтения" in _rename_note(window))
        assert _rename_window(window).is_open
        rows = [event for event in window._journal.events() if event.source == "files"]
        assert len(rows) == 1
        assert rows[0].detail == "EACCES: Permission denied"
        assert (tmp_path / "a.txt").exists()
    finally:
        _close(window)


def test_a_real_right_click_on_an_unselected_row_selects_it_and_opens_its_menu(
    gtk_display, tmp_path: Path
) -> None:
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text(name, encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "b.txt")
        _pump_seconds(0.2)

        marked = next(
            widget
            for widget in _walk(window)
            if getattr(widget, "volna_item", None) is not None
            and widget.volna_item.name == "a.txt"
        )
        x, y = _root_point(window, marked)
        _fake_click(x, y, button=3)
        _pump_seconds(0.2)

        assert tab._context_popover is not None
        assert tab.selected_paths == frozenset({str(tmp_path / "a.txt")})
        assert _item_menu_labels(tab) == [
            "Открыть",
            "Копировать",
            "Вырезать",
            "Копировать имя",
            "Переименовать…",
            "Удалить",
        ]
        tab._popdown_item_menu()
    finally:
        _close(window)


def test_renaming_a_directory_moves_a_hidden_tab_inside_it(
    gtk_display, tmp_path: Path
) -> None:
    """Every open tab is updated, not only the active one."""
    photos = tmp_path / "photos"
    (photos / "2026").mkdir(parents=True)

    window = _main_window(tmp_path)
    try:
        window.present()
        inside = _ready_tab(window)
        assert inside.navigate(photos / "2026")
        assert _pump_until(lambda: inside.path == photos / "2026")

        # The rename happens from a tab that shows the parent directory.
        parent = window._open_tab(tmp_path)
        assert _pump_until(lambda: parent.path == tmp_path)
        _pump_seconds(0.2)
        assert window._active_tab is parent

        _open_rename(parent, "photos")
        _rename_entry_field(window).set_text("pictures")
        _rename_entry_field(window).emit("activate")

        assert _pump_until(lambda: inside.path == tmp_path / "pictures" / "2026")
    finally:
        _close(window)


def test_losing_focus_neither_applies_nor_cancels_the_rename(
    gtk_display, tmp_path: Path
) -> None:
    """The window is modeless: the user may go back to the main window."""
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        _rename_entry_field(window).set_text("b.txt")

        # The main window takes the focus back; nothing about the rename may
        # change because of that.
        window.present()
        _pump_seconds(0.3)

        assert _rename_window(window).is_open
        assert _rename_entry_field(window).get_text() == "b.txt"
        assert (tmp_path / "a.txt").exists()
        assert not (tmp_path / "b.txt").exists()
        assert not [
            event for event in window._journal.events() if event.source == "files"
        ]
    finally:
        _close(window)


def test_the_rename_window_survives_its_title_bar_close(
    gtk_display, tmp_path: Path
) -> None:
    """Closing from the title bar hides it; it must open again, not stay black."""
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _open_rename(tab, "a.txt")
        rename = _rename_window(window)

        rename._root.close()
        _pump_seconds(0.2)

        assert not rename.is_open
        # The same object comes back: a destroyed window would paint empty.
        _open_rename(tab, "a.txt")
        assert rename.is_open
        assert _rename_entry_field(window).get_text() == "a.txt"
    finally:
        _close(window)


def test_the_dialog_card_stays_borderless_by_default(
    gtk_display, tmp_path: Path
) -> None:
    """Confirmations keep the card look; only the rename window is decorated."""
    from volna.dialogs import dialog_card

    window = _main_window(tmp_path)
    try:
        window.present()
        _pump_seconds(0.1)
        card_window, _card = dialog_card(window)
        decorated, _card = dialog_card(window, modal=False, decorated=True)
        try:
            assert not card_window.get_decorated()
            assert card_window.get_modal()
            assert decorated.get_decorated()
            assert not decorated.get_modal()
        finally:
            card_window.destroy()
            decorated.destroy()
    finally:
        _close(window)


def _press_ctrl(tab, key: str) -> bool:
    from gi.repository import Gdk

    keyval = {"c": Gdk.KEY_c, "x": Gdk.KEY_x, "v": Gdk.KEY_v}[key]
    return tab._on_key_pressed(None, keyval, 0, Gdk.ModifierType.CONTROL_MASK)


def test_ctrl_c_ctrl_v_copies_the_selection_into_another_directory(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "dst").mkdir()
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "tree").mkdir()
    (tmp_path / "tree" / "f").write_text("f", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt", "tree")

        assert _press_ctrl(tab, "c")
        window._navigate_active_tab(tmp_path / "dst")
        _wait_for_listing(window)
        assert _press_ctrl(window._active_tab, "v")

        assert _pump_until(lambda: _status_text(window) == "Скопировано: 2")
        assert (tmp_path / "dst" / "tree" / "f").exists()
        assert (tmp_path / "dst" / "a.txt").read_text(encoding="utf-8") == "a"
        # A copy leaves the source and the clipboard in place.
        assert (tmp_path / "a.txt").exists()
        assert window._transfers.clipboard is not None
    finally:
        _close(window)


def test_ctrl_x_ctrl_v_moves_and_clears_the_clipboard(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "dst").mkdir()
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt")

        assert _press_ctrl(tab, "x")
        window._navigate_active_tab(tmp_path / "dst")
        _wait_for_listing(window)
        assert _press_ctrl(window._active_tab, "v")

        assert _pump_until(lambda: _status_text(window) == "Перенесено: a.txt")
        assert not (tmp_path / "a.txt").exists()
        assert (tmp_path / "dst" / "a.txt").exists()
        assert window._transfers.clipboard is None
    finally:
        _close(window)


def test_two_pastes_queue_and_a_conflicting_move_is_partial(
    gtk_display, tmp_path: Path
) -> None:
    from volna.operations import OperationState

    (tmp_path / "dst").mkdir()
    (tmp_path / "dst" / "a.txt").write_text("old", encoding="utf-8")
    (tmp_path / "a.txt").write_text("new", encoding="utf-8")
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _select_items(tab, "a.txt", "b.txt")
        assert _press_ctrl(tab, "x")
        window._navigate_active_tab(tmp_path / "dst")
        _wait_for_listing(window)
        window._transfers.paste()
        window._transfers.paste()

        assert _pump_until(
            lambda: (
                all(op.finished for op in window._operations.operations())
                and len(window._operations.operations()) == 2
            )
        )
        states = [op.state for op in window._operations.operations()]
        assert OperationState.PARTIAL in states
        # The skipped object stays in the source and the destination keeps its
        # own file.
        assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "new"
        assert (tmp_path / "dst" / "a.txt").read_text(encoding="utf-8") == "old"
        assert (tmp_path / "dst" / "b.txt").exists()
    finally:
        _close(window)


def test_ctrl_c_in_a_text_field_is_not_taken_by_the_listing(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)

        # Nothing selected: the key passes on, so a focused entry copies text.
        assert not _press_ctrl(tab, "c")
        assert window._transfers.clipboard is None
    finally:
        _close(window)


def test_cut_entries_are_dimmed_until_the_clipboard_is_replaced(
    gtk_display, tmp_path: Path
) -> None:
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        _pump_seconds(0.3)

        def dimmed() -> set[str]:
            return {
                item.name
                for widget, item in tab._active_view._visible_items()
                if widget.has_css_class("volna-cut")
            }

        _select_items(tab, "a.txt")
        assert _press_ctrl(tab, "x")
        assert dimmed() == {"a.txt"}

        # A copy replaces the clipboard: nothing waits for a move any more.
        _select_items(tab, "b.txt")
        assert _press_ctrl(tab, "c")
        assert dimmed() == set()
    finally:
        _close(window)


# -- window title shows the active tab's location (issue #148) ----------------


def test_window_title_starts_with_the_full_start_path(
    gtk_display, tmp_path: Path
) -> None:
    window = _main_window(tmp_path)
    try:
        assert window.get_title() == f"{tmp_path} — Волна"
    finally:
        _close(window)


def test_window_title_follows_tab_switches_and_navigation(
    gtk_display, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    child = second / "child"
    child.mkdir(parents=True)
    first.mkdir()

    window = _main_window(first)
    try:
        window._open_tab(second)
        assert window.get_title() == f"{second} — Волна"

        window._activate(window._tabs[0])
        assert window.get_title() == f"{first} — Волна"

        window._navigate_active_tab(child)
        assert window.get_title() == f"{child} — Волна"

        window.go_back()
        assert window.get_title() == f"{first} — Волна"
    finally:
        _close(window)


def test_window_title_follows_closing_the_active_tab(
    gtk_display, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._open_tab(second)
        assert window.get_title() == f"{second} — Волна"

        window._close_active_tab()
        assert window._active_tab.path == first
        assert window.get_title() == f"{first} — Волна"
    finally:
        _close(window)


def test_window_title_shows_the_trash_name_for_the_trash(
    gtk_display, tmp_path: Path
) -> None:
    from volna.trash import TRASH_LOCATION

    window = _main_window(tmp_path)
    try:
        window._navigate_active_tab(TRASH_LOCATION)
        assert window.get_title() == "Корзина — Волна"
    finally:
        _close(window)


def test_inactive_tab_navigation_does_not_change_the_window_title(
    gtk_display, tmp_path: Path
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    window = _main_window(first)
    try:
        window._open_tab(second)
        window._activate(window._tabs[0])
        assert window.get_title() == f"{first} — Волна"

        # A background patch on the inactive tab must not touch the title.
        window._tabs[1]._on_change(window._tabs[1])
        assert window.get_title() == f"{first} — Волна"
    finally:
        _close(window)


def test_window_title_follows_a_renamed_active_directory(
    gtk_display, tmp_path: Path
) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()

    window = _main_window(tmp_path)
    try:
        window.present()
        tab = _ready_tab(window)
        assert tab.navigate(photos)
        assert _pump_until(lambda: tab.path == photos)
        assert window.get_title() == f"{photos} — Волна"

        photos.rename(tmp_path / "pictures")
        assert tab.retarget(photos, tmp_path / "pictures")

        assert window.get_title() == f"{tmp_path / 'pictures'} — Волна"
    finally:
        _close(window)
