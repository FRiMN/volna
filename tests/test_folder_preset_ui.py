"""System tests for folder-to-preset bindings through the real window."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.display import (  # noqa: E402
    BUILTIN_PRESETS,
    DEFAULT_CAPABILITIES,
    FolderBinding,
    Grouping,
    MemoryFolderPresetsStore,
    MemoryViewSettingsStore,
    Preset,
    ViewSettings,
    normalize_path,
)
from volna.display.presets_store import MemoryPresetStore  # noqa: E402
from volna.trash import TRASH_LOCATION  # noqa: E402

P0 = BUILTIN_PRESETS[0]  # По умолчанию
P1 = BUILTIN_PRESETS[2]  # Без группировки
P2 = BUILTIN_PRESETS[1]  # Крупные значки


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _pump(seconds: float = 0.05) -> None:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def _pump_until(condition: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _pump(0.02)
        if condition():
            return True
    return False


def _window(
    path: Path,
    *,
    presets: object = None,
    folders: object = None,
    settings: ViewSettings | None = None,
    settings_store: object = None,
):
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    return MainWindow(
        snapshot=WindowSnapshot(start_path=path, view=settings or ViewSettings()),
        services=WindowServices(
            settings_store=settings_store or MemoryViewSettingsStore(),
            preset_store=presets or MemoryPresetStore(),
            folder_presets_store=folders or MemoryFolderPresetsStore(),
        ),
    )


def _close(window: object) -> None:
    for dialog in (
        window._presets.save_dialog,
        window._presets.rename_dialog,
        window._presets.delete_dialog,
    ):
        dialog.close()
    if getattr(window, "_settings_window", None) is not None:
        window._settings_window.close()
    window._on_close_request()
    window.destroy()
    _pump(0.03)


@pytest.fixture
def window_factory(gtk_display, project_theme) -> Iterator[Callable[..., object]]:
    created: list[object] = []

    def factory(path: Path, **kwargs: object) -> object:
        window = _window(path, **kwargs)
        created.append(window)
        return window

    yield factory

    for window in created:
        _close(window)


def _tree(root: Path) -> dict[str, Path]:
    paths = {
        "p": root / "p",
        "x": root / "x",
        "a": root / "a",
        "ab": root / "a" / "b",
        "abc": root / "a" / "b" / "c",
        "abc_sibling": root / "a" / "bc",
    }
    for name in ("p", "x", "a", "ab", "abc", "abc_sibling"):
        paths[name].mkdir(parents=True, exist_ok=True)
    return paths


def _navigate(window: object, path: Path) -> None:
    window.navigate(path)
    _pump(0.05)
    assert window._active_tab.path == Path(normalize_path(path))


def _view_is(window: object, preset: Preset) -> bool:
    expected = preset.settings.normalized(DEFAULT_CAPABILITIES)
    return window._active_tab.view_settings == expected


def _assert_preset(window: object, preset: Preset) -> None:
    assert _view_is(window, preset), (
        f"expected {preset.display_name}, got {window._active_tab.view_settings}"
    )


def _open_panel(window: object) -> None:
    window.present()
    panel = window._view_panel
    panel.open()
    assert _pump_until(lambda: panel.popover.get_visible())
    _pump(0.03)


def _section(window: object) -> object:
    return window._view_panel.presets


def _binding_text(window: object) -> str:
    labels = _by_class(_section(window).widget(), "volna-preset-binding-text")
    assert labels and labels[0].get_visible()
    return labels[0].get_text()


def _binding_toggle(window: object):
    buttons = _by_class(_section(window).widget(), "volna-preset-binding")
    assert len(buttons) == 1
    return buttons[0]


def _binding_actions_visible(window: object) -> bool:
    boxes = _by_class(_section(window).widget(), "volna-preset-binding-actions")
    return bool(boxes and boxes[0].get_visible())


def _expand_binding(window: object) -> None:
    if _binding_actions_visible(window):
        return
    _binding_toggle(window).emit("clicked")
    _pump(0.03)
    assert _binding_actions_visible(window)


def _binding_buttons(window: object) -> list[object]:
    section = _section(window).widget()
    return [
        *_by_class(section, "volna-preset-binding-action"),
        *_by_class(section, "volna-preset-binding-link"),
    ]


def _binding_button_text(button: object) -> str:
    label = button.get_label()
    if label:
        return label
    for widget in _walk(button):
        getter = getattr(widget, "get_text", None)
        if getter is not None:
            return getter()
    return ""


def _binding_button(window: object, label: str):
    for button in _binding_buttons(window):
        if _binding_button_text(button) == label:
            return button
    raise AssertionError(f"binding action {label!r} not found")


def _binding_labels(window: object) -> list[str]:
    return [_binding_button_text(button) for button in _binding_buttons(window)]


def _press_key(name: str = "Return") -> None:
    """A real key press (XTest), the way keyboard activation reaches the link."""
    import ctypes
    import ctypes.util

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
    xtst.XTestFakeKeyEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_ulong,
    ]

    display = x11.XOpenDisplay(None)
    assert display, "cannot open the X display"
    try:
        keycode = x11.XKeysymToKeycode(display, x11.XStringToKeysym(name.encode()))
        xtst.XTestFakeKeyEvent(display, keycode, True, 0)
        xtst.XTestFakeKeyEvent(display, keycode, False, 0)
        x11.XFlush(display)
    finally:
        x11.XCloseDisplay(display)


def _binding_focus(window: object):
    """The focused control when it is one of the binding controls."""
    focus = window.get_focus()
    toggle = _binding_toggle(window)
    if focus is toggle or focus in _binding_buttons(window):
        return focus
    return None


def _click_binding(window: object, label: str) -> None:
    _expand_binding(window)
    _binding_button(window, label).emit("clicked")
    _pump(0.05)


def _dialog_button(dialog: object, label: str):
    for button in _by_class(dialog.widget, "volna-preset-dialog-button"):
        if button.get_label() == label:
            return button
    raise AssertionError(f"dialog button {label!r} not found")


def _apply_preset(window: object, preset_id: str) -> None:
    window._presets.apply_preset(preset_id)
    _pump(0.03)


def _make_manual(window: object, zoom: int = 77) -> None:
    window._view_panel._on_change({"zoom": zoom})
    _pump(0.03)


# -- rules, base and temporary view -----------------------------------------


def test_deepest_rule_wins_and_segment_boundaries_hold(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (
            FolderBinding(normalize_path(paths["a"]), P1.id),
            FolderBinding(normalize_path(paths["ab"]), P2.id),
        )
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _assert_preset(window, P0)

    _navigate(window, paths["a"])
    _assert_preset(window, P1)
    _navigate(window, paths["abc_sibling"])
    _assert_preset(window, P1)
    _navigate(window, paths["abc"])
    _assert_preset(window, P2)
    _navigate(window, paths["ab"])
    _assert_preset(window, P2)
    _navigate(window, paths["a"])
    _assert_preset(window, P1)


def test_a_bound_preset_carries_group_folders(window_factory, tmp_path: Path) -> None:
    paths = _tree(tmp_path)
    preset = Preset(
        "custom-a",
        "Фото",
        ViewSettings(grouping=Grouping.SIZE, group_folders=True),
    )
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), preset.id),)
    )
    window = window_factory(
        paths["p"],
        presets=MemoryPresetStore((preset,)),
        folders=folders,
        settings=P0.settings,
    )

    _navigate(window, paths["a"])
    _assert_preset(window, preset)
    assert window._active_tab.view_settings.group_folders is True
    _open_panel(window)
    checks = [
        widget
        for widget in _by_class(window._view_panel.popover, "volna-check")
        if widget.get_label() == "Папки отдельной группой"
    ]
    assert len(checks) == 1
    assert checks[0].get_active()
    assert checks[0].get_sensitive()


def test_exit_restores_the_base_after_nested_rules(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (
            FolderBinding(normalize_path(paths["a"]), P1.id),
            FolderBinding(normalize_path(paths["ab"]), P2.id),
        )
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)

    _navigate(window, paths["a"])
    _assert_preset(window, P1)
    _navigate(window, paths["ab"])
    _assert_preset(window, P2)
    _navigate(window, paths["x"])
    _assert_preset(window, P0)

    _navigate(window, paths["a"])
    _assert_preset(window, P1)
    _navigate(window, paths["x"])
    _assert_preset(window, P0)


def test_manual_change_in_an_unbound_folder_becomes_the_base(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _make_manual(window, zoom=80)
    manual = window._active_tab.view_settings

    _navigate(window, paths["a"])
    _assert_preset(window, P1)
    _navigate(window, paths["x"])
    assert window._active_tab.view_settings == manual


def test_manual_and_preset_changes_inside_a_bound_folder_are_temporary(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)

    _navigate(window, paths["a"])
    _assert_preset(window, P1)
    _make_manual(window, zoom=80)
    _navigate(window, paths["x"])
    _assert_preset(window, P0)

    _navigate(window, paths["a"])
    _assert_preset(window, P1)
    _apply_preset(window, P2.id)
    _assert_preset(window, P2)
    assert window._active_tab.is_temporary
    _navigate(window, paths["x"])
    _assert_preset(window, P0)
    _navigate(window, paths["a"])
    _assert_preset(window, P1)


def test_broken_rule_ends_the_temporary_view_and_reports_it(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (
            FolderBinding(normalize_path(paths["a"]), P1.id),
            FolderBinding(normalize_path(paths["ab"]), "gone"),
        )
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)

    _navigate(window, paths["a"])
    _assert_preset(window, P1)
    _navigate(window, paths["abc"])
    _assert_preset(window, P0)
    assert not window._active_tab.is_temporary
    _open_panel(window)
    assert "пресет не найден" in (_binding_text(window) or "")
    _expand_binding(window)
    assert any(label.startswith("Закрепить") for label in _binding_labels(window))
    assert "Снять привязку" not in _binding_labels(window)


def test_new_tab_inherits_the_base_not_the_temporary_view(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _navigate(window, paths["a"])
    _assert_preset(window, P1)
    first = window._active_tab

    second = window._open_tab(paths["a"])
    _pump(0.05)
    assert second is not first
    _assert_preset(window, P1)
    assert second.persisted_view_settings == P0.settings.normalized(
        DEFAULT_CAPABILITIES
    )
    _navigate(window, paths["x"])
    _assert_preset(window, P0)

    window._activate(first)
    _pump(0.03)
    _assert_preset(window, P1)


def test_new_tab_from_a_bound_folder_returns_to_the_same_base(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _navigate(window, paths["a"])
    _assert_preset(window, P1)

    _new = window._open_tab(paths["x"])
    _pump(0.05)
    _assert_preset(window, P0)


def test_switching_tabs_does_not_reapply_the_rule(
    gtk_display, project_theme, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    window = _window(paths["p"], folders=folders, settings=P0.settings)
    try:
        _navigate(window, paths["a"])
        _assert_preset(window, P1)
        first = window._active_tab
        _make_manual(window, zoom=80)
        manual = first.view_settings

        second = window._open_tab(paths["x"])
        _pump(0.03)
        _assert_preset(window, P0)

        window._activate(first)
        _pump(0.03)
        assert first.view_settings == manual
        assert first.is_temporary

        window._activate(second)
        _pump(0.03)
        _assert_preset(window, P0)
    finally:
        _close(window)


def test_startup_closed_and_reopened_in_a_bound_folder_keeps_the_base(
    gtk_display, project_theme, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    settings_store = MemoryViewSettingsStore(view=P0.settings)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    first = _window(
        paths["a"],
        settings_store=settings_store,
        folders=folders,
        settings=P0.settings,
    )
    try:
        _pump(0.05)
        _assert_preset(first, P1)
        assert first._active_tab.persisted_view_settings == P0.settings.normalized(
            DEFAULT_CAPABILITIES
        )
        first._on_close_request()
        first.destroy()
        saved = settings_store.load().view
        assert saved == P0.settings.normalized(DEFAULT_CAPABILITIES)
    finally:
        if getattr(first, "_active_tab", None) is not None:
            _close(first)

    second = _window(
        paths["a"],
        settings_store=MemoryViewSettingsStore(view=saved),
        folders=MemoryFolderPresetsStore(
            (FolderBinding(normalize_path(paths["a"]), P1.id),)
        ),
        settings=saved,
    )
    try:
        _pump(0.05)
        _assert_preset(second, P1)
        _navigate(second, paths["x"])
        _assert_preset(second, P0)
    finally:
        _close(second)


# -- binding row, actions and binding changes -------------------------------


def test_binding_action_binds_the_active_preset_and_shows_the_row(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore()
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _open_panel(window)
    assert _binding_text(window) == "Вид папки: не задан"
    assert not _binding_actions_visible(window)
    assert _binding_labels(window) == []
    _expand_binding(window)
    assert _binding_labels(window) == ["Привязать папку к пресету"]
    bind = _binding_button(window, "Привязать папку к пресету")
    assert P0.display_name in (bind.get_tooltip_text() or "")

    _click_binding(window, "Привязать папку к пресету")

    assert _binding_text(window) == f"Папка и вложенные: «{P0.display_name}» · временно"
    assert folders.saved == (FolderBinding(normalize_path(paths["p"]), P0.id),)
    assert window._view_panel.popover.get_visible()
    status = _by_class(window, "volna-status")[0].get_text()
    assert "привязана" in status
    assert _binding_labels(window) == ["Снять привязку"]
    assert "При выходе вернётся: «По умолчанию»" in (
        _by_class(_section(window).widget(), "volna-preset-binding")[
            0
        ].get_tooltip_text()
    )


def test_keyboard_binding_action_keeps_focus_in_the_block(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P0.id),)
    )
    window = window_factory(paths["a"], folders=folders, settings=P0.settings)
    _open_panel(window)
    _expand_binding(window)
    assert _binding_labels(window) == ["Снять привязку"]
    unbind = _binding_button(window, "Снять привязку")
    unbind.grab_focus()
    _pump(0.05)
    assert window.get_focus() is unbind

    _press_key()
    _pump(0.2)

    assert _binding_labels(window) == ["Привязать папку к пресету"]
    focus = _binding_focus(window)
    assert focus is not None
    assert focus.get_sensitive()


def test_keyboard_replacing_the_binding_keeps_focus_in_the_block(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P0.id),)
    )
    window = window_factory(paths["a"], folders=folders, settings=P0.settings)
    _apply_preset(window, P2.id)
    _open_panel(window)
    _expand_binding(window)
    replace_label = f"Заменить на «{P2.display_name}»"
    assert _binding_labels(window) == [replace_label, "Снять привязку"]
    replace = _binding_button(window, replace_label)
    replace.grab_focus()
    _pump(0.05)
    assert window.get_focus() is replace

    _press_key()
    _pump(0.2)

    assert _binding_labels(window) == ["Снять привязку"]
    focus = _binding_focus(window)
    assert focus is not None
    assert focus.get_sensitive()


def test_keyboard_unbind_falls_back_to_the_binding_row(
    window_factory, tmp_path: Path
) -> None:
    """When no action link stays actionable, focus goes to the binding state row.

    The base view here is manual, so after unbinding, «Привязать папку к
    пресету» is disabled and cannot take focus; without an explicit fallback
    the destroyed link sends focus to an unrelated panel control.
    """
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P0.id),)
    )
    window = window_factory(paths["a"], folders=folders, settings=ViewSettings(zoom=77))
    _pump(0.05)
    _assert_preset(window, P0)
    _make_manual(window, zoom=50)
    _open_panel(window)
    _expand_binding(window)
    assert _binding_labels(window) == ["Заменить привязку", "Снять привязку"]
    unbind = _binding_button(window, "Снять привязку")
    unbind.grab_focus()
    _pump(0.05)
    assert window.get_focus() is unbind

    _press_key()
    _pump(0.2)

    assert _binding_labels(window) == ["Привязать папку к пресету"]
    assert not _binding_button(window, "Привязать папку к пресету").get_sensitive()
    focus = _binding_focus(window)
    assert focus is _binding_toggle(window)
    assert focus.get_sensitive()


def test_binding_in_an_unbound_folder_starts_a_temporary_layer(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore()
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _open_panel(window)
    _click_binding(window, "Привязать папку к пресету")
    assert window._active_tab.is_temporary

    _make_manual(window, zoom=80)
    _navigate(window, paths["x"])
    _assert_preset(window, P0)


def test_binding_actions_collapse_and_reset_when_the_panel_reopens(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    window = window_factory(
        paths["p"],
        folders=MemoryFolderPresetsStore(),
        settings=P0.settings,
    )
    _open_panel(window)
    assert not _binding_actions_visible(window)
    toggle = _binding_toggle(window)
    assert not toggle.has_css_class("is-expanded")

    _expand_binding(window)
    assert _binding_labels(window) == ["Привязать папку к пресету"]
    assert toggle.has_css_class("is-expanded")
    chevron = _by_class(toggle, "volna-preset-binding-chevron")
    assert len(chevron) == 1
    image_file = chevron[0].get_property("file")
    assert image_file is not None
    assert (
        Path(image_file if isinstance(image_file, str) else image_file.get_path()).name
        == "down.svg"
    )

    _binding_toggle(window).emit("clicked")
    _pump(0.03)
    assert not _binding_actions_visible(window)
    assert not toggle.has_css_class("is-expanded")

    _expand_binding(window)
    window._view_panel.close()
    _pump(0.03)
    _open_panel(window)
    assert not _binding_actions_visible(window)
    assert _binding_labels(window) == []


def test_inherited_binding_can_be_overridden_and_unbound(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    window = window_factory(paths["p"], folders=folders, settings=P2.settings)
    _navigate(window, paths["ab"])
    _assert_preset(window, P1)
    _open_panel(window)

    origin = normalize_path(paths["a"])
    assert (
        _binding_text(window)
        == f"Наследуется от {origin}: «{P1.display_name}» · временно"
    )
    _expand_binding(window)
    assert _binding_labels(window) == [f"Закрепить «{P1.display_name}» для этой папки"]

    _click_binding(window, f"Закрепить «{P1.display_name}» для этой папки")
    assert folders.saved is not None
    assert any(
        binding.path == normalize_path(paths["ab"]) and binding.preset_id == P1.id
        for binding in folders.saved
    )
    assert _binding_text(window) == f"Папка и вложенные: «{P1.display_name}» · временно"

    _click_binding(window, "Снять привязку")
    assert (
        _binding_text(window)
        == f"Наследуется от {origin}: «{P1.display_name}» · временно"
    )
    _navigate(window, paths["x"])
    _assert_preset(window, P2)


def test_unbinding_the_active_rule_recalculates_immediately(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (
            FolderBinding(normalize_path(paths["a"]), P1.id),
            FolderBinding(normalize_path(paths["ab"]), P2.id),
        )
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _navigate(window, paths["ab"])
    _assert_preset(window, P2)
    _open_panel(window)
    _click_binding(window, "Снять привязку")

    _assert_preset(window, P1)
    assert _binding_text(window) == (
        f"Наследуется от {normalize_path(paths['a'])}: «{P1.display_name}» · временно"
    )

    _navigate(window, paths["a"])
    _click_binding(window, "Снять привязку")
    _assert_preset(window, P0)
    assert not window._active_tab.is_temporary


def test_without_an_active_preset_binding_is_disabled_with_an_explanation(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    window = window_factory(paths["p"], folders=MemoryFolderPresetsStore())
    _open_panel(window)
    _make_manual(window, zoom=77)
    _open_panel(window)
    _expand_binding(window)

    button = _binding_button(window, "Привязать папку к пресету")
    assert not button.get_sensitive()
    assert "Настроено вручную" in (button.get_tooltip_text() or "")
    assert not _by_class(_section(window).widget(), "volna-preset-binding-hint")
    window._presets.bind_current_preset()
    _pump(0.03)
    assert window._presets.folder_book.bindings == ()
    assert not window._active_tab.is_temporary


def test_manual_view_does_not_replace_an_existing_binding(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    window = window_factory(paths["a"], folders=folders, settings=P0.settings)
    _assert_preset(window, P1)
    _make_manual(window, zoom=77)
    _open_panel(window)
    _expand_binding(window)

    replace = _binding_button(window, "Заменить привязку")
    assert not replace.get_sensitive()
    assert _binding_button(window, "Снять привязку").get_sensitive()
    assert window._presets.folder_book.bindings == (
        FolderBinding(normalize_path(paths["a"]), P1.id),
    )
    window._presets.bind_current_preset()
    _pump(0.03)
    assert window._presets.folder_book.bindings == (
        FolderBinding(normalize_path(paths["a"]), P1.id),
    )


def test_binding_actions_are_unavailable_in_the_trash(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    window = window_factory(paths["p"], folders=MemoryFolderPresetsStore())
    _open_panel(window)
    window._navigate_active_tab(TRASH_LOCATION)
    _pump(0.05)
    window._view_panel.sync()

    assert _binding_text(window) == "Вид папки: недоступно в корзине"
    assert _binding_labels(window) == []
    assert not _binding_toggle(window).get_sensitive()
    assert not _binding_actions_visible(window)


def test_rename_keeps_the_binding_and_updates_the_row(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    preset = Preset("custom-a", "Фото", P2.settings)
    window = window_factory(
        paths["a"],
        presets=MemoryPresetStore((preset,)),
        folders=MemoryFolderPresetsStore(
            (FolderBinding(normalize_path(paths["a"]), "custom-a"),)
        ),
        settings=P0.settings,
    )
    _assert_preset(window, P2)
    window._presets._rename_preset("custom-a", "Снимки")
    _pump(0.03)
    _assert_preset(window, P2)
    _open_panel(window)
    assert "«Снимки»" in (_binding_text(window) or "")


def test_renaming_a_bound_folder_moves_the_rule_and_keeps_the_view(
    gtk_display, project_theme, tmp_path: Path
) -> None:
    from volna.files.rename import RenameTarget
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    root = tmp_path / "root"
    old = root / "b"
    old.mkdir(parents=True)
    folders = MemoryFolderPresetsStore((FolderBinding(normalize_path(old), P2.id),))
    window = MainWindow(
        snapshot=WindowSnapshot(start_path=old, view=P0.settings),
        services=WindowServices(
            settings_store=MemoryViewSettingsStore(),
            preset_store=MemoryPresetStore(),
            folder_presets_store=folders,
        ),
    )
    try:
        window.present()
        _pump(0.1)
        _assert_preset(window, P2)
        _make_manual(window, zoom=77)
        manual = window._active_tab.view_settings
        new = root / "c"

        window._renames.start(RenameTarget(old, "b", True), root)
        rename_window = window._renames.window
        rename_window._entry.set_text("c")
        rename_window._entry.emit("activate")
        assert _pump_until(lambda: new.exists())
        _pump(0.1)

        assert window._active_tab.path == new
        assert window._presets.folder_book.bindings == (
            FolderBinding(normalize_path(new), P2.id),
        )
        assert folders.saved == (FolderBinding(normalize_path(new), P2.id),)
        assert window._active_tab.is_temporary
        assert window._active_tab.view_settings == manual
    finally:
        _close(window)


def test_closing_a_hidden_tab_drops_its_pending_rule_recalc(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _navigate(window, paths["a"])
    hidden = window._active_tab
    other = window._open_tab(paths["x"])
    _pump(0.03)
    assert other is window._active_tab

    window._presets.unbind_folder(normalize_path(paths["a"]))
    assert hidden in window._pending_rule_tabs
    window._close_tab(hidden)
    assert hidden not in window._pending_rule_tabs


def test_overwriting_a_custom_preset_applies_on_the_next_entry_only(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    preset = Preset("custom-a", "Фото", P2.settings)
    window = window_factory(
        paths["p"],
        presets=MemoryPresetStore((preset,)),
        folders=MemoryFolderPresetsStore(
            (FolderBinding(normalize_path(paths["a"]), "custom-a"),)
        ),
        settings=P0.settings,
    )
    _navigate(window, paths["a"])
    _assert_preset(window, P2)
    _navigate(window, paths["x"])
    _assert_preset(window, P0)

    window._presets.book.save("Фото", P1.settings)
    window._presets.persist()
    _pump(0.03)
    _assert_preset(window, P0)
    _navigate(window, paths["a"])
    _assert_preset(window, P1)


def test_a_builtin_id_binding_resolves_through_an_override_and_back(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    window = window_factory(
        paths["p"],
        folders=MemoryFolderPresetsStore(
            (FolderBinding(normalize_path(paths["a"]), P2.id),)
        ),
        settings=P0.settings,
    )
    _navigate(window, paths["a"])
    _assert_preset(window, P2)
    _navigate(window, paths["x"])

    override_settings = ViewSettings(
        view_mode=P1.settings.view_mode,
        grouping=P1.settings.grouping,
        zoom=90,
    )
    override = window._presets.book.save(P2.display_name, override_settings)
    window._presets.persist()
    _pump(0.03)
    _navigate(window, paths["a"])
    assert window._active_tab.view_settings == override.settings.normalized(
        DEFAULT_CAPABILITIES
    )

    window._presets._delete_preset(override.id)
    _pump(0.03)
    _navigate(window, paths["x"])
    _navigate(window, paths["a"])
    _assert_preset(window, P2)


# -- settings page and preset deletion --------------------------------------


def test_settings_folders_page_lists_and_removes_rules(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    preset = Preset("custom-a", "Фото", P2.settings)
    folders = MemoryFolderPresetsStore(
        (
            FolderBinding(normalize_path(paths["a"]), "custom-a"),
            FolderBinding(normalize_path(paths["ab"]), "missing"),
        )
    )
    window = window_factory(
        paths["ab"],
        presets=MemoryPresetStore((preset,)),
        folders=folders,
        settings=P0.settings,
    )
    _open_panel(window)
    _assert_preset(window, P0)
    window._view_panel.close()
    _pump(0.03)
    window._open_settings()
    _pump(0.05)
    settings = window._settings_window
    assert settings is not None
    titles = [page.get_title() for page in settings._settings_tabs.get_pages()]
    assert "Папки" in titles

    rows = _by_class(settings, "volna-folder-rule")
    assert len(rows) == 2
    texts = [
        label.get_text()
        for row in rows
        for label in _by_class(row, "volna-folder-rule-path")
    ]
    assert texts == [normalize_path(paths["a"]), normalize_path(paths["ab"])]
    broken = _by_class(settings, "volna-folder-rule-preset")
    assert [label.get_text() for label in broken] == ["Фото", "пресет не найден"]
    assert broken[1].has_css_class("is-broken")

    remove = _by_class(rows[1], "volna-folder-rule-remove")[0]
    remove.emit("clicked")
    _pump(0.05)
    paths_left = [
        label.get_text() for label in _by_class(settings, "volna-folder-rule-path")
    ]
    assert paths_left == [normalize_path(paths["a"])]
    origin = normalize_path(paths["a"])
    assert _binding_text(window) == f"Наследуется от {origin}: «Фото» · временно"
    _assert_preset(window, P2)
    assert folders.saved is not None
    assert len(folders.saved) == 1
    _by_class(settings, "volna-folder-rule-remove")[0].emit("clicked")
    _pump(0.05)
    assert not _by_class(settings, "volna-folder-rule-path")
    assert folders.saved == ()
    assert _binding_text(window) == "Вид папки: не задан"
    _assert_preset(window, P0)


def test_settings_folders_page_shows_empty_state_and_stays_in_sync(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    window = window_factory(
        paths["a"], folders=MemoryFolderPresetsStore(), settings=P0.settings
    )
    _open_panel(window)
    _click_binding(window, "Привязать папку к пресету")
    window._view_panel.close()
    _pump(0.03)
    window._open_settings()
    _pump(0.05)
    settings = window._settings_window
    assert not settings._folders_empty.get_visible()
    assert len(_by_class(settings, "volna-folder-rule")) == 1
    hints = [
        label.get_text() for label in _by_class(settings, "volna-folders-add-hint")
    ]
    assert hints == [
        "Добавить привязку можно в панели «Вид»: выберите пресет "
        "и нажмите «Привязать папку к пресету»."
    ]
    assert hints[0] in [
        label.get_text() for label in _by_class(settings, "volna-settings-hint")
    ]

    _click_binding(window, "Снять привязку")
    _pump(0.05)
    assert settings._folders_empty.get_visible()
    assert not _by_class(settings, "volna-folder-rule")
    assert _by_class(settings, "volna-folders-add-hint")[0].get_visible()


def test_deleting_a_preset_warns_about_bound_folders_and_removes_rules(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    preset = Preset("custom-a", "Фото", P2.settings)
    folders = MemoryFolderPresetsStore(
        (
            FolderBinding(normalize_path(paths["a"]), "custom-a"),
            FolderBinding(normalize_path(paths["ab"]), "custom-a"),
            FolderBinding(normalize_path(paths["x"]), "custom-a"),
        )
    )
    window = window_factory(
        paths["p"],
        presets=MemoryPresetStore((preset,)),
        folders=folders,
        settings=P0.settings,
    )
    _navigate(window, paths["a"])
    _assert_preset(window, P2)
    window._presets.open_delete_dialog("custom-a")
    _pump(0.03)
    dialog = window._presets.delete_dialog
    assert dialog.is_open
    warnings = _by_class(dialog.widget, "volna-preset-dialog-warning")
    assert warnings[0].get_visible()
    assert warnings[0].get_text() == (
        "Пресет привязан к 3 папкам. Привязки будут удалены."
    )

    _dialog_button(dialog, "Удалить").emit("clicked")
    _pump(0.05)
    _assert_preset(window, P0)
    assert window._presets.folder_book.bindings == ()
    assert folders.saved == ()


def test_deleting_a_preset_uses_the_singular_form(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    preset = Preset("custom-a", "Фото", P2.settings)
    window = window_factory(
        paths["p"],
        presets=MemoryPresetStore((preset,)),
        folders=MemoryFolderPresetsStore(
            (FolderBinding(normalize_path(paths["a"]), "custom-a"),)
        ),
        settings=P0.settings,
    )
    window._presets.open_delete_dialog("custom-a")
    _pump(0.03)
    warning = _by_class(
        window._presets.delete_dialog.widget, "volna-preset-dialog-warning"
    )[0]
    assert warning.get_text() == ("Пресет привязан к 1 папке. Привязки будут удалены.")


def test_broken_binding_file_does_not_block_startup(
    gtk_display, project_theme, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    directory = tmp_path / "config"
    directory.mkdir()
    (directory / "folder_presets.json").write_text("{oops", encoding="utf-8")
    from volna.display import SettingsPaths
    from volna.display.folder_presets_store import JsonFolderPresetsStore

    storage = SettingsPaths(directory=directory, file=directory / "settings.json")
    window = _window(
        paths["p"],
        folders=JsonFolderPresetsStore(storage),
        settings=P0.settings,
    )
    try:
        _pump(0.05)
        assert window._presets.folder_book.bindings == ()
        assert _pump_until(
            lambda: "повреждён" in _by_class(window, "volna-status")[0].get_text()
        )
    finally:
        _close(window)


class _ReadOnlyFolderStore:
    def __init__(self, bindings: tuple[FolderBinding, ...] = ()) -> None:
        self._bindings = bindings
        self.save_calls = 0

    def load(self):
        from volna.display.folder_presets_store import FolderPresetsDocument

        return FolderPresetsDocument(self._bindings)

    def save(self, bindings):
        self.save_calls += 1
        return False


class _FailingPresetStore:
    def __init__(self, presets: tuple[Preset, ...] = ()) -> None:
        from volna.display.presets_store import PresetDocument

        self._document = PresetDocument(presets)

    def load(self):
        return self._document

    def save(self, presets):
        return False


def test_binding_write_failure_keeps_the_rule_in_memory_and_says_not_saved(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = _ReadOnlyFolderStore()
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _open_panel(window)
    _click_binding(window, "Привязать папку к пресету")

    assert folders.save_calls == 1
    assert window._presets.folder_book.bindings == (
        FolderBinding(normalize_path(paths["p"]), P0.id),
    )
    assert window._active_tab.is_temporary
    status = _by_class(window, "volna-status")[0].get_text()
    assert "не сохранено" in status


def test_deleting_a_preset_skips_binding_write_when_presets_write_failed(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    preset = Preset("custom-a", "Фото", P2.settings)
    folders = _ReadOnlyFolderStore(
        (FolderBinding(normalize_path(paths["a"]), "custom-a"),)
    )
    window = window_factory(
        paths["p"],
        presets=_FailingPresetStore((preset,)),
        folders=folders,
        settings=P0.settings,
    )
    _navigate(window, paths["a"])
    _assert_preset(window, P2)

    window._presets.open_delete_dialog("custom-a")
    _pump(0.03)
    _dialog_button(window._presets.delete_dialog, "Удалить").emit("clicked")
    _pump(0.05)

    assert folders.save_calls == 0
    assert window._presets.book.custom == ()
    assert window._presets.folder_book.bindings == ()
    _assert_preset(window, P0)
    assert "не сохранено" in _by_class(window, "volna-status")[0].get_text()


def test_folder_write_failure_after_preset_delete_says_not_saved(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    preset = Preset("custom-a", "Фото", P2.settings)
    folders = _ReadOnlyFolderStore(
        (FolderBinding(normalize_path(paths["a"]), "custom-a"),)
    )

    class _WorkingPresets:
        def __init__(self, items: tuple[Preset, ...]) -> None:
            from volna.display.presets_store import PresetDocument

            self._items = items
            self._document = PresetDocument(items)

        def load(self):
            return self._document

        def save(self, presets):
            self._document = type(self._document)(tuple(presets))
            return True

    window = window_factory(
        paths["p"],
        presets=_WorkingPresets((preset,)),
        folders=folders,
        settings=P0.settings,
    )
    _navigate(window, paths["a"])
    _assert_preset(window, P2)
    window._presets.open_delete_dialog("custom-a")
    _pump(0.03)
    _dialog_button(window._presets.delete_dialog, "Удалить").emit("clicked")
    _pump(0.05)

    assert folders.save_calls == 1
    assert window._presets.folder_book.bindings == ()
    _assert_preset(window, P0)
    assert "не сохранено" in _by_class(window, "volna-status")[0].get_text()


def test_hidden_tab_recomputes_after_a_binding_change(
    window_factory, tmp_path: Path
) -> None:
    paths = _tree(tmp_path)
    folders = MemoryFolderPresetsStore(
        (FolderBinding(normalize_path(paths["a"]), P1.id),)
    )
    window = window_factory(paths["p"], folders=folders, settings=P0.settings)
    _navigate(window, paths["a"])
    _assert_preset(window, P1)
    bound_tab = window._active_tab
    assert bound_tab.is_temporary

    other = window._open_tab(paths["x"])
    _pump(0.03)
    assert other is window._active_tab

    window._presets.unbind_folder(normalize_path(paths["a"]))
    _pump(0.03)
    assert bound_tab.is_temporary

    window._activate(bound_tab)
    _pump(0.03)
    assert not bound_tab.is_temporary
    _assert_preset(window, P0)
