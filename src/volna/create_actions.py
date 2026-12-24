"""Creating a new empty file or directory from the active listing.

The dialog collects the name; this module owns the filesystem call, the status
note and journal record, and telling every tab of that directory about the
new entry without a rescan. The window owns the tabs through
:class:`CreateHost`.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import partial
from pathlib import Path
from typing import Protocol

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .files.create import CreateKind, create_entry  # noqa: E402
from .files.create_dialog import CreateDialog  # noqa: E402
from .journal import Journal, Level  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .text import one_line  # noqa: E402
from .trash import is_trash_location  # noqa: E402


class CreateHost(Protocol):
    """What listing creation needs from the window that owns it."""

    @property
    def closing(self) -> bool:
        """True once the window has started to close; no UI updates then."""
        ...

    def note(self, text: str) -> None:
        """Show a short status-bar note."""
        ...

    def active_tab(self) -> DirectoryTab | None:
        """The tab the user is looking at; its directory bounds the request."""
        ...

    def tabs(self) -> Sequence[DirectoryTab]:
        """Every open tab; a new entry appears in each tab of its directory."""
        ...


class CreateActions:
    """Ask for a name and create one empty file or directory."""

    def __init__(
        self,
        host: CreateHost,
        *,
        parent: Gtk.Window,
        journal: Journal,
    ) -> None:
        self._host = host
        self._journal = journal
        self.dialog = CreateDialog(parent)

    def request(self, path: Path, is_dir: bool) -> None:
        """A tab's empty-area menu asks to create something in ``path``."""
        if self._host.closing or is_trash_location(path):
            return
        tab = self._host.active_tab()
        if tab is None or tab.path != path:
            return

        kind = CreateKind.DIRECTORY if is_dir else CreateKind.FILE
        self.dialog.open(kind, partial(self._create, path, kind))

    def open_active(self, *, directory: bool) -> None:
        """The main menu's actions: create in the active tab's directory."""
        tab = self._host.active_tab()
        if tab is None or is_trash_location(tab.path):
            return
        self.request(tab.path, directory)

    def _create(self, directory: Path, kind: CreateKind, name: str) -> str | None:
        if self._host.closing:
            return _("The window is closing")

        tab = self._host.active_tab()
        if tab is None or tab.path != directory or is_trash_location(directory):
            # The modal dialog cannot normally see navigation behind it, but a
            # stale request must not create in a directory the user left.
            return _("The directory is no longer available")

        result = create_entry(directory, name, kind)
        if not result.created:
            error = result.error or _("Failed to create")
            self._journal.record(
                Level.WARNING,
                "files",
                _("Failed to create: %(name)s") % {"name": one_line(name)},
                error,
            )
            return error

        if kind is CreateKind.FILE:
            note = _("File created: %(name)s") % {"name": one_line(name)}
        else:
            note = _("Folder created: %(name)s") % {"name": one_line(name)}

        for tab in self._host.tabs():
            if tab.path == directory:
                tab.note_created(result.target.path)

        self._journal.record(Level.INFO, "files", note)
        self._host.note(note)
        return None

    def close(self) -> None:
        """Drop the dialog with the window."""
        self.dialog.destroy()
