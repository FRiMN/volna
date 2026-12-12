"""«Места» panel widget: registry order, stored visibility and the empty state.

The panel is a pure renderer, so every test builds it from two placeholder
rows under the private display; no XDG lookup is involved. GTK modules are
imported after the ``gtk_display`` fixture (R-GTK-TESTS).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")

from volna.display import PlacesState  # noqa: E402
from volna.places import Place, VolumePlace  # noqa: E402

HOME = Path("/home/frimm")


def _walk(widget: object) -> Iterator[object]:
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _by_class(root: object, name: str) -> list[object]:
    return [widget for widget in _walk(root) if widget.has_css_class(name)]


def _places() -> tuple[Place, ...]:
    return (
        Place("home", "Домашняя папка", HOME, "home"),
        Place("downloads", "Загрузки", HOME / "Загрузки", "folder"),
    )


def _panel(selected: list[Path], mounted: list[str] | None = None) -> object:
    from volna.places_panel import PlacesPanel

    return PlacesPanel(
        _places(),
        selected.append,
        on_mount=mounted.append if mounted is not None else None,
    )


def _names(panel: object) -> list[str]:
    return [label.get_text() for label in _by_class(panel.widget, "volna-places-name")]


def test_rows_follow_the_registry_order(gtk_display) -> None:
    panel = _panel([])

    panel.show(PlacesState())

    assert _names(panel) == ["Домашняя папка", "Загрузки"]
    rows = _by_class(panel.widget, "volna-places-row")
    assert len(rows) == 2
    assert rows[0].get_tooltip_text() == f"Домашняя папка — {HOME}"
    assert rows[1].get_tooltip_text() == f"Загрузки — {HOME / 'Загрузки'}"


def test_a_hidden_place_is_not_built(gtk_display) -> None:
    panel = _panel([])

    panel.show(PlacesState(hidden=frozenset({"downloads"})))

    assert _names(panel) == ["Домашняя папка"]
    assert not _by_class(panel.widget, "volna-places-empty")


def test_hiding_every_place_shows_the_explanation(gtk_display) -> None:
    panel = _panel([])
    panel.show(PlacesState())

    panel.show(PlacesState(hidden=frozenset({"home", "downloads"})))

    assert _names(panel) == []
    titles = _by_class(panel.widget, "volna-places-empty-title")
    hints = _by_class(panel.widget, "volna-places-empty-hint")
    assert [label.get_text() for label in titles] == ["Все места скрыты"]
    assert [label.get_text() for label in hints] == ["Включите их в «Настройках»."]


def test_showing_again_replaces_the_empty_state(gtk_display) -> None:
    panel = _panel([])
    hidden = PlacesState(hidden=frozenset({"home", "downloads"}))
    panel.show(hidden)

    panel.show(PlacesState())

    assert _names(panel) == ["Домашняя папка", "Загрузки"]
    assert not _by_class(panel.widget, "volna-places-empty")


def test_a_click_reports_the_row_path(gtk_display) -> None:
    selected: list[Path] = []
    panel = _panel(selected)
    panel.show(PlacesState())

    rows = _by_class(panel.widget, "volna-places-row")
    rows[1].emit("clicked")

    assert selected == [HOME / "Загрузки"]


def test_repeated_show_does_not_duplicate_rows(gtk_display) -> None:
    panel = _panel([])

    panel.show(PlacesState())
    panel.show(PlacesState())
    panel.show(PlacesState(hidden=frozenset({"downloads"})))

    assert _names(panel) == ["Домашняя папка"]


def _group_places() -> dict[str, tuple[Place, ...]]:
    return {
        "bookmarks": (Place("bookmark:/p", "Проект", Path("/p"), "folder"),),
        "devices": (Place("device:/", "/", Path("/"), "drive"),),
        "network": (Place("network:/s", "share", Path("/s"), "network"),),
    }


def _group_titles(panel: object) -> list[str]:
    return [label.get_text() for label in _by_class(panel.widget, "volna-places-group")]


def _group_row_names(panel: object) -> list[str]:
    names: list[str] = []
    for row in _by_class(panel.widget, "volna-places-group-row"):
        names.extend(label.get_text() for label in _by_class(row, "volna-places-name"))

    return names


def test_groups_follow_the_places_in_the_registry_order(gtk_display) -> None:
    panel = _panel([])

    panel.show(PlacesState(), _group_places())

    assert _names(panel) == ["Домашняя папка", "Загрузки", "Проект", "/", "share"]
    assert _group_titles(panel) == ["Закладки", "Устройства", "Сеть"]
    assert _group_row_names(panel) == ["Проект", "/", "share"]


def test_a_disabled_group_is_not_rendered(gtk_display) -> None:
    panel = _panel([])

    panel.show(
        PlacesState(disabled_groups=frozenset({"devices"})),
        _group_places(),
    )

    assert _group_titles(panel) == ["Закладки", "Сеть"]
    assert _group_row_names(panel) == ["Проект", "share"]


def test_an_empty_enabled_group_explains_itself(gtk_display) -> None:
    panel = _panel([])
    groups = _group_places()
    groups["network"] = ()

    panel.show(PlacesState(), groups)

    assert _group_titles(panel) == ["Закладки", "Устройства", "Сеть"]
    hints = [label.get_text() for label in _by_class(panel.widget, "volna-places-hint")]
    assert hints == ["Нет подключённых сетевых расположений"]
    assert _group_row_names(panel) == ["Проект", "/"]


def test_a_group_row_navigates(gtk_display) -> None:
    selected: list[Path] = []
    panel = _panel(selected)

    panel.show(PlacesState(), _group_places())

    rows = _by_class(panel.widget, "volna-places-group-row")
    rows[1].emit("clicked")

    assert selected == [Path("/")]


def test_groups_need_provider_data_to_render(gtk_display) -> None:
    panel = _panel([])
    hidden = PlacesState(hidden=frozenset({"home", "downloads"}))

    panel.show(hidden)

    assert _group_titles(panel) == []
    assert [
        label.get_text()
        for label in _by_class(panel.widget, "volna-places-empty-title")
    ] == ["Все места скрыты"]


def test_groups_keep_the_panel_from_looking_empty(gtk_display) -> None:
    panel = _panel([])
    hidden = PlacesState(hidden=frozenset({"home", "downloads"}))

    panel.show(hidden, _group_places())

    assert _names(panel) == ["Проект", "/", "share"]
    assert _group_titles(panel) == ["Закладки", "Устройства", "Сеть"]
    assert not _by_class(panel.widget, "volna-places-empty")


# -- attached but unmounted volumes ------------------------------------------


def _volume_row() -> VolumePlace:
    return VolumePlace(
        id="volume:u-1",
        label="usb",
        volume_id="u-1",
        summary="usb · не смонтирован · USB disk · /dev/sdb1",
    )


def test_a_volume_row_renders_inside_its_group(gtk_display) -> None:
    panel = _panel([])
    groups = {"devices": (_volume_row(),)}

    panel.show(PlacesState(), groups)

    assert _group_row_names(panel) == ["usb"]
    row = _by_class(panel.widget, "volna-places-group-row")[0]
    assert row.has_css_class("is-unmounted")
    assert row.get_tooltip_text() == "usb · не смонтирован · USB disk · /dev/sdb1"


def test_clicking_a_volume_row_mounts_instead_of_navigating(gtk_display) -> None:
    selected: list[Path] = []
    mounted: list[str] = []
    panel = _panel(selected, mounted)
    panel.show(PlacesState(), {"devices": (_volume_row(),)})

    _by_class(panel.widget, "volna-places-group-row")[0].emit("clicked")

    assert mounted == ["u-1"]
    assert selected == []
