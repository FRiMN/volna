"""The project license stays GPL-3.0-or-later across the tree."""

from __future__ import annotations

import tomllib
from pathlib import Path

from volna.app_info import APP_LICENSE

ROOT = Path(__file__).resolve().parents[1]


def test_app_license_is_gpl_3_or_later() -> None:
    assert APP_LICENSE == "GPL-3.0-or-later"


def test_license_file_is_gpl_version_3() -> None:
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")

    assert "GNU GENERAL PUBLIC LICENSE" in text
    assert "Version 3, 29 June 2007" in text


def test_package_license_matches_the_app() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert project["project"]["license"] == APP_LICENSE


def test_debian_copyright_points_at_gpl_3() -> None:
    text = (ROOT / "debian" / "copyright").read_text(encoding="utf-8")

    assert "License: GPL-3+" in text
    assert "/usr/share/common-licenses/GPL-3" in text
