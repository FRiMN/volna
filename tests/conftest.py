"""Shared pytest setup: a private Xvfb for GTK4 widget tests.

Widget tests need a display; CI and this development box have no session one.
The fixture starts a private Xvfb, initializes GTK once per module and skips
cleanly when Xvfb or GTK4 is unavailable.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import fcntl
import os
import shutil
import subprocess
import sys
import tempfile
import time
from array import array
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NoReturn

import pytest

# The widget tests assert the Russian texts; the default process locale would
# make them depend on the host environment, so fix it for the test session.
os.environ["LC_ALL"] = "ru_RU.UTF-8"
os.environ["LC_MESSAGES"] = "ru_RU.UTF-8"
os.environ["LANG"] = "ru_RU.UTF-8"
os.environ["LANGUAGE"] = "ru_RU"
# Keep tests away from a developer's real settings.json; a stored language
# preference would otherwise change the language of the test process when
# volna.main is imported.
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="volna-test-config-")


def _unavailable(reason: str) -> NoReturn:
    """Skip without a usable display locally; fail in CI, where a skip is a lie.

    The widget tests are the only coverage of the GTK layer: a skipped run
    there looks green while checking nothing.
    """
    if os.environ.get("CI"):
        pytest.fail(f"{reason}: CI must run the widget tests")

    pytest.skip(reason)


@pytest.fixture(scope="session")
def gtk_display() -> Iterator[None]:
    process, display, lock_fd = _start_xvfb()
    previous = {
        name: os.environ.get(name)
        for name in ("DISPLAY", "GDK_BACKEND", "GSK_RENDERER")
    }
    os.environ["DISPLAY"] = display
    os.environ["GDK_BACKEND"] = "x11"
    os.environ["GSK_RENDERER"] = "cairo"

    try:
        import gi

        try:
            gi.require_version("Gtk", "4.0")
            from gi.repository import GLib, Gtk
        except (ImportError, ValueError) as exc:
            _unavailable(f"GTK4 is not available: {exc}")

        try:
            Gtk.init()
        except GLib.Error as exc:
            _unavailable(f"cannot initialize GTK4: {exc}")

        yield
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        process.terminate()
        process.wait(5)
        os.close(lock_fd)


def _reserve_display() -> tuple[int, int] | None:
    """Pick a display number and hold its lock until the fixture is done.

    pytest-xdist starts one session per worker at the same time; a plain
    existence check lets two workers pick the same number before either Xvfb
    creates its socket.
    """
    lock_dir = Path(tempfile.gettempdir())
    for number in range(100, 140):
        if Path(f"/tmp/.X11-unix/X{number}").exists():
            continue

        lock_fd = os.open(
            lock_dir / f"volna-xvfb-{number}.lock", os.O_CREAT | os.O_RDWR, 0o600
        )
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(lock_fd)
            continue

        if Path(f"/tmp/.X11-unix/X{number}").exists():
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            os.close(lock_fd)
            continue

        return number, lock_fd

    return None


def _start_xvfb() -> tuple[subprocess.Popen, str, int]:
    if shutil.which("Xvfb") is None:
        _unavailable("Xvfb is not installed")

    for _attempt in range(5):
        reserved = _reserve_display()
        if reserved is None:
            _unavailable("no free X display")

        number, lock_fd = reserved
        process = subprocess.Popen(
            ["Xvfb", f":{number}", "-screen", "0", "1280x1024x24", "-nolisten", "tcp"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        socket = Path(f"/tmp/.X11-unix/X{number}")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if socket.exists():
                return process, f":{number}", lock_fd
            if process.poll() is not None:
                break
            time.sleep(0.05)

        process.terminate()
        process.wait(5)
        os.close(lock_fd)

    _unavailable("Xvfb did not start")


class _XImage(ctypes.Structure):
    """The X11 image header ``XGetImage`` returns."""

    _fields_ = [
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("xoffset", ctypes.c_int),
        ("format", ctypes.c_int),
        ("data", ctypes.c_void_p),
        ("byte_order", ctypes.c_int),
        ("bitmap_unit", ctypes.c_int),
        ("bitmap_bit_order", ctypes.c_int),
        ("bitmap_pad", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("bytes_per_line", ctypes.c_int),
        ("bits_per_pixel", ctypes.c_int),
        ("red_mask", ctypes.c_ulong),
        ("green_mask", ctypes.c_ulong),
        ("blue_mask", ctypes.c_ulong),
        ("obdata", ctypes.c_void_p),
    ]


def _x11_library() -> ctypes.CDLL:
    path = ctypes.util.find_library("X11")
    if path is None:
        _unavailable("libX11 is not installed")

    x11 = ctypes.CDLL(path)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XGetImage.restype = ctypes.POINTER(_XImage)
    x11.XGetImage.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_ulong,
        ctypes.c_int,
    ]
    return x11


Colour = tuple[int, int, int]
"""An RGB colour of the screen, as the X11 readback reports it."""


def _read_colours(
    x11: ctypes.CDLL,
    surface: object,
    x: int,
    y: int,
    width: int,
    height: int,
) -> Counter[Colour]:
    """The colours of a rectangle of an X11 drawable."""
    import gi

    gi.require_version("GdkX11", "4.0")
    from gi.repository import GdkX11

    display = x11.XOpenDisplay(None)
    if not display:
        _unavailable("cannot open the X display")

    try:
        xid = GdkX11.X11Surface.get_xid(surface)
        image = x11.XGetImage(display, xid, x, y, width, height, 0xFFFFFFFF, 2)
        if not image:
            _unavailable("XGetImage failed")

        header = image.contents
        raw = ctypes.string_at(header.data, header.bytes_per_line * header.height)

        def shift(mask: int) -> int:
            return (mask & -mask).bit_length() - 1

        red_shift = shift(header.red_mask)
        green_shift = shift(header.green_mask)
        blue_shift = shift(header.blue_mask)
        if header.bits_per_pixel != 32:
            _unavailable(
                f"unsupported pixel format: {header.bits_per_pixel} bits per pixel"
            )

        # The pixels are words in the order of the image; the machine may
        # read them the other way round.
        pixels = array("I")
        for row in range(header.height):
            start = row * header.bytes_per_line
            pixels.frombytes(raw[start : start + header.width * 4])
        if (header.byte_order == 0) != (sys.byteorder == "little"):
            pixels.byteswap()

        colours: Counter[Colour] = Counter()
        for pixel in pixels:
            colours[
                (
                    (pixel & header.red_mask) >> red_shift,
                    (pixel & header.green_mask) >> green_shift,
                    (pixel & header.blue_mask) >> blue_shift,
                )
            ] += 1
        return colours
    finally:
        x11.XCloseDisplay(display)


@pytest.fixture(scope="session")
def x11_pixels(gtk_display) -> Iterator[Callable[[object], Counter[Colour]]]:
    """Read the colours an X11 drawable actually shows.

    A colour only exists in the cascade of the stylesheet, so a widget test
    cannot see it: the rule that paints it may be anywhere, and the widget's
    own class says nothing about the result. Under Xvfb every surface is a
    real X11 window, so the pixels can be read back with ``XGetImage`` — the
    only check that sees what the user sees.
    """
    x11 = _x11_library()

    def read(surface: object) -> Counter[Colour]:
        return _read_colours(
            x11, surface, 0, 0, surface.get_width(), surface.get_height()
        )

    yield read


@pytest.fixture(scope="session")
def x11_region(
    gtk_display,
) -> Iterator[Callable[[object, int, int, int, int], Counter[Colour]]]:
    """Read the colours of one rectangle of an X11 drawable.

    The window shows the whole app, so a check about one pane needs the pane's
    own rectangle, not the colours of every pixel on the screen.
    """
    x11 = _x11_library()

    def read(
        surface: object, x: int, y: int, width: int, height: int
    ) -> Counter[Colour]:
        return _read_colours(x11, surface, x, y, width, height)

    yield read


@pytest.fixture
def project_theme(gtk_display) -> Iterator[Callable[[], None]]:
    """Put ``theme.css`` on the display for one test.

    The application's stylesheet is loaded by ``volna.main`` at start-up; a
    widget test has to do it itself, or the widgets are painted by the GTK
    theme alone. The provider is taken off the display afterwards, so the next
    test starts from the same state as this one did.
    """
    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gtk

    css = (Path(__file__).resolve().parents[1] / "src/volna/theme.css").read_text(
        encoding="utf-8"
    )
    provider = Gtk.CssProvider()
    provider.load_from_string(css)
    display = Gdk.Display.get_default()
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    try:
        yield
    finally:
        Gtk.StyleContext.remove_provider_for_display(display, provider)


class _Pointer:
    """Synthetic pointer events for real drag tests (XTest on Xvfb).

    Widget tests can drive a ``Gtk.Gesture`` by hand, but the details table's
    resize gesture lives inside ``Gtk.ColumnView``: the only way to prove that
    a divider is draggable is to move a pointer over it. Under Xvfb the XTest
    extension is available, and every surface is a real X11 window, so events
    reach the same code path as a user's drag.
    """

    def __init__(self, x11: ctypes.CDLL, xtst: ctypes.CDLL, display: int) -> None:
        self._x11 = x11
        self._xtst = xtst
        self._display = display

    def origin(self, widget: object) -> tuple[int, int]:
        """The widget's top-left corner in root (screen) coordinates."""
        import gi

        gi.require_version("GdkX11", "4.0")
        from gi.repository import GdkX11

        root = widget.get_root()
        surface = root.get_surface()
        xid = GdkX11.X11Surface.get_xid(surface)
        root_window = self._x11.XDefaultRootWindow(self._display)
        x, y, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        self._x11.XTranslateCoordinates(
            self._display,
            xid,
            root_window,
            0,
            0,
            ctypes.byref(x),
            ctypes.byref(y),
            ctypes.byref(child),
        )
        found, rect = widget.compute_bounds(root)
        if not found:
            _unavailable("widget is not allocated")

        return x.value + int(rect.origin.x), y.value + int(rect.origin.y)

    def move(self, x: int, y: int) -> None:
        self._xtst.XTestFakeMotionEvent(self._display, -1, x, y, 0)
        self._x11.XFlush(self._display)
        _pump_for(0.05)

    def press(self, button: int = 1) -> None:
        self._xtst.XTestFakeButtonEvent(self._display, button, 1, 0)
        self._x11.XFlush(self._display)
        _pump_for(0.1)

    def release(self, button: int = 1) -> None:
        self._xtst.XTestFakeButtonEvent(self._display, button, 0, 0)
        self._x11.XFlush(self._display)
        _pump_for(0.3)

    def drag(self, x: int, y: int, dx: int, dy: int = 0, *, steps: int = 20) -> None:
        """Press at ``(x, y)`` and drag the pointer by ``(dx, dy)``."""
        self.move(x, y)
        self.press()
        for step in range(1, steps + 1):
            self.move(x + dx * step // steps, y + dy * step // steps)
        self.release()


def _pump_for(seconds: float) -> None:
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        time.sleep(0.005)


def _xtst_library() -> ctypes.CDLL:
    path = ctypes.util.find_library("Xtst")
    if path is None:
        _unavailable("libXtst is not installed")

    xtst = ctypes.CDLL(path)
    xtst.XTestFakeMotionEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    xtst.XTestFakeButtonEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    return xtst


@pytest.fixture(scope="session")
def pointer(gtk_display) -> Iterator[_Pointer]:
    """A synthetic X11 pointer on the private display (see :class:`_Pointer`)."""
    x11 = _x11_library()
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
    x11.XDefaultRootWindow.restype = ctypes.c_ulong
    x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    display = x11.XOpenDisplay(None)
    if not display:
        _unavailable("cannot open the X display")

    try:
        yield _Pointer(x11, _xtst_library(), display)
    finally:
        x11.XCloseDisplay(display)
