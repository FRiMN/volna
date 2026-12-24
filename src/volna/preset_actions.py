"""Preset actions: select, apply, save, rename and delete view presets.

The panel section that shows the field and the dropdown lives in
:mod:`volna.view_panel.presets`; the book, its built-in presets and its file
storage live in :mod:`volna.display.presets`. This module owns the rules the
section asks for: which preset the field names, which snapshot a change
selects, where a deleted selection falls back to, and whether a save reached
the disk.

Applying a snapshot still changes the active tab, and the panel lives in the
window; both go through :class:`PresetHost`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from .display import (  # noqa: E402
    BUILTIN_PRESETS,
    DEFAULT_PRESET_ID,
    BindingResolution,
    FolderBindingError,
    FolderPresetBook,
    FolderPresetsStore,
    MemoryFolderPresetsStore,
    Preset,
    PresetBook,
    PresetError,
    PresetStore,
    ViewCapabilities,
    ViewSettings,
    normalize_path,
    settings_fields,
)
from .journal import Journal, Level  # noqa: E402
from .trash import is_trash_location  # noqa: E402
from .view_panel.preset_dialogs import (  # noqa: E402
    DeleteDialog,
    RenameDialog,
    SaveDialog,
)
from .view_panel.presets import BindingView, PresetsSection  # noqa: E402


class PresetHost(Protocol):
    """What preset actions need from the window that owns them."""

    def current_settings(self) -> ViewSettings:
        """The active tab's snapshot, or the initial one before a tab exists."""
        ...

    def apply_settings(self, **changes: object) -> bool:
        """Apply fields to the active tab; ``False`` when there is no tab."""
        ...

    def close_view_panel(self) -> None:
        """Dismiss the View panel (a dialog is about to take focus)."""
        ...

    def open_view_panel(self) -> None:
        """Bring the View panel back after the dialog ends."""
        ...

    def sync_view_panel(self) -> None:
        """Repaint the panel after the preset book changed."""
        ...

    def note(self, text: str) -> None:
        """Show a short status-bar note."""
        ...

    def current_path(self) -> Path | None:
        """The active tab's directory, or ``None`` before a tab exists."""
        ...

    def current_temporary(self) -> bool:
        """Whether the active tab shows a temporary bound view."""
        ...

    def current_base_preset_id(self) -> str | None:
        """The preset id the active tab returns to when leaving a bound folder."""
        ...

    def folder_rules_changed(self, *, force: bool = False) -> None:
        """Recompute the affected tabs after bindings or presets changed."""
        ...


class PresetActions:
    """The preset book, its selection and its three dialogs."""

    def __init__(
        self,
        host: PresetHost,
        *,
        parent: Gtk.Window,
        book: PresetBook,
        store: PresetStore,
        folder_book: FolderPresetBook | None = None,
        folder_store: FolderPresetsStore | None = None,
        journal: Journal,
        capabilities: ViewCapabilities,
    ) -> None:
        self._host = host
        self._store = store
        self._journal = journal
        self._capabilities = capabilities
        self.book = book
        self.folder_book = folder_book or FolderPresetBook()
        self._folder_store = folder_store or MemoryFolderPresetsStore()
        self.section = PresetsSection(self)
        self.save_dialog = SaveDialog(parent)
        self.rename_dialog = RenameDialog(parent)
        self.delete_dialog = DeleteDialog(parent)

        initial = book.preset_for(host.current_settings(), capabilities)
        book.select(initial.id if initial is not None else None)

    def visible_presets(self) -> tuple[Preset, ...]:
        return self.book.presets()

    def active_preset(self) -> Preset | None:
        """The preset the field names: the selection first, then any match.

        Two presets can hold the same snapshot (a custom copy of a built-in);
        the one the user picked must win over the first one in the list.
        """
        return self.preset_for_settings(self._host.current_settings())

    def preset_for_settings(self, settings: ViewSettings) -> Preset | None:
        """The preset the field names for ``settings`` (selection first)."""
        applied = self.book.applied(settings, self._capabilities)
        if applied is not None:
            return applied

        return self.book.preset_for(settings, self._capabilities)

    def resolve_folder(self, path: Path) -> BindingResolution | None:
        """The nearest rule for ``path``, with its preset's liveness."""
        return self.folder_book.resolve(
            path,
            lambda preset_id: self.book.resolve(preset_id) is not None,
        )

    def binding_view(self) -> BindingView:
        path = self._host.current_path()
        if path is None:
            return BindingView(state="unavailable")
        if is_trash_location(path):
            return BindingView(state="unavailable", trash=True)

        try:
            normalized = normalize_path(path)
        except FolderBindingError:
            return BindingView(state="unavailable")

        active = self.active_preset()
        temporary = self._host.current_temporary()
        base_preset_name: str | None = None
        if temporary:
            base_id = self._host.current_base_preset_id()
            if base_id is not None:
                base_preset = self.book.resolve(base_id)
                base_preset_name = (
                    base_preset.display_name if base_preset is not None else None
                )

        own = self.folder_book.own_binding(normalized) is not None
        active_name = active.display_name if active is not None else None
        active_id = active.id if active is not None else None
        resolution = self.resolve_folder(Path(normalized))
        if resolution is None:
            return BindingView(
                state="none",
                own=own,
                temporary=temporary,
                base_preset_name=base_preset_name,
                active_preset_name=active_name,
                active_preset_id=active_id,
            )
        if not resolution.live:
            return BindingView(
                state="broken",
                own=own,
                temporary=temporary,
                base_preset_name=base_preset_name,
                active_preset_name=active_name,
                active_preset_id=active_id,
                origin=None if resolution.own else resolution.binding.path,
            )

        preset = self.book.resolve(resolution.binding.preset_id)
        return BindingView(
            state="own" if resolution.own else "inherited",
            preset_name=preset.display_name if preset is not None else None,
            preset_id=preset.id if preset is not None else None,
            origin=None if resolution.own else resolution.binding.path,
            own=own,
            temporary=temporary,
            base_preset_name=base_preset_name,
            active_preset_name=active_name,
            active_preset_id=active_id,
        )

    def bind_current_preset(self) -> None:
        """Bind the active folder (and its subtree) to the active preset."""
        active = self.active_preset()
        path = self._host.current_path()
        if active is None or path is None or is_trash_location(path):
            return

        try:
            normalized = normalize_path(path)
        except FolderBindingError:
            return

        was_own = self.folder_book.own_binding(normalized) is not None
        self.folder_book.bind(normalized, active.id)
        self._host.folder_rules_changed(force=True)
        done = (
            _("Привязка заменена: «%(name)s»") % {"name": active.display_name}
            if was_own
            else _("Папка привязана: «%(name)s»") % {"name": active.display_name}
        )
        self._report_bindings(done)

    def unbind_current_preset(self) -> None:
        path = self._host.current_path()
        if path is None or is_trash_location(path):
            return

        if not self.folder_book.unbind(path):
            return

        self._host.folder_rules_changed(force=False)
        self._report_bindings(_("Привязка снята"))

    def unbind_folder(self, path: str) -> None:
        """Remove an own rule from «Настройки → Папки»."""
        if not self.folder_book.unbind(path):
            return

        self._host.folder_rules_changed(force=False)
        self._report_bindings(_("Привязка снята"))

    def rebase_folder_bindings(self, old: Path, new: Path) -> int:
        """A directory was renamed: move rules under it and save."""
        moved = self.folder_book.rebase(old, new)
        if moved:
            self.persist_folder_bindings()
        return moved

    def rule_rows(self) -> tuple[tuple[str, str | None, bool], ...]:
        """Own rules for the settings page: path, name, broken flag."""
        rows: list[tuple[str, str | None, bool]] = []
        for binding in self.folder_book.bindings:
            preset = self.book.resolve(binding.preset_id)
            rows.append(
                (
                    binding.path,
                    preset.display_name if preset is not None else None,
                    preset is None,
                )
            )
        return tuple(rows)

    def apply_preset(self, preset_id: str) -> None:
        preset = self.book.find(preset_id)
        if preset is None:
            return

        if not self._host.apply_settings(**settings_fields(preset.settings)):
            return

        self.book.select(preset_id)
        self._host.sync_view_panel()

    def open_rename_dialog(self, preset_id: str) -> None:
        preset = self.book.find(preset_id)
        if preset is None or preset.builtin:
            return

        self.rename_dialog.open(
            preset.display_name,
            on_save=lambda name: self._rename_preset(preset_id, name),
            on_done=self._panel_restore(),
        )

    def open_save_dialog(self) -> None:
        current = self._host.current_settings()
        active = self.book.preset_for(current, self._capabilities)
        suggested = (
            _("%(name)s (копия)") % {"name": active.display_name}
            if active is not None
            else _("Мой вид")
        )
        existing = [preset.display_name for preset in self.book.presets()]
        self.save_dialog.open(
            suggested,
            existing,
            on_save=lambda name: self._save_preset(name, current),
            on_done=self._panel_restore(),
        )

    def open_delete_dialog(self, preset_id: str) -> None:
        preset = self.book.find(preset_id)
        if preset is None or preset.builtin:
            return

        self.delete_dialog.open(
            preset.display_name,
            on_confirm=lambda: self._delete_preset(preset_id),
            on_done=self._panel_restore(),
            bound_folders=self.folder_book.count_preset(preset_id),
        )

    def close_panel(self) -> None:
        self._host.close_view_panel()

    def forget_manual_selection(self) -> None:
        """A manual change to the snapshot ends the selection (design §18.3)."""
        if self.book.selected() is None:
            return

        if self.book.applied(self._host.current_settings(), self._capabilities) is None:
            self.book.clear_selection()

    def persist(self) -> bool:
        saved = self._store.save(self.book.custom)
        if not saved:
            self._journal.record(
                Level.WARNING,
                "settings",
                _("Не удалось сохранить пресеты"),
                _("изменения останутся только в памяти"),
            )
        return saved

    def persist_folder_bindings(self) -> bool:
        saved = self._folder_store.save(self.folder_book.bindings)
        if not saved:
            self._journal.record(
                Level.WARNING,
                "settings",
                _("Не удалось сохранить привязки папок"),
                _("изменения останутся только в памяти"),
            )
        return saved

    def _rename_preset(self, preset_id: str, name: str) -> str | None:
        try:
            renamed = self.book.rename(preset_id, name)
        except PresetError as exc:
            return str(exc)

        self._host.sync_view_panel()
        self._report_saved(
            _("Пресет переименован: %(name)s") % {"name": renamed.display_name}
        )
        return None

    def _save_preset(self, name: str, settings: ViewSettings) -> str | None:
        try:
            saved = self.book.save(name, settings)
        except PresetError as exc:
            return str(exc)

        self._host.sync_view_panel()
        self._report_saved(
            _("Пресет сохранён: %(name)s") % {"name": saved.display_name}
        )
        return None

    def _delete_preset(self, preset_id: str) -> None:
        preset = self.book.find(preset_id)
        if preset is None:
            return

        affected = self._current_rule_uses_preset(preset_id)
        was_selected = self.book.delete(preset_id)
        removed = self.folder_book.forget_preset(preset_id)
        if was_selected and not affected:
            self.book.select(DEFAULT_PRESET_ID)
            default = BUILTIN_PRESETS[0]
            self._host.apply_settings(**settings_fields(default.settings))

        self._host.folder_rules_changed(force=False)
        self._host.sync_view_panel()
        presets_saved = self.persist()
        if presets_saved:
            folder_saved = self.persist_folder_bindings() if removed else True
        else:
            folder_saved = False

        done = _("Пресет удалён: %(name)s") % {"name": preset.display_name}
        if presets_saved and folder_saved:
            self._host.note(done)
        elif presets_saved:
            self._host.note(
                _("%(done)s (не сохранено: привязки изменены только в памяти)")
                % {"done": done}
            )
        else:
            self._host.note(
                _("%(done)s (не сохранено: изменения только в памяти)") % {"done": done}
            )

    def _current_rule_uses_preset(self, preset_id: str) -> bool:
        path = self._host.current_path()
        if path is None or is_trash_location(path):
            return False
        resolution = self.resolve_folder(path)
        if (
            resolution is None
            or not resolution.live
            or not self._host.current_temporary()
        ):
            return False

        current = self.book.resolve(resolution.binding.preset_id)
        return current is not None and current.id == preset_id

    def _panel_restore(self) -> Callable[[], None]:
        """Close the panel for a dialog and hand it back when the dialog ends.

        The popover holds a grab, so an open dialog could not take keyboard
        focus. The preset menu is restored too: the action came from a row in
        it. The menu is a child popover, so it waits for the panel to be shown.
        """
        menu_was_open = self.section.menu_open
        self._host.close_view_panel()

        def restore() -> None:
            self._host.open_view_panel()
            if menu_was_open:
                GLib.idle_add(self._reopen_menu)

        return restore

    def _reopen_menu(self) -> bool:
        self.section.open_menu()
        return False

    def _report_saved(self, done: str) -> None:
        """Announce the change, but never claim a write that did not happen."""
        if self.persist():
            self._host.note(done)
            return

        self._host.note(
            _("%(done)s (не сохранено: изменения только в памяти)") % {"done": done}
        )

    def _report_bindings(self, done: str) -> None:
        if self.persist_folder_bindings():
            self._host.note(done)
            return

        self._host.note(
            _("%(done)s (не сохранено: изменения только в памяти)") % {"done": done}
        )
