"""themes/manifest.toml: the static theme registry, its validation and its fallback."""

from __future__ import annotations

import pytest

from volna.display import DEFAULT_THEME, THEMES_BY_ID, theme_from_value
from volna.display import settings as theme_settings
from volna.display.settings import parse_themes

_VALID = """
[[theme]]
id = "dark"
label = "Тёмная"
dark = true

[[theme]]
id = "aquarelle"
label = "Aquarelle"
dark = false
source = "https://github.com/itscallssh/omarchy-aquarelle-theme"
author = "Saman Shirdel"
"""


def test_the_manifest_keeps_the_file_order_and_its_fields() -> None:
    themes = parse_themes(_VALID)

    assert [theme.id for theme in themes] == ["dark", "aquarelle"]
    assert [theme.label for theme in themes] == ["Тёмная", "Aquarelle"]
    assert themes[0].is_dark is True
    assert themes[0].source is None
    assert themes[1].is_dark is False
    assert themes[1].source is not None
    assert themes[1].source.url.startswith("https://github.com/")
    assert themes[1].source.author == "Saman Shirdel"


def test_the_shipped_manifest_is_what_the_app_loaded() -> None:
    """The registry in memory is the file, not a second hard-coded list."""
    text = theme_settings._manifest_text()
    assert parse_themes(text) == theme_settings.THEMES


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("", id="empty"),
        pytest.param("[[theme]]\nid = 'dark'\nlabel = 'x'\n", id="no-dark-flag"),
        pytest.param(
            "[[theme]]\nid = 'Dark'\nlabel = 'x'\ndark = true\n", id="id-case"
        ),
        pytest.param(
            "[[theme]]\nid = 'dark'\nlabel = 'x'\ndark = true\nsorce = 'u'\n",
            id="misspelled-key",
        ),
        pytest.param(
            "[[theme]]\nid = 'dark'\nlabel = 'x'\ndark = true\nsource = 'u'\n",
            id="source-without-author",
        ),
        pytest.param(
            "[[theme]]\nid = 'dark'\nlabel = 'x'\ndark = true\n\n"
            "[[theme]]\nid = 'dark'\nlabel = 'y'\ndark = true\n",
            id="duplicate-id",
        ),
        pytest.param(
            "[[theme]]\nid = 'dark'\nlabel = 'x'\ndark = true\n\n"
            "[[theme]]\nid = 'light'\nlabel = 'x'\ndark = false\n",
            id="duplicate-label",
        ),
        pytest.param(
            "[[theme]]\nid = 'dark'\nlabel = 'x'\ndark = 'yes'\n", id="dark-not-bool"
        ),
        pytest.param("theme = 1\n", id="theme-not-a-list"),
        pytest.param("[[other]]\nx = 1\n", id="unknown-top-level"),
    ],
)
def test_invalid_manifests_are_rejected(text: str) -> None:
    with pytest.raises(theme_settings.ThemeDataError):
        parse_themes(text)


def test_a_missing_manifest_falls_back_to_the_builtin_pair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A packaging bug must not leave the settings window without themes."""

    def missing() -> str:
        raise OSError("no themes/manifest.toml")

    monkeypatch.setattr(theme_settings, "_manifest_text", missing)

    themes = theme_settings.load_themes()
    assert [theme.id for theme in themes] == ["dark", "light"]
    assert themes[0].is_dark is True
    assert themes[1].is_dark is False


def test_an_unknown_stored_value_reads_as_the_default() -> None:
    assert theme_from_value("no-such-theme") is DEFAULT_THEME
    assert theme_from_value(None) is DEFAULT_THEME
    assert theme_from_value(42) is DEFAULT_THEME
    assert theme_from_value("bebop") is THEMES_BY_ID["bebop"]
