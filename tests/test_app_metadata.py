"""Desktop entry and AppStream metadata shipped for packaging."""

from __future__ import annotations

import configparser
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from volna.app_info import APP_ID, APP_LICENSE, APP_WEBSITE

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
DESKTOP_PATH = DATA_DIR / f"{APP_ID}.desktop"
METAINFO_PATH = DATA_DIR / f"{APP_ID}.metainfo.xml"
ICONS_DIR = ROOT / "src" / "volna" / "icons" / "hicolor"
SCREENSHOT_URL = re.compile(
    r"^https://raw\.githubusercontent\.com/FRiMN/volna/main/(data/screenshots/.+)$"
)


def desktop_entry() -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(interpolation=None)
    parser.optionxform = str
    parser.read(DESKTOP_PATH, encoding="utf-8")

    assert parser.sections() == ["Desktop Entry"]

    return parser["Desktop Entry"]


def metainfo() -> ET.Element:
    return ET.parse(METAINFO_PATH).getroot()


def test_desktop_entry_launches_the_application() -> None:
    entry = desktop_entry()

    assert entry["Type"] == "Application"
    assert entry["Name"].strip()
    assert entry["Comment"].strip()
    assert entry["Exec"] == "volna"
    assert entry["Icon"] == APP_ID
    assert entry["Terminal"] == "false"
    assert entry["StartupNotify"] == "true"
    categories = entry["Categories"].split(";")[:-1]
    assert categories[:2] == ["Utility", "FileManager"]


def test_metainfo_identifies_the_application() -> None:
    component = metainfo()

    assert component.tag == "component"
    assert component.get("type") == "desktop-application"
    assert component.findtext("id") == APP_ID
    assert component.findtext("launchable") == f"{APP_ID}.desktop"
    assert component.find("launchable").get("type") == "desktop-id"
    assert component.findtext("metadata_license") == "CC0-1.0"
    assert component.findtext("project_license") == APP_LICENSE


def test_metainfo_is_in_english_and_describes_the_application() -> None:
    component = metainfo()
    texts = [
        component.findtext("name"),
        component.findtext("summary"),
        component.findtext("developer/name"),
        *[
            "".join(element.itertext()).strip()
            for element in component.findall("description/p")
        ],
        *[
            "".join(element.itertext()).strip()
            for element in component.findall("description/ul/li")
        ],
        *[
            "".join(element.itertext()).strip()
            for element in component.findall("screenshots/screenshot/caption")
        ],
        *[
            "".join(element.itertext()).strip()
            for element in component.findall("releases/release/description//*")
        ],
    ]

    assert component.findtext("name") == "Volna"
    assert component.findtext("summary").strip()
    assert component.findtext("developer/name").strip()
    assert component.find("description/p") is not None
    for text in texts:
        assert text is not None and text.strip()
        assert not re.search("[А-Яа-яЁё]", text), text


def test_metainfo_has_links_rating_branding_and_screenshot() -> None:
    component = metainfo()

    urls = {url.get("type"): url.text for url in component.findall("url")}
    assert urls["homepage"] == APP_WEBSITE
    assert urls["bugtracker"] == f"{APP_WEBSITE}/issues"

    rating = component.find("content_rating")
    assert rating is not None
    assert rating.get("type") == "oars-1.1"

    colors = component.findall("branding/color")
    assert {color.get("type") for color in colors} == {"primary"}
    assert {color.get("scheme_preference") for color in colors} == {"light", "dark"}
    for color in colors:
        assert re.fullmatch(r"#[0-9a-fA-F]{6}", color.text)

    screenshots = component.findall("screenshots/screenshot")
    assert screenshots
    assert any(screenshot.get("type") == "default" for screenshot in screenshots)
    for screenshot in screenshots:
        match = SCREENSHOT_URL.match(screenshot.findtext("image"))
        assert match is not None
        assert (ROOT / match.group(1)).is_file()


def test_metainfo_lists_the_first_release() -> None:
    releases = metainfo().findall("releases/release")

    assert releases
    first = releases[0]
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", first.get("version"))
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", first.get("date"))
    assert first.find("description") is not None


@pytest.mark.parametrize("size", (16, 32, 48, 64, 128, 256, 512))
def test_metainfo_icon_is_shipped_in_hicolor(size: int) -> None:
    icon = ICONS_DIR / f"{size}x{size}" / "apps" / f"{APP_ID}.png"
    assert icon.is_file()


@pytest.mark.skipif(
    shutil.which("desktop-file-validate") is None,
    reason="desktop-file-validate is not installed",
)
def test_desktop_file_validates() -> None:
    result = subprocess.run(
        ["desktop-file-validate", str(DESKTOP_PATH)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(
    shutil.which("appstreamcli") is None,
    reason="appstreamcli is not installed",
)
def test_appstream_metadata_validates() -> None:
    result = subprocess.run(
        ["appstreamcli", "validate", "--no-net", str(METAINFO_PATH)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
