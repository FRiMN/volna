"""The colour themes: palette data, surface marking and the switch contract."""

from __future__ import annotations

import math
import re
import time
from pathlib import Path

import pytest

from volna.display import THEMES, Theme

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/volna"

_TOKEN_DEF = re.compile(r"@define-color\s+(volna_[a-z0-9_]+)")
_TOKEN_REF = re.compile(r"@(volna_[a-z0-9_]+)")
_COLOUR_DEF = re.compile(r"@define-color\s+(volna_[a-z0-9_]+)\s+#([0-9a-fA-F]{6});")

# A palette without a source is one we wrote ourselves. Any other unattributed
# palette has lost its attribution, which the settings window must show.
_OWN_THEME_IDS = {
    "dark",
    "light",
    "terracotta",
    "terracotta-loft",
    "terracotta-indigo",
}


def _palette_path(theme: Theme) -> Path:
    return SRC / "themes" / f"{theme.id}.css"


def _tokens(text: str) -> set[str]:
    return set(_TOKEN_REF.findall(text))


def _definitions(path: Path) -> set[str]:
    return set(_TOKEN_DEF.findall(path.read_text(encoding="utf-8")))


def _colours(path: Path) -> dict[str, tuple[int, int, int]]:
    return {
        token: tuple(int(raw[index : index + 2], 16) for index in (0, 2, 4))
        for token, raw in _COLOUR_DEF.findall(path.read_text(encoding="utf-8"))
    }


def _luminance(colour: tuple[int, int, int]) -> float:
    def channel(value: int) -> float:
        value = value / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (channel(value) for value in colour)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast(first: tuple[int, int, int], second: tuple[int, int, int]) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _lab(colour: tuple[int, int, int]) -> tuple[float, float, float]:
    """sRGB to CIE L*a*b* (D65), for a perceptual state difference."""

    def linear(value: int) -> float:
        value = value / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(value) for value in colour)
    x = (0.4124564 * red + 0.3575761 * green + 0.1804375 * blue) / 0.95047
    y = 0.2126729 * red + 0.7151522 * green + 0.0721750 * blue
    z = (0.0193339 * red + 0.1191920 * green + 0.9503041 * blue) / 1.08883

    def pivot(value: float) -> float:
        return value ** (1 / 3) if value > 216 / 24389 else (841 / 108) * value + 4 / 29

    fx, fy, fz = pivot(x), pivot(y), pivot(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def _delta_e(first: tuple[int, int, int], second: tuple[int, int, int]) -> float:
    """CIE76 colour difference; >= 3 reads as a different patch to the eye."""
    return math.dist(_lab(first), _lab(second))


def test_theme_ids_name_palette_files() -> None:
    """A theme id is the ``themes/<id>.css`` stem, not a second table."""
    for theme in THEMES:
        assert _palette_path(theme).is_file(), theme.id


def test_every_palette_file_is_listed_once() -> None:
    """A palette file is a theme: an orphan means the manifest forgot a record."""
    files = {path.stem for path in (SRC / "themes").glob("*.css")}
    assert files == {theme.id for theme in THEMES}
    assert not list(SRC.glob("palette-*.css")), "palettes live in themes/"


def test_theme_labels_are_unique() -> None:
    labels = [theme.label for theme in THEMES]
    assert len(labels) == len(set(labels))


def test_borrowed_palettes_carry_their_source() -> None:
    """Attribution is part of the palette: the settings window links it."""
    for theme in THEMES:
        if theme.source is None:
            assert theme.id in _OWN_THEME_IDS, theme.id
            continue

        source = theme.source
        assert source is not None, theme.id
        assert source.url.startswith("https://"), theme.id
        assert source.author, theme.id


@pytest.mark.parametrize("theme", THEMES, ids=[theme.id for theme in THEMES])
def test_each_palette_defines_exactly_the_tokens_theme_css_uses(theme: Theme) -> None:
    """A missing token renders as an invalid colour; an extra one is dead data."""
    used = _tokens((SRC / "theme.css").read_text(encoding="utf-8"))
    assert used, "theme.css has no palette tokens"

    assert _definitions(_palette_path(theme)) == used, theme.id


@pytest.mark.parametrize("theme", THEMES, ids=[theme.id for theme in THEMES])
def test_every_theme_file_is_packaged(theme: Theme) -> None:
    """The palette travels inside the package, not only in the source tree."""
    from importlib import resources

    css = (
        resources.files("volna")
        .joinpath("themes", f"{theme.id}.css")
        .read_text(encoding="utf-8")
    )
    assert "volna_bg_canvas" in css, theme.id


@pytest.mark.parametrize("theme", THEMES, ids=[theme.id for theme in THEMES])
def test_hover_and_selection_are_visible_on_every_surface(theme: Theme) -> None:
    """A state must read as a different patch on every surface it lands on.

    AGENTS R-STATE-CONTRAST: a different hex is not enough — Bubblegum's hover
    was one step away from its menu chrome and looked like no hover at all. A
    CIE76 ΔE of 3 is the floor where a large patch reads as another colour.
    """
    colours = _colours(_palette_path(theme))

    for state in ("volna_hover", "volna_selected"):
        for surface in ("volna_bg_canvas", "volna_bg_chrome", "volna_bg_field"):
            difference = _delta_e(colours[state], colours[surface])
            assert difference >= 3.0, (
                f"{theme.id}: {state} on {surface} has ΔE {difference:.1f}"
            )


@pytest.mark.parametrize("theme", THEMES, ids=[theme.id for theme in THEMES])
def test_selection_reads_as_different_from_hover(theme: Theme) -> None:
    """A selected row must not look like the row under the pointer.

    Four palettes had ``volna_selected`` within ΔE 3 of ``volna_hover`` —
    bellerophon had them equal — and the listing now paints both states in the
    same place (design/decisions/view/listing-selection.md).
    """
    colours = _colours(_palette_path(theme))
    difference = _delta_e(colours["volna_selected"], colours["volna_hover"])

    assert difference >= 3.0, (
        f"{theme.id}: selection and hover differ by ΔE {difference:.1f}"
    )


@pytest.mark.parametrize("theme", THEMES, ids=[theme.id for theme in THEMES])
def test_the_focus_outline_reads_on_every_surface(theme: Theme) -> None:
    """Focus is an @volna_accent outline, not only a fill.

    AGENTS R-STATE-CONTRAST: a keyboard user must see where focus is without
    relying on colour; the outline needs WCAG's 3:1 against the surface.
    """
    colours = _colours(_palette_path(theme))

    for surface in ("volna_bg_canvas", "volna_bg_chrome", "volna_bg_field"):
        ratio = _contrast(colours["volna_accent"], colours[surface])
        assert ratio >= 3.0, (
            f"{theme.id}: accent outline on {surface} has {ratio:.1f}:1"
        )


@pytest.mark.parametrize("theme", THEMES, ids=[theme.id for theme in THEMES])
def test_palette_keeps_text_readable(theme: Theme) -> None:
    """A palette is data, so contrast is checked for every theme, not by eye.

    The acceptance floor (design/spec/08 §1): primary text 4.5:1 and secondary
    text 3:1 on the canvas; action glyphs 3:1 on the chrome.
    """
    colours = _colours(_palette_path(theme))
    canvas = colours["volna_bg_canvas"]
    chrome = colours["volna_bg_chrome"]

    assert _contrast(colours["volna_text_primary"], canvas) >= 4.5, theme.id
    assert _contrast(colours["volna_text_secondary"], canvas) >= 3.0, theme.id
    assert _contrast(colours["volna_icon_primary"], chrome) >= 3.0, theme.id
    # «Готово» in the operations row is 13 px text, so the same 3:1 floor as
    # the other secondary text: a green that passes on a white canvas can
    # disappear on a mid-tone one.
    assert _contrast(colours["volna_success"], canvas) >= 3.0, theme.id
    # The free-space number in a device row is 1em text that turns red and is
    # drawn on the hovered row surface: the warning has to stay readable while
    # the pointer is over it.
    assert _contrast(colours["volna_error"], colours["volna_hover"]) >= 3.0, theme.id


@pytest.mark.parametrize(
    "theme",
    [theme for theme in THEMES if not theme.is_dark],
    ids=lambda theme: theme.id,
)
def test_a_light_palette_carries_the_icon_filter(theme: Theme) -> None:
    """File-backed glyphs cannot take ``color``; the light palette darkens ink."""
    text = _palette_path(theme).read_text(encoding="utf-8")
    assert "image.volna-icon-on-light" in text, theme.id


@pytest.mark.parametrize(
    "theme", [theme for theme in THEMES if theme.is_dark], ids=lambda theme: theme.id
)
def test_a_dark_palette_carries_no_icon_filter(theme: Theme) -> None:
    text = _palette_path(theme).read_text(encoding="utf-8")
    assert "volna-icon-on-light" not in text, theme.id


def test_neutral_glyphs_are_marked_for_the_light_filter(gtk_display) -> None:
    from volna.glyph import LIGHT_SURFACE_CLASS, adapt_icon, icon

    assert icon("gear").has_css_class(LIGHT_SURFACE_CLASS)
    assert icon("folder").has_css_class(LIGHT_SURFACE_CLASS)
    # The filled folder is the one saturated content glyph.
    filled = icon("folder-filled")
    assert not filled.has_css_class(LIGHT_SURFACE_CLASS)

    # A recycled row image changes its mark with the item it shows.
    adapt_icon(filled, "file")
    assert filled.has_css_class(LIGHT_SURFACE_CLASS)
    adapt_icon(filled, "folder-filled")
    assert not filled.has_css_class(LIGHT_SURFACE_CLASS)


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


def _wait_for_surface(window: object, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _pump(0.01)
        if window.get_surface() is not None:
            return True

    return False


@pytest.mark.parametrize("theme", THEMES, ids=[theme.id for theme in THEMES])
def test_palette_paints_the_canvas_and_the_header(
    theme: Theme,
    gtk_display,
    project_theme,
    x11_pixels,
) -> None:
    """Every palette is a real surface pair, not just a token table.

    The window shows the palette's canvas and its toolbar; both must come from
    this palette's file. A palette that fails to load would leave the
    fallbacks from theme.css and the check would see the dark pair instead.
    """
    import gi

    gi.require_version("Gdk", "4.0")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gtk

    # The display fixture is already up here, so the app's own loader can be
    # imported: importing GTK before it would bind GDK to the ambient display.
    from volna.appearance import _palette_css

    loaded = _palette_css(theme)
    assert loaded is not None, theme.id
    colours = _colours(_palette_path(theme))
    palette = Gtk.CssProvider()
    palette.load_from_string(loaded)
    display = Gdk.Display.get_default()
    Gtk.StyleContext.add_provider_for_display(
        display, palette, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )

    window = Gtk.Window()
    window.set_decorated(False)
    window.add_css_class("volna-window")
    window.set_default_size(200, 100)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    toolbar = Gtk.Box()
    toolbar.add_css_class("volna-toolbar")
    toolbar.set_size_request(-1, 40)
    editor = Gtk.Box()
    editor.add_css_class("volna-editor")
    editor.set_vexpand(True)
    box.append(toolbar)
    box.append(editor)
    window.set_child(box)

    try:
        window.present()
        assert _wait_for_surface(window)
        _pump(0.2)

        surface = window.get_surface()
        assert surface is not None
        seen = x11_pixels(surface)

        canvas = colours["volna_bg_canvas"]
        toolbar_colour = colours["volna_bg_toolbar"]
        assert seen[canvas] > seen[toolbar_colour], (
            f"{theme.id}: the canvas does not dominate: {seen.most_common(4)}"
        )
        assert seen[toolbar_colour] > 0, f"{theme.id}: the toolbar is missing"
    finally:
        window.destroy()
        Gtk.StyleContext.remove_provider_for_display(display, palette)


def _rule(css: str, selector: str) -> str:
    """The declaration block of one rule, by its exact selector."""
    start = css.find(f"{selector} {{")
    assert start != -1, f"no rule for {selector}"
    end = css.find("}", start)

    return css[start:end]


def test_listing_selection_is_painted_with_the_state_tokens() -> None:
    """The views add the classes; the stylesheet must style them from a token.

    A literal hex here would leave every palette but one unreadable, which is
    exactly what the per-palette checks above cannot see
    (design/decisions/view/listing-selection.md).
    """
    css = (SRC / "theme.css").read_text(encoding="utf-8")

    for selector in (
        ".volna-details-view .volna-selected",
        ".volna-icons-tile.volna-selected",
        ".volna-col-item.volna-selected",
    ):
        assert "@volna_selected" in _rule(css, selector), selector

    for selector in (
        ".volna-details-view .volna-current",
        ".volna-icons-tile.volna-current",
        ".volna-col-item.volna-current",
    ):
        assert "@volna_accent" in _rule(css, selector), selector


def test_the_header_band_is_not_styled_as_the_rubber_band() -> None:
    """The header band and the selection rectangle use separate CSS classes."""
    css = (SRC / "theme.css").read_text(encoding="utf-8")
    header = _rule(css, ".volna-band")
    assert "@volna_bg_canvas" in header
    assert "volna_accent" not in header
    rubber = _rule(css, ".volna-rubber-band")
    assert "@volna_accent" in rubber


def test_the_binding_row_focus_has_its_own_outline() -> None:
    css = (SRC / "theme.css").read_text(encoding="utf-8")
    focus = _rule(css, ".volna-preset-binding:focus-visible")
    assert "outline: 1px solid @volna_accent" in focus
    warning_start = css.find(".volna-preset-binding.is-warning")
    assert warning_start != -1
    warning = css[warning_start : css.find("}", warning_start) + 1]
    assert "@volna_warning_text" in warning
