"""Read and restore the main window's on-screen rectangle.

Size is pure GTK (``set_default_size``) and works on every backend. Position
is only available on X11: GTK4 has no portable window-position API and Wayland
deliberately leaves placement to the compositor. On X11 the toplevel's XID is
moved through libX11 with ``XMoveWindow``; the request is made in ``realize``
and repeated in ``map`` so the window is placed before it is shown and a
window manager that re-places the mapped surface gets the stored point as its
hint (design/decisions/platform/window-geometry.md).
"""

from __future__ import annotations

import ctypes
import ctypes.util
from dataclasses import replace
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")

try:
    gi.require_version("GdkX11", "4.0")
    from gi.repository import GdkX11  # noqa: E402
except (ImportError, ValueError):  # pragma: no cover - Wayland-only build
    GdkX11 = None

from .display import ScreenRect, WindowGeometry, place_on_monitors  # noqa: E402
from .size import px, to_base  # noqa: E402

_X11_LIBRARY: ctypes.CDLL | None = None


def read_geometry(window: Any, previous: WindowGeometry) -> WindowGeometry:
    """The window's current rectangle; unusable parts keep ``previous``."""
    geometry = previous
    width = int(window.get_width())
    height = int(window.get_height())
    if width > 0 and height > 0:
        geometry = replace(geometry, width=to_base(width), height=to_base(height))

    if window.get_mapped():
        position = _surface_position(window)
        if position is not None:
            geometry = replace(geometry, x=position[0], y=position[1])

    return geometry.normalized()


def restore_position(window: Any, geometry: WindowGeometry) -> None:
    """Remember a saved X11 position and apply it when the surface exists."""
    if geometry.x is None or geometry.y is None:
        return

    mapped = False

    def on_realize(*_args: object) -> None:
        if not mapped:
            _place_now(window, geometry)

    def on_map(*_args: object) -> None:
        nonlocal mapped
        if mapped:
            return

        mapped = True
        _place_now(window, geometry)

    window.connect("realize", on_realize)
    window.connect("map", on_map)


def _place_now(window: Any, geometry: WindowGeometry) -> None:
    surface = _x11_surface(window)
    if surface is None:
        return

    scale = _scale_factor(surface)
    monitors = _monitor_rects(window.get_display(), scale)
    x, y = place_on_monitors(
        geometry.x,
        geometry.y,
        px(geometry.width) * scale,
        px(geometry.height) * scale,
        monitors,
        min_visible_width=px(120) * scale,
        min_visible_height=px(40) * scale,
    )
    if x is None or y is None:
        return

    _move_surface(window, surface, x, y)


def _x11_surface(window: Any) -> Any | None:
    if GdkX11 is None:
        return None

    surface = window.get_surface()
    if surface is None or not isinstance(surface, GdkX11.X11Surface):
        return None

    return surface


def _scale_factor(surface: Any) -> int:
    try:
        return max(1, int(surface.get_scale_factor()))
    except (AttributeError, TypeError, ValueError):
        return 1


def _monitor_rects(display: Any | None, scale: int) -> list[ScreenRect]:
    if display is None:
        return []

    rects: list[ScreenRect] = []
    try:
        monitors = display.get_monitors()
    except AttributeError:
        return rects

    for monitor in monitors:
        geometry = monitor.get_geometry()
        rects.append(
            ScreenRect(
                x=int(geometry.x) * scale,
                y=int(geometry.y) * scale,
                width=int(geometry.width) * scale,
                height=int(geometry.height) * scale,
            )
        )

    return rects


def _surface_position(window: Any) -> tuple[int, int] | None:
    surface = _x11_surface(window)
    if surface is None:
        return None

    library = _x11()
    if library is None:
        return None

    display = library.XOpenDisplay(None)
    if not display:
        return None

    try:
        xid = int(GdkX11.X11Surface.get_xid(surface))
        root = library.XDefaultRootWindow(display)
        x, y, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        translated = library.XTranslateCoordinates(
            display,
            xid,
            root,
            0,
            0,
            ctypes.byref(x),
            ctypes.byref(y),
            ctypes.byref(child),
        )
        if not translated:
            return None

        return x.value, y.value
    finally:
        library.XCloseDisplay(display)


def _move_surface(window: Any, surface: Any, x: int, y: int) -> None:
    library = _x11()
    if library is None:
        return

    display = library.XOpenDisplay(None)
    if not display:
        return

    try:
        xid = int(GdkX11.X11Surface.get_xid(surface))
        library.XMoveWindow(display, xid, int(x), int(y))
        library.XFlush(display)
    finally:
        library.XCloseDisplay(display)


def _x11() -> ctypes.CDLL | None:
    global _X11_LIBRARY

    if _X11_LIBRARY is not None:
        return _X11_LIBRARY

    path = ctypes.util.find_library("X11")
    if path is None:
        return None

    try:
        library = ctypes.CDLL(path)
    except OSError:
        return None

    library.XOpenDisplay.restype = ctypes.c_void_p
    library.XOpenDisplay.argtypes = [ctypes.c_char_p]
    library.XCloseDisplay.argtypes = [ctypes.c_void_p]
    library.XDefaultRootWindow.restype = ctypes.c_ulong
    library.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    library.XTranslateCoordinates.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_int),
        ctypes.POINTER(ctypes.c_ulong),
    ]
    library.XMoveWindow.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
    ]
    library.XFlush.argtypes = [ctypes.c_void_p]
    _X11_LIBRARY = library
    return library
