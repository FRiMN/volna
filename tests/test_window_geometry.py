"""The main window remembers its size and position across restarts.

The model and store are pure tests; the window tests drive real X11 geometry
under the private Xvfb display and check what a user sees: the window opens at
the stored rectangle and the rectangle at close time is written to settings.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import time
from pathlib import Path

from volna.display import (
    DEFAULT_THEME,
    ColumnWidths,
    JsonViewSettingsStore,
    MemoryViewSettingsStore,
    PanelState,
    ScreenRect,
    SettingsPaths,
    ViewSettings,
    WindowGeometry,
    place_on_monitors,
)
from volna.size import px


def _paths(tmp_path: Path) -> SettingsPaths:
    directory = tmp_path / "volna"
    return SettingsPaths(directory=directory, file=directory / "settings.json")


def _write_document(paths: SettingsPaths, document: object) -> None:
    import json

    paths.directory.mkdir(parents=True, exist_ok=True)
    paths.file.write_text(json.dumps(document), encoding="utf-8")


def test_a_file_without_window_geometry_opens_with_the_design_size(
    tmp_path: Path,
) -> None:
    paths = _paths(tmp_path)
    _write_document(paths, {"schema_version": 2, "view": {}})

    window = JsonViewSettingsStore(paths).load().window

    assert window == WindowGeometry()
    assert (window.width, window.height) == (1440, 900)
    assert (window.x, window.y) == (None, None)


def test_window_geometry_round_trips_with_its_position(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    geometry = WindowGeometry(width=1100, height=700, x=120, y=-40)

    assert (
        JsonViewSettingsStore(paths).save(
            ViewSettings(), ColumnWidths(), PanelState(), DEFAULT_THEME, window=geometry
        )
        is True
    )

    assert JsonViewSettingsStore(paths).load().window == geometry
    import json

    assert json.loads(paths.file.read_text(encoding="utf-8"))["window"] == {
        "width": 1100,
        "height": 700,
        "x": 120,
        "y": -40,
    }


def test_unusable_window_geometry_degrades_and_clamps(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": 2,
            "view": {},
            "window": {"width": "wide", "height": 10, "x": 5, "y": None},
        },
    )

    window = JsonViewSettingsStore(paths).load().window

    assert window.width == 1440  # unusable type: the design default
    assert window.height == 600  # below the minimum: clamped
    assert (window.x, window.y) == (None, None)  # a half-position is no position


def test_non_finite_window_numbers_never_crash_the_load(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    _write_document(
        paths,
        {
            "schema_version": 2,
            "view": {},
            "window": {
                "width": float("nan"),
                "height": float("inf"),
                "x": float("nan"),
                "y": 10,
            },
        },
    )

    window = JsonViewSettingsStore(paths).load().window

    assert window == WindowGeometry()


def test_memory_store_carries_window_geometry() -> None:
    store = MemoryViewSettingsStore()
    geometry = WindowGeometry(width=1024, height=768, x=50, y=60)

    store.save(
        ViewSettings(), ColumnWidths(), PanelState(), DEFAULT_THEME, window=geometry
    )

    assert store.load().window == geometry


def test_a_position_inside_a_monitor_is_kept() -> None:
    monitors = [ScreenRect(0, 0, 1920, 1080)]

    assert place_on_monitors(100, 80, 1000, 700, monitors) == (100, 80)


def test_a_partly_visible_position_is_kept() -> None:
    monitors = [ScreenRect(0, 0, 1920, 1080)]

    assert place_on_monitors(1800, 900, 1000, 700, monitors) == (1800, 900)


def test_an_offscreen_position_is_pulled_onto_the_nearest_monitor() -> None:
    monitors = [ScreenRect(0, 0, 1920, 1080)]

    assert place_on_monitors(5000, 5000, 1000, 700, monitors) == (920, 380)
    assert place_on_monitors(-5000, -5000, 1000, 700, monitors) == (0, 0)


def test_a_window_larger_than_the_monitor_keeps_its_visible_corner() -> None:
    monitors = [ScreenRect(0, 0, 1920, 1080)]

    assert place_on_monitors(5000, 5000, 4000, 2000, monitors) == (0, 0)


def test_a_window_on_a_disconnected_monitor_returns_to_the_remaining_one() -> None:
    remaining = [ScreenRect(0, 0, 1920, 1080)]

    assert place_on_monitors(2500, 100, 1000, 700, remaining) == (920, 100)


def test_without_monitors_or_position_nothing_moves() -> None:
    monitors = [ScreenRect(0, 0, 1920, 1080)]

    assert place_on_monitors(5000, 5000, 1000, 700, []) == (5000, 5000)
    assert place_on_monitors(None, None, 1000, 700, monitors) == (None, None)


def _pump(seconds: float) -> None:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


class _X11Geometry:
    """Read and change a toplevel's rectangle through the X server itself."""

    def __init__(self) -> None:
        x11 = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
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
        x11.XMoveResizeWindow.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        x11.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._x11 = x11
        self._display = x11.XOpenDisplay(None)
        assert self._display, "cannot open the test X display"
        self._root = x11.XDefaultRootWindow(self._display)

    def close(self) -> None:
        self._x11.XCloseDisplay(self._display)

    def _xid(self, window: object) -> int:
        import gi

        gi.require_version("GdkX11", "4.0")
        from gi.repository import GdkX11

        surface = window.get_surface()
        assert surface is not None
        return int(GdkX11.X11Surface.get_xid(surface))

    def position(self, window: object) -> tuple[int, int]:
        x, y = ctypes.c_int(), ctypes.c_int()
        child = ctypes.c_ulong()
        self._x11.XTranslateCoordinates(
            self._display,
            self._xid(window),
            self._root,
            0,
            0,
            ctypes.byref(x),
            ctypes.byref(y),
            ctypes.byref(child),
        )
        return x.value, y.value

    def move_resize(
        self, window: object, x: int, y: int, width: int, height: int
    ) -> None:
        self._x11.XMoveResizeWindow(
            self._display, self._xid(window), x, y, width, height
        )
        self._x11.XSync(self._display, 0)


def _main_window(path: Path, store: object, geometry: WindowGeometry | None = None):
    from volna.launch import LaunchKind, LaunchResult
    from volna.window import MainWindow, WindowServices, WindowSnapshot

    def opened(_path: Path, _directory: Path) -> LaunchResult:
        return LaunchResult(LaunchKind.OPENED)

    return MainWindow(
        snapshot=WindowSnapshot(
            start_path=path,
            window=geometry or WindowGeometry(),
        ),
        services=WindowServices(settings_store=store, launcher=opened),
    )


def _close(window: object) -> None:
    window._on_close_request()
    window.destroy()


def test_the_window_opens_with_the_stored_rectangle_and_saves_it_on_close(
    gtk_display, tmp_path: Path
) -> None:
    paths = _paths(tmp_path)
    store = JsonViewSettingsStore(paths)
    saved = WindowGeometry(width=1000, height=700, x=140, y=90)
    store.save(
        ViewSettings(), ColumnWidths(), PanelState(), DEFAULT_THEME, window=saved
    )
    x11 = _X11Geometry()
    first = _main_window(tmp_path, store, store.load().window)
    try:
        first.present()
        _pump(0.3)

        assert first.get_width() == px(1000)
        assert first.get_height() == px(700)
        assert x11.position(first) == (140, 90)

        x11.move_resize(first, 210, 160, px(960), px(650))
        _pump(0.3)
        assert first.get_width() == px(960)
        assert first.get_height() == px(650)

        _close(first)

        remembered = JsonViewSettingsStore(paths).load().window
        assert remembered == WindowGeometry(width=960, height=650, x=210, y=160)

        second = _main_window(tmp_path, store, remembered)
        second.present()
        _pump(0.3)

        assert second.get_width() == px(960)
        assert second.get_height() == px(650)
        assert x11.position(second) == (210, 160)
        _close(second)
    finally:
        x11.close()


def test_showing_the_window_again_does_not_return_it_to_the_stored_point(
    gtk_display, tmp_path: Path
) -> None:
    store = MemoryViewSettingsStore()
    saved = WindowGeometry(width=1000, height=700, x=140, y=90)
    x11 = _X11Geometry()
    window = _main_window(tmp_path, store, saved)
    try:
        window.present()
        _pump(0.3)
        x11.move_resize(window, 240, 190, px(1000), px(700))
        _pump(0.2)

        window.set_visible(False)
        _pump(0.2)
        window.present()
        _pump(0.3)

        assert x11.position(window) == (240, 190)
        _close(window)
    finally:
        x11.close()


def test_an_offscreen_saved_position_opens_inside_a_monitor(
    gtk_display, tmp_path: Path
) -> None:
    store = MemoryViewSettingsStore()
    offscreen = WindowGeometry(width=1000, height=700, x=5000, y=5000)
    x11 = _X11Geometry()
    window = _main_window(tmp_path, store, offscreen)
    try:
        window.present()
        _pump(0.3)

        x, y = x11.position(window)
        assert 0 <= x <= 1280 - px(1000)
        assert 0 <= y <= 1024 - px(700)
        _close(window)
    finally:
        x11.close()
