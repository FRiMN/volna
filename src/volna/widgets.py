"""Small widgets shared by the window and its panels.

The window grew these helpers first; the panels need the same hit areas, labels
and spacing, so they live here instead of being duplicated or imported from a
window module (which would make the window and its panels circular).
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .glyph import icon  # noqa: E402
from .size import px  # noqa: E402


def dismiss_on_outside_click(popover: Gtk.Popover) -> Gtk.GestureClick:
    """Close ``popover`` on a press outside it, without GTK's autohide.

    GTK's own autohide does not fire for this app's popovers: the press is
    routed through the popover's grab window, so the window's controllers never
    see it, while the popover's own autohide gesture does not close it either.
    A capture-phase click on the popover itself does see the press; the event's
    surface tells an inside click (a popup) from the window behind it (a
    toplevel). Claiming the outside press keeps the trigger from reopening the
    popover in the same click.
    """
    gesture = Gtk.GestureClick()
    gesture.set_button(1)
    gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    gesture.connect("pressed", _on_popover_press)
    popover.add_controller(gesture)
    return gesture


def _on_popover_press(
    gesture: Gtk.GestureClick,
    _n_press: int,
    _x: float,
    _y: float,
) -> None:
    popover = gesture.get_widget()
    event = gesture.get_current_event()
    surface = event.get_surface() if event is not None else None
    if popover is None or surface is None:
        return

    # A popup is this popover or a child menu; a toplevel is the window behind.
    if isinstance(surface, Gdk.Popup):
        return

    gesture.set_state(Gtk.EventSequenceState.CLAIMED)
    if isinstance(popover, Gtk.Popover):
        # Tearing the popup down inside its own capture gesture re-enters the
        # grab; let the press finish first.
        GLib.idle_add(_dismiss_popover, popover)


def _dismiss_popover(popover: Gtk.Popover) -> bool:
    popover.popdown()
    # A MenuButton toggles itself around the popover, and a popdown from a
    # claimed outside press does not reach it: clear the toggle, or the next
    # click on the trigger only clears the stale active state.
    anchor = popover.get_parent()
    if isinstance(anchor, Gtk.MenuButton):
        anchor.set_active(False)
    return False


def label(
    text: str,
    css_class: str | None = None,
    *,
    ellipsize: bool = False,
) -> Gtk.Label:
    widget = Gtk.Label(label=text)
    widget.set_halign(Gtk.Align.START)
    widget.set_valign(Gtk.Align.CENTER)
    if css_class:
        widget.add_css_class(css_class)
    if ellipsize:
        widget.set_ellipsize(Pango.EllipsizeMode.END)
    return widget


def hbox(spacing: int = 0) -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)


def vbox(spacing: int = 0) -> Gtk.Box:
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def icon_stub(
    name: str,
    *,
    size: int = px(24),
    icon_size: int = px(16),
    tooltip: str | None = None,
    extra_class: str | None = None,
    dim: bool = False,
) -> Gtk.CenterBox:
    """Non-interactive control placeholder: a fixed box with a 1:1 icon."""
    # Gtk.Box packs a horizontal child at its natural width, so a glyph in a
    # fixed-size stub would hug the left edge of the hit area; CenterBox keeps
    # it in the middle.
    box = Gtk.CenterBox()
    box.add_css_class("volna-icon")
    if extra_class:
        box.add_css_class(extra_class)
    box.set_size_request(size, size)
    box.set_halign(Gtk.Align.CENTER)
    box.set_valign(Gtk.Align.CENTER)
    box.set_center_widget(icon(name, icon_size, dim=dim))
    if tooltip:
        box.set_tooltip_text(tooltip)
    return box


def icon_button(
    name: str,
    tooltip: str,
    callback: Callable[[], None],
    *,
    size: int | None = None,
    icon_size: int | None = None,
    extra_class: str | None = None,
    active: bool = False,
) -> Gtk.Button:
    """An icon-only button with a hit area and an accessible name."""
    button = Gtk.Button()
    button.add_css_class("volna-icon")
    if extra_class:
        button.add_css_class(extra_class)
    hit = px(24) if size is None else size
    button.set_size_request(hit, hit)
    button.set_valign(Gtk.Align.CENTER)
    button.set_tooltip_text(tooltip)
    # Icon-only buttons need an accessible name: tooltips are not exposed as one.
    button.update_property([Gtk.AccessibleProperty.LABEL], [tooltip])
    button.set_child(icon(name, px(16) if icon_size is None else icon_size))
    if active:
        button.add_css_class("is-active")
    button.connect("clicked", lambda _button: callback())
    return button


def make_clickable(widget: Gtk.Widget, callback: Callable[[], None]) -> None:
    """Make a non-button widget behave like one: primary click, pointer cursor."""
    gesture = Gtk.GestureClick()
    gesture.set_button(1)
    gesture.connect("released", lambda *_args: callback())
    widget.add_controller(gesture)
    cursor = Gdk.Cursor.new_from_name("pointer", None)
    if cursor is not None:
        widget.set_cursor(cursor)


TITLEBAR_FREE = "volna-titlebar-free"


def titlebar_free_space(widget: Gtk.Widget) -> Gtk.Widget:
    """Mark an empty part of the header that keeps the window menu (#20)."""
    widget.add_css_class(TITLEBAR_FREE)
    return widget


def vertical_separator() -> Gtk.Box:
    separator = Gtk.Box()
    separator.add_css_class("volna-sep")
    separator.set_size_request(1, px(20))
    separator.set_valign(Gtk.Align.CENTER)
    separator.set_margin_start(px(6))
    separator.set_margin_end(px(6))
    return separator


def nav_button(
    name: str,
    tooltip: str,
    callback: Callable[[], None],
) -> Gtk.Button:
    """Toolbar navigation button: a hit area around one glyph."""
    return icon_button(name, tooltip, callback)
