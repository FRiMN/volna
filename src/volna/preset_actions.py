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
from typing import Protocol

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from .display import (  # noqa: E402
    BUILTIN_PRESETS,
    DEFAULT_PRESET_ID,
    Preset,
    PresetBook,
    PresetError,
    PresetStore,
    ViewCapabilities,
    ViewSettings,
    settings_fields,
)
from .journal import Journal, Level  # noqa: E402
from .view_panel.preset_dialogs import (  # noqa: E402
    DeleteDialog,
    RenameDialog,
    SaveDialog,
)
from .view_panel.presets import PresetsSection  # noqa: E402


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


class PresetActions:
    """The preset book, its selection and its three dialogs."""

    def __init__(
        self,
        host: PresetHost,
        *,
        parent: Gtk.Window,
        book: PresetBook,
        store: PresetStore,
        journal: Journal,
        capabilities: ViewCapabilities,
    ) -> None:
        self._host = host
        self._store = store
        self._journal = journal
        self._capabilities = capabilities
        self.book = book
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
        settings = self._host.current_settings()
        applied = self.book.applied(settings, self._capabilities)
        if applied is not None:
            return applied

        return self.book.preset_for(settings, self._capabilities)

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
            preset.name,
            on_save=lambda name: self._rename_preset(preset_id, name),
            on_done=self._panel_restore(),
        )

    def open_save_dialog(self) -> None:
        current = self._host.current_settings()
        active = self.book.preset_for(current, self._capabilities)
        suggested = f"{active.name} (копия)" if active is not None else "Мой вид"
        existing = [preset.name for preset in self.book.presets()]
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
            preset.name,
            on_confirm=lambda: self._delete_preset(preset_id),
            on_done=self._panel_restore(),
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
                "Не удалось сохранить пресеты",
                "изменения останутся только в памяти",
            )
        return saved

    def _rename_preset(self, preset_id: str, name: str) -> str | None:
        try:
            renamed = self.book.rename(preset_id, name)
        except PresetError as exc:
            return str(exc)

        self._host.sync_view_panel()
        self._report_saved(f"Пресет переименован: {renamed.name}")
        return None

    def _save_preset(self, name: str, settings: ViewSettings) -> str | None:
        try:
            saved = self.book.save(name, settings)
        except PresetError as exc:
            return str(exc)

        self._host.sync_view_panel()
        self._report_saved(f"Пресет сохранён: {saved.name}")
        return None

    def _delete_preset(self, preset_id: str) -> None:
        preset = self.book.find(preset_id)
        if preset is None:
            return

        was_selected = self.book.delete(preset_id)
        if was_selected:
            self.book.select(DEFAULT_PRESET_ID)
            default = BUILTIN_PRESETS[0]
            self._host.apply_settings(**settings_fields(default.settings))

        self._host.sync_view_panel()
        self._report_saved(f"Пресет удалён: {preset.name}")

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

        self._host.note(f"{done} (не сохранено: изменения только в памяти)")
