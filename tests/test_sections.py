"""Left panel section objects: ids, titles and which sections follow the tab.

The classes own the page and its fill policy; these tests pin the policy table
so adding a section cannot silently give it tab-following behaviour. The
bookmark section also owns the list and the store, so its add/rename/remove
contract is checked here without a window.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("gi")


@pytest.fixture(autouse=True)
def _collect_gtk_objects() -> Iterator[None]:
    """Free the widget cycles while the display is still alive.

    A test that closes its window leaves GTK signal handlers forming cycles;
    the session display fixture ends before the interpreter's final GC, and
    finalizing those wrappers against a dead display aborts the process. One
    collection after each test keeps the teardown deterministic.
    """
    yield

    import gc

    gc.collect()


def _sections():
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from volna.bookmarks import BookmarkBook
    from volna.bookmarks.section import BookmarksSection
    from volna.bookmarks.store import MemoryBookmarkStore
    from volna.devices.section import DevicesSection
    from volna.display import PlacesState
    from volna.history.section import HistorySection
    from volna.network.section import NetworkSection
    from volna.places import Place
    from volna.sections import FilesSection, PlacesSection

    parent = Gtk.Window()
    place = Place("home", "Домашняя папка", Path("/home/frimm"), "home")
    sections = [
        PlacesSection((place,), PlacesState(), lambda _path: None, BookmarkBook()),
        FilesSection(lambda _path: None),
        BookmarksSection(
            BookmarkBook(),
            MemoryBookmarkStore(),
            lambda: None,
            lambda _path: None,
            lambda _note: None,
            lambda _error: None,
            parent,
        ),
        HistorySection(lambda _index: None),
        DevicesSection(lambda _path: None),
        NetworkSection(lambda _path: None, lambda _note: None, parent),
    ]
    return sections, parent


def _close(sections, parent) -> None:
    for section in sections:
        section.close()
    parent.destroy()


def test_sections_cover_every_stored_id(gtk_display) -> None:
    from volna.display import LEFT_SECTIONS

    sections, parent = _sections()
    try:
        assert [section.id for section in sections] == list(LEFT_SECTIONS)
        assert [section.title for section in sections] == list(LEFT_SECTIONS.values())
    finally:
        _close(sections, parent)


def test_bookmarks_history_and_devices_follow_the_active_tab(gtk_display) -> None:
    sections, parent = _sections()
    try:
        following = [section.id for section in sections if section.follows_tab]
        assert following == ["bookmarks", "history", "devices"]
    finally:
        _close(sections, parent)


def test_only_files_exposes_the_locate_action(gtk_display) -> None:
    sections, parent = _sections()
    try:
        locate = [section.id for section in sections if section.shows_locate]
        assert locate == ["files"]
    finally:
        _close(sections, parent)


def test_revealing_under_a_hidden_directory_lifts_the_filter(
    gtk_display, tmp_path: Path
) -> None:
    child = tmp_path / ".hidden" / "child"
    child.mkdir(parents=True)
    plain = tmp_path / "plain"
    plain.mkdir()
    sections, parent = _sections()
    files = sections[1]
    try:
        files.panel.set_show_hidden(False)
        assert files.reveal(child, focus=False) is True

        assert files.panel.show_hidden() is True
        assert files.panel.selected_path() == child
    finally:
        _close(sections, parent)


def test_revealing_a_visible_directory_keeps_the_filter(
    gtk_display, tmp_path: Path
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    sections, parent = _sections()
    files = sections[1]
    try:
        files.panel.set_show_hidden(False)
        assert files.reveal(plain, focus=False) is True

        assert files.panel.show_hidden() is False
    finally:
        _close(sections, parent)


def test_the_files_hidden_toggle_reports_its_state(gtk_display) -> None:
    sections, parent = _sections()
    files = sections[1]
    try:
        action = next(
            action for action in files.actions if action.id == "toggle-hidden"
        )
        assert action.state() == ("eye", "Скрыть скрытые каталоги")

        action.activate()

        assert action.state() == ("eye-off", "Показывать скрытые каталоги")
    finally:
        _close(sections, parent)


def test_network_section_starts_discovery_once_while_loading(
    gtk_display, monkeypatch
) -> None:
    import volna.network.section as network_section
    from volna.network import NetworkView

    calls: list[object] = []
    monkeypatch.setattr(
        network_section,
        "volume_places",
        lambda: calls.append("volume") or [],
    )
    monkeypatch.setattr(
        network_section,
        "read_network",
        lambda _volume=None: calls.append("read") or NetworkView(),
    )
    sections, parent = _sections()
    network = sections[-1]
    try:
        network._loading = True
        network.refresh(None)
        assert calls == []
    finally:
        network.close()
        _close(sections, parent)


# -- «Закладки» ---------------------------------------------------------------


class _SectionRig:
    def __init__(self, tmp_path: Path, store=None, current: Path | None = None):
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        from volna.bookmarks import BookmarkBook
        from volna.bookmarks.section import BookmarksSection
        from volna.bookmarks.store import MemoryBookmarkStore

        self.parent = Gtk.Window()
        self.store = store or MemoryBookmarkStore()
        self.notes: list[str] = []
        self.errors: list[str] = []
        self.opened: list[Path] = []
        self.changes: list[int] = []
        self.current = current if current is not None else tmp_path
        self.section = BookmarksSection(
            BookmarkBook(),
            self.store,
            lambda: self.current,
            self.opened.append,
            self.notes.append,
            self.errors.append,
            self.parent,
            on_change=lambda: self.changes.append(1),
        )

    def close(self) -> None:
        self.section.close()
        self.parent.destroy()


def test_bookmark_section_has_no_header_action(gtk_display, tmp_path: Path) -> None:
    """The add control lives on the tab, not in the panel header."""
    rig = _SectionRig(tmp_path)
    try:
        assert rig.section.actions == ()
    finally:
        rig.close()


def test_add_keeps_the_directory(gtk_display, tmp_path: Path) -> None:
    rig = _SectionRig(tmp_path)
    try:
        rig.section.add(rig.current)

        assert [b.path for b in rig.section.book.items] == [tmp_path]
        assert rig.store.saved == rig.section.book.items
        assert rig.notes == [f"Закладка добавлена: {tmp_path.name}"]
        assert rig.errors == []
        assert rig.changes == [1]
    finally:
        rig.close()


def test_toggle_adds_and_removes(gtk_display, tmp_path: Path) -> None:
    rig = _SectionRig(tmp_path)
    try:
        rig.section.toggle(tmp_path)
        assert [b.path for b in rig.section.book.items] == [tmp_path]
        assert rig.notes == [f"Закладка добавлена: {tmp_path.name}"]

        rig.section.toggle(tmp_path)
        assert rig.section.book.items == ()
        assert rig.notes[-1] == f"Закладка удалена: {tmp_path.name}"
        assert rig.changes == [1, 1]
    finally:
        rig.close()


def test_add_reports_a_duplicate_without_saving(gtk_display, tmp_path: Path) -> None:
    rig = _SectionRig(tmp_path)
    try:
        rig.section.add(tmp_path)
        rig.notes.clear()

        rig.section.add(tmp_path)

        assert len(rig.section.book) == 1
        assert rig.notes == [f"Уже в закладках: {tmp_path.name}"]
    finally:
        rig.close()


def test_remove_drops_the_bookmark_and_saves(gtk_display, tmp_path: Path) -> None:
    rig = _SectionRig(tmp_path)
    try:
        bookmark = rig.section.book.add(tmp_path)
        rig.section._remove(tmp_path)

        assert rig.section.book.items == ()
        assert rig.store.saved == ()
        assert rig.notes[-1] == f"Закладка удалена: {bookmark.label}"
    finally:
        rig.close()


def test_rename_returns_label_errors_to_the_dialog(gtk_display, tmp_path: Path) -> None:
    rig = _SectionRig(tmp_path)
    try:
        rig.section.book.add(tmp_path)

        error = rig.section._rename(tmp_path, "   ")

        assert error is not None
        assert "не может быть пустым" in error
        assert rig.notes == []
    finally:
        rig.close()


def test_rename_updates_the_list_and_saves(gtk_display, tmp_path: Path) -> None:
    rig = _SectionRig(tmp_path)
    try:
        rig.section.book.add(tmp_path)

        assert rig.section._rename(tmp_path, "  Мой  проект ") is None

        assert rig.section.book.items[0].label == "Мой проект"
        assert rig.store.saved[0].label == "Мой проект"
        assert rig.notes == ["Закладка переименована: Мой проект"]
    finally:
        rig.close()


def test_failed_save_keeps_the_list_and_reports_the_error(
    gtk_display, tmp_path: Path
) -> None:
    class _FailingStore:
        def load(self):
            from volna.bookmarks.store import BookmarkDocument

            return BookmarkDocument()

        def save(self, _bookmarks):
            return False

    rig = _SectionRig(tmp_path, store=_FailingStore())
    try:
        rig.section.add(tmp_path)

        assert len(rig.section.book) == 1
        assert rig.errors == ["Не удалось сохранить закладки"]
        assert rig.notes == []
    finally:
        rig.close()
