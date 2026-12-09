"""Application appearance: which colour theme is on and how it reaches GTK.

``theme.css`` is one stylesheet whose colours are ``@define-color`` names. A
palette file defines those names; loading it after ``theme.css`` wins the
cascade (a later provider wins the name) and reloading the same provider swaps
the whole palette without rebuilding a single widget.

A light palette additionally carries the icon filter: GTK cannot recolour a
file-backed SVG, so neutral glyphs are marked by ``volna.glyph`` and darkened
there; the saturated folder icon is the exception. Which themes are light is
the palette's own ``Theme.is_dark``, not a hard-coded pair.
"""

from __future__ import annotations

import logging
from importlib import resources

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .display import DEFAULT_THEME, Theme  # noqa: E402

_LOG = logging.getLogger("volna.appearance")


class ThemeManager:
    """Owns the palette provider and mirrors the choice onto ``Gtk.Settings``."""

    def __init__(self) -> None:
        self._provider: Gtk.CssProvider | None = None
        self._theme = DEFAULT_THEME

    @property
    def theme(self) -> Theme:
        return self._theme

    def install(self, display: Gdk.Display, theme: Theme) -> None:
        """Add the palette provider after the base sheet and apply ``theme``."""
        provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self._provider = provider
        self.apply(theme)

    def apply(self, theme: Theme) -> None:
        """Switch the palette and the toolkit's own dark/light preference.

        A missing or invalid palette keeps the previous appearance and is
        reported: the app must start and stay usable (AGENTS §R-DEGRADE).
        """
        css = _palette_css(theme)
        if self._provider is not None:
            if css is None:
                return
            try:
                self._provider.load_from_string(css)
            except GLib.Error as exc:
                _LOG.warning("cannot load the %s palette: %s", theme.id, exc)
                return

        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", theme.is_dark)
        self._theme = theme


def _palette_css(theme: Theme) -> str | None:
    path = f"palette-{theme.id}.css"
    try:
        return resources.files("volna").joinpath(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        _LOG.warning("cannot read %s: %s", path, exc)
        return None
