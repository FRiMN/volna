"""The minimum GTK version: the gate value and the startup check."""

from __future__ import annotations

import pytest

from volna.requirements import MIN_GTK, gtk_requirement, gtk_version_supported


def test_the_minimum_is_gtk_4_12() -> None:
    assert MIN_GTK == (4, 12)
    assert gtk_requirement() == "4.12"


@pytest.mark.parametrize(
    ("major", "minor", "expected"),
    [
        (4, 8, False),
        (4, 10, False),
        (4, 11, False),
        (4, 12, True),
        (4, 14, True),
        (4, 18, True),
        (5, 0, True),
    ],
)
def test_versions_below_the_minimum_are_rejected(
    major: int, minor: int, expected: bool
) -> None:
    assert gtk_version_supported(major, minor) is expected


def test_main_rejects_an_old_gtk(gtk_display, monkeypatch) -> None:
    from volna import main as main_mod

    monkeypatch.setattr(main_mod.Gtk, "get_major_version", lambda: 4)
    monkeypatch.setattr(main_mod.Gtk, "get_minor_version", lambda: 8)
    monkeypatch.setattr(main_mod.Gtk, "get_micro_version", lambda: 3)

    with pytest.raises(SystemExit, match=r"requires GTK >= 4\.12"):
        main_mod.main([])
