"""Left panel section objects: ids, titles and which sections follow the tab.

The classes own the page and its fill policy; these tests pin the policy table
so adding a section cannot silently give it tab-following behaviour.
"""

from __future__ import annotations

import pytest

pytest.importorskip("gi")


def _sections():
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.sections import (
        DevicesSection,
        FilesSection,
        HistorySection,
        NetworkSection,
        PlacesSection,
    )

    parent = Gtk.Window()
    sections = [
        PlacesSection(),
        FilesSection(lambda _path: None),
        HistorySection(lambda _index: None),
        DevicesSection(lambda _path: None),
        NetworkSection(lambda _path: None, lambda _note: None, parent),
    ]
    return sections, parent


def test_sections_cover_every_stored_id(gtk_display) -> None:
    from volna.display import LEFT_SECTIONS

    sections, parent = _sections()
    try:
        assert [section.id for section in sections] == list(LEFT_SECTIONS)
        assert [section.title for section in sections] == list(LEFT_SECTIONS.values())
    finally:
        parent.destroy()


def test_only_history_and_devices_follow_the_active_tab(gtk_display) -> None:
    sections, parent = _sections()
    try:
        following = [section.id for section in sections if section.follows_tab]
        assert following == ["history", "devices"]
    finally:
        parent.destroy()


def test_only_files_exposes_the_locate_action(gtk_display) -> None:
    sections, parent = _sections()
    try:
        locate = [section.id for section in sections if section.shows_locate]
        assert locate == ["files"]
    finally:
        parent.destroy()


def test_network_section_starts_discovery_once_while_loading(
    gtk_display, monkeypatch
) -> None:
    import volna.sections as sections_mod

    calls: list[object] = []
    monkeypatch.setattr(
        sections_mod,
        "volume_places",
        lambda: calls.append("volume") or [],
    )
    monkeypatch.setattr(
        sections_mod,
        "read_network",
        lambda _volume=None: calls.append("read") or sections_mod.NetworkView(),
    )
    sections, parent = _sections()
    network = sections[-1]
    try:
        network._loading = True
        network.refresh(None)
        assert calls == []
    finally:
        network.close()
        parent.destroy()
