"""Tab and listing icons: friendly names for known folders, names for row glyphs."""

from pathlib import Path

from volna.naming import (
    content_icon,
    content_icon_label,
    location_label,
    tab_icon,
    tab_title,
    window_title,
)
from volna.trash import TRASH_LOCATION, TRASH_URI


def test_home_location_has_friendly_name_and_icon() -> None:
    home = Path.home()
    assert tab_title(home) == "Домашняя папка"
    assert tab_icon(home) == "home"


def test_downloads_folder_in_home_uses_download_icon() -> None:
    for name in ("Загрузки", "Downloads"):
        path = Path.home() / name
        assert tab_title(path) == name
        assert tab_icon(path) == "down"


def test_downloads_folder_elsewhere_is_an_ordinary_folder(tmp_path: Path) -> None:
    path = tmp_path / "Загрузки"
    assert tab_title(path) == "Загрузки"
    assert tab_icon(path) == "folder"


def test_nested_directory_uses_its_basename(tmp_path: Path) -> None:
    path = tmp_path / "projects" / "volna"
    assert tab_title(path) == "volna"
    assert tab_icon(path) == "folder"


def test_virtual_trash_is_named_and_glyphed() -> None:
    assert tab_title(TRASH_LOCATION) == "Корзина"
    assert tab_icon(TRASH_LOCATION) == "trash"


def test_location_label_uses_the_full_trash_uri() -> None:
    assert location_label(TRASH_LOCATION) == TRASH_URI
    assert location_label(Path("/tmp")) == "/tmp"


def test_window_title_is_the_full_location_plus_the_app_name() -> None:
    # The window title carries the full path, not the friendly tab name:
    # the task switcher must tell two «Волна» windows apart (issue #148).
    assert window_title(Path("/home/user/Downloads")) == "/home/user/Downloads — Волна"
    assert window_title(Path.home()) == f"{Path.home()} — Волна"
    assert window_title(Path("/")) == "/ — Волна"
    assert window_title(TRASH_LOCATION) == f"{TRASH_URI} — Волна"


def test_window_title_keeps_spaces_and_unicode_intact() -> None:
    path = Path("/tmp/пробелы и ＝uniкод")
    assert window_title(path) == f"{path} — Волна"


def test_filesystem_root_is_named_by_its_path() -> None:
    assert tab_title(Path("/")) == "/"
    assert tab_icon(Path("/")) == "folder"


def test_listing_folders_use_the_saturated_glyph() -> None:
    assert content_icon(True) == "folder-filled"
    assert content_icon(False) == "file"


def test_listing_glyph_carries_an_accessible_name() -> None:
    assert content_icon_label(True) == "Папка"
    assert content_icon_label(False) == "Файл"


def test_executable_file_differs_by_shape_not_colour() -> None:
    assert content_icon(False, True) == "file-exec"
    # A directory stays a folder even if its execute bits are set: those bits
    # only let one enter it, and the entry is not a program.
    assert content_icon(True, True) == "folder-filled"
    assert content_icon_label(False, True) == "Исполняемый файл"
