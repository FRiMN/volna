"""Application identity shown in the window and the «О программе» dialog.

The version comes from the built package metadata, which hatch-vcs generates
from the release tag; it is never written into the source tree (RELEASING.md).
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as distribution_version

from .i18n import _

APP_ID = "io.github.frimn.volna"
APP_NAME = _("Волна")
APP_DESCRIPTION = _("Плотный файловый менеджер для Linux-десктопа.")
APP_WEBSITE = "https://github.com/FRiMN/volna"
APP_WEBSITE_LABEL = "github.com/FRiMN/volna"
APP_COPYRIGHT = "© 2026 Nikolay Volkov"
APP_LICENSE = "GPL-3.0-or-later"


def app_version() -> str:
    """The version from the package built from the release tag."""
    try:
        return distribution_version("volna")
    except PackageNotFoundError:
        return "0.0.0"
