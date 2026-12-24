"""Listing renames: one modeless window, one background job at a time.

A tab's row menu asks for a rename; the window takes the target and the
directory at the moment it opens, so a later navigation in the main window
cannot change what is being renamed. The filesystem call runs in a thread: a
rename on a slow mount would otherwise freeze the window for as long as the
call takes, and this operation has no progress to show, only a wait.

Nothing in «Операции» and nothing in the status bar: a single rename has no
progress and no cancel, so its only trace outside the window is one journal
row with the source «Файлы» (design/decisions/files/rename.md). What stays in
the window is the tab and bookmark policy: which listings show the new name,
which tabs follow a renamed directory, and which bookmarks move with it. The
module reports through :class:`RenameHost` instead of reaching into them.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import GLib, Gtk  # noqa: E402

from .files.rename import (  # noqa: E402
    RenameKind,
    RenameResult,
    RenameTarget,
    rename_report,
    validate_name,
)
from .files.rename_window import RenameWindow  # noqa: E402
from .journal import Journal, Level  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .trash import is_trash_location  # noqa: E402
from .views.item import ListingItem  # noqa: E402

_LOG = logging.getLogger("volna.rename_actions")

Renamer = Callable[[RenameTarget, Path, str], RenameResult]


@dataclass(frozen=True, slots=True)
class _RenameRequest:
    """One rename the window is showing: the target and its fixed directory."""

    target: RenameTarget
    directory: Path


class RenameHost(Protocol):
    """What listing renames need from the window that owns them."""

    @property
    def closing(self) -> bool:
        """True once the window has started to close; no UI updates then."""
        ...

    def tabs(self) -> Sequence[DirectoryTab]:
        """Every open tab; a renamed directory moves theirs paths with it."""
        ...

    def rebase_bookmarks(self, old: Path, new: Path) -> None:
        """Move the bookmarks at or under ``old`` to ``new`` and save them."""
        ...

    def rebase_folder_bindings(self, old: Path, new: Path) -> None:
        """Move folder-preset rules at or under ``old`` to ``new`` and save."""
        ...

    def rename_applied(self) -> None:
        """Repaint the tab titles and the active tab's path after a rename."""
        ...


class RenameActions:
    """Rename one listing entry through the modeless window."""

    def __init__(
        self,
        host: RenameHost,
        *,
        parent: Gtk.Window,
        journal: Journal,
        renamer: Renamer,
    ) -> None:
        self._host = host
        self._journal = journal
        self._renamer = renamer
        self._request: _RenameRequest | None = None
        self.window = RenameWindow(parent)

    def request(self, tab: DirectoryTab, item: ListingItem) -> None:
        """A row menu asks to rename one entry of ``tab``'s listing."""
        if self._host.closing or is_trash_location(tab.path):
            return

        path = Path(item.path)
        # The menu belongs to this listing: a stale row must not rename a path
        # outside the directory the user was looking at.
        if path.parent != tab.path:
            return

        self.start(RenameTarget(path, item.name, item.is_dir), tab.path)

    def start(self, target: RenameTarget, directory: Path) -> None:
        """Open the window for ``target``; a second call raises the open one."""
        if self._host.closing:
            return

        if self.window.is_open:
            self.window.present()
            return

        self._request = _RenameRequest(target, directory)
        self.window.open(
            name=target.name,
            is_dir=target.is_dir,
            on_confirm=self._submit,
        )

    def close(self) -> None:
        """Drop the window with the main one; a running job stops at delivery."""
        self.window.close()

    def _submit(self, typed: str) -> None:
        """The window confirmed: validate, then run the rename off the main loop."""
        request = self._request
        if request is None or self.window.is_busy:
            return

        problem = validate_name(typed, request.directory)
        if problem is not None:
            self.window.show_error(problem)
            return

        if typed == request.target.name:
            # The name on disk is the name the user left: close without a write
            # and without a journal row.
            self.window.close()
            return

        self.window.show_busy()
        threading.Thread(
            target=self._run,
            args=(request, typed),
            name="volna-rename",
            daemon=True,
        ).start()

    def _run(self, request: _RenameRequest, new_name: str) -> None:
        try:
            result = self._renamer(request.target, request.directory, new_name)
        except Exception as exc:  # noqa: BLE001 — reported in the window and journal
            _LOG.exception("rename failed")
            result = RenameResult(
                request.target,
                RenameKind.FAILED,
                error=_("Не удалось переименовать"),
                detail=str(exc),
            )

        GLib.idle_add(self._on_done, request, result, new_name)

    def _on_done(
        self,
        request: _RenameRequest,
        result: RenameResult,
        new_name: str,
    ) -> bool:
        if self._host.closing:
            return False

        old_name = request.target.name
        # The technical reason goes to the journal's detail; the message names
        # the old and the new name, because the paths are already in the file.
        detail = result.detail or (result.error or "")
        self._journal.record(
            Level.INFO if result.done else Level.ERROR,
            "files",
            rename_report(old_name, new_name, result.done),
            detail,
        )
        if not result.done:
            self.window.show_error(result.error or _("Не удалось переименовать"))
            return False

        self._request = None
        self.window.close()
        self._apply(request, result, new_name)
        return False

    def _apply(
        self,
        request: _RenameRequest,
        result: RenameResult,
        new_name: str,
    ) -> None:
        """Show the new name where it belongs: listings, tabs, bookmarks."""
        old_path = request.target.path
        new_path = result.new_path or (request.directory / new_name)
        self._host.rebase_folder_bindings(old_path, new_path)
        for tab in self._host.tabs():
            if tab.path == request.directory:
                tab.rename_entry(request.target.name, new_name)
            # Every tab may remember the old path in its trail; a tab inside
            # the renamed directory also moves onto the new one.
            tab.retarget(old_path, new_path)

        self._host.rebase_bookmarks(old_path, new_path)
        self._host.rename_applied()
