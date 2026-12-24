"""The trash place: presence, the rail icon, restore and empty operations.

The virtual trash is a place, not a listing mode: its icon on the rail must
know whether anything is in it, the header shows two actions while the active
tab is there, and every change — ours or another application's — has to be
reflected without blocking the UI. That is one responsibility with its own
lifetime, so it lives here instead of in :class:`volna.window.MainWindow`.

The probe runs on a worker thread and is coalesced: a running probe schedules
one more instead of piling up. Restore and empty jobs are queued one at a
time; the window keeps only the status bar, the operation book and the tabs,
and reports through :class:`TrashHost`.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")

from gi.repository import Gio, GLib, Gtk  # noqa: E402

from .core import ScanState  # noqa: E402
from .glyph import adapt_icon, icon_path  # noqa: E402
from .journal import Journal, Level  # noqa: E402
from .operations import OperationBook, OperationState  # noqa: E402
from .size import px  # noqa: E402
from .tab import DirectoryTab  # noqa: E402
from .trash import TRASH_URI, is_trash_location  # noqa: E402
from .trash.dialog import EmptyTrashDialog, RestoreDialog  # noqa: E402
from .trash.empty import EmptyResult, empty_summary  # noqa: E402
from .trash.restore import (  # noqa: E402
    RestoreOutcome,
    RestoreResult,
    RestoreTarget,
    original_path,
    restore_summary,
    restore_title,
)
from .views.item import ListingItem  # noqa: E402
from .widgets import label, vbox  # noqa: E402

_LOG = logging.getLogger("volna.trash")


class _Job(Enum):
    RESTORE = "restore"
    EMPTY = "empty"


@dataclass(frozen=True, slots=True)
class _RestoreRequest:
    """One queued restore: the operation row and the trash tab that asked."""

    operation_id: int
    targets: tuple[RestoreTarget, ...]
    source_tab: DirectoryTab | None


class TrashHost(Protocol):
    """What the trash needs from the window that owns it."""

    @property
    def closing(self) -> bool:
        """True once the window has started to close; no UI updates then."""
        ...

    def note(self, text: str) -> None:
        """Show a short status-bar note."""
        ...

    def update_status(self) -> None:
        """Refresh the status bar and the header actions."""
        ...

    def active_tab(self) -> DirectoryTab | None:
        """The tab the user is looking at."""
        ...

    def tabs(self) -> Sequence[DirectoryTab]:
        """Every open tab; emptying the trash reloads all of its views."""
        ...

    def open_trash(self) -> None:
        """Navigate the active tab to the virtual trash location."""
        ...


class TrashActions:
    """Watch the trash and run restore/empty operations, one at a time."""

    def __init__(
        self,
        host: TrashHost,
        *,
        parent: Gtk.Window,
        operations: OperationBook,
        journal: Journal,
        restorer: Callable[[Sequence[RestoreTarget]], Sequence[RestoreResult]],
        emptier: Callable[[str], Sequence[EmptyResult]],
        probe: Callable[[str], bool] | None,
        trash_uri: str = TRASH_URI,
    ) -> None:
        self._host = host
        self._operations = operations
        self._journal = journal
        self._restorer = restorer
        self._emptier = emptier
        self._probe = probe
        self._uri = trash_uri

        self._job: _Job | None = None
        self._has_items: bool | None = None
        self._icon_name = "trash"
        self._monitor: Gio.FileMonitor | None = None
        self._refresh_timeout: int | None = None
        self._probe_running = False
        self._probe_pending = False
        self._probe_generation = 0
        self._note: str | None = None
        self._restore_queue: deque[_RestoreRequest] = deque()

        # Widgets the window builds in its chrome and hands over: the header
        # actions, the rail button with its glyph, and the popover that opens
        # on a right click.
        self.restore_all_button: Gtk.Button | None = None
        self.empty_button: Gtk.Button | None = None
        self.rail_button: Gtk.Button | None = None
        self.icon: Gtk.Image | None = None
        self.menu: Gtk.Popover | None = None
        self._menu_empty: Gtk.Button | None = None

        self.restore_dialog = RestoreDialog(parent)
        self.empty_dialog = EmptyTrashDialog(parent)

    @property
    def uri(self) -> str:
        return self._uri

    @property
    def restoring(self) -> bool:
        return self._job is _Job.RESTORE

    @property
    def emptying(self) -> bool:
        return self._job is _Job.EMPTY

    @property
    def busy(self) -> bool:
        return self._job is not None

    def attach_actions(self, restore_all: Gtk.Button, empty: Gtk.Button) -> None:
        """Take the header's two trash actions once the window has built them."""
        self.restore_all_button = restore_all
        self.empty_button = empty
        restore_all.connect("clicked", lambda _button: self.restore_all())
        empty.connect("clicked", lambda _button: self.empty_all())

    def attach_rail(self, button: Gtk.Button, icon: Gtk.Image) -> None:
        """Take the rail button and its glyph, and build the right-click menu."""
        self.rail_button = button
        self.icon = icon
        self._sync_icon()

        popover = Gtk.Popover()
        popover.add_css_class("volna-menu")
        popover.set_has_arrow(False)
        popover.set_parent(button)

        items = vbox(px(2))
        items.add_css_class("volna-menu-box")
        items.append(self._menu_item(_("Открыть корзину"), self.open))
        self._menu_empty = self._menu_item(_("Очистить корзину"), self.confirm_empty)
        items.append(self._menu_empty)
        popover.set_child(items)
        self.menu = popover

        # A right click on «Корзина» is the place for the trash actions; the
        # left click stays the quick way to open the location.
        gesture = Gtk.GestureClick()
        gesture.set_button(3)
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect("pressed", self._on_right_click)
        button.add_controller(gesture)

    def start(self) -> None:
        """Install the trash monitor and read the initial presence."""
        self._install_monitor()
        self.refresh()

    def sync(self, tab: DirectoryTab | None) -> None:
        """Apply the trash state to the header actions and the rail icon."""
        trash = tab is not None and is_trash_location(tab.path)
        for button in (self.restore_all_button, self.empty_button):
            if button is not None:
                button.set_visible(trash)
        if self._menu_empty is not None:
            self._menu_empty.set_sensitive(self._job is None)
        if tab is None or not trash or self.restore_all_button is None:
            return

        ready = tab.model.state is ScanState.READY
        if ready:
            self._set_has_items(bool(tab.model.all_entries()))

        if self.empty_button is None:
            return

        enabled = self._job is None and ready and bool(tab.model.all_entries())
        self.restore_all_button.set_sensitive(enabled)
        self.empty_button.set_sensitive(enabled)

    def open(self) -> None:
        self._host.open_trash()

    def open_menu(self) -> None:
        if self.menu is not None and not self.menu.get_visible():
            self.menu.popup()

    def restore_all(self) -> None:
        """The editor-header action: every item in the trash, hidden included."""
        tab = self._host.active_tab()
        if tab is None or not is_trash_location(tab.path) or self._host.closing:
            return
        if tab.model.state is not ScanState.READY:
            return

        entries = tab.model.all_entries()
        if not entries:
            return

        targets = tuple(
            RestoreTarget(
                uri=entry.path,
                name=entry.name,
                origin=entry.origin,
                is_dir=entry.is_dir,
            )
            for entry in entries
        )
        hidden = len(entries) - len(tab.model.entries())
        self._confirm_restore(targets, hidden=hidden, bulk=True)

    def request_restore(self, items: Sequence[ListingItem]) -> None:
        """A tab's item context menu asks for a restore; confirm first."""
        if self._host.closing or not items:
            return

        targets = tuple(
            RestoreTarget(
                uri=item.path,
                name=item.name,
                origin=item.origin,
                is_dir=item.is_dir,
            )
            for item in items
        )
        self._confirm_restore(targets)

    def empty_all(self) -> None:
        """The header action: delete every trashed object permanently."""
        tab = self._host.active_tab()
        if tab is None or not is_trash_location(tab.path):
            return
        if self._job is not None:
            return
        if tab.model.state is not ScanState.READY:
            return
        if not tab.model.all_entries():
            return

        self.confirm_empty()

    def confirm_empty(self) -> None:
        if self._job is not None or self.empty_dialog.is_open:
            return

        tab = self._host.active_tab()
        if (
            tab is not None
            and is_trash_location(tab.path)
            and tab.model.state is ScanState.READY
            and not tab.model.all_entries()
        ):
            self._host.note(_("Корзина уже пуста"))
            return

        self.empty_dialog.open(on_confirm=self._start_empty)

    def refresh(self) -> None:
        """Re-read the trash presence on a worker thread."""
        if self._probe is None or self._host.closing:
            return

        self._probe_generation += 1
        generation = self._probe_generation
        if self._probe_running:
            # The running probe may have read the trash before the action that
            # asked for this refresh; start again when it finishes.
            self._probe_pending = True
            return

        self._probe_running = True
        threading.Thread(
            target=self._run_probe,
            args=(self._probe, generation),
            name="volna-trash-presence",
            daemon=True,
        ).start()

    def take_note(self) -> str | None:
        """The result of the last restore/empty, once."""
        note = self._note
        self._note = None
        return note

    def close(self) -> None:
        if self._refresh_timeout is not None:
            GLib.source_remove(self._refresh_timeout)
            self._refresh_timeout = None
        if self._monitor is not None:
            self._monitor.cancel()
            self._monitor = None

        self.restore_dialog.close()
        self.empty_dialog.close()

    # -- menu ----------------------------------------------------------

    def _menu_item(self, text: str, callback: Callable[[], None]) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("volna-menu-item")
        button.set_child(label(text, "volna-menu-label"))
        button.connect("clicked", lambda _button: self._activate_menu(callback))
        return button

    def _activate_menu(self, callback: Callable[[], None]) -> None:
        if self.menu is not None:
            self.menu.popdown()
        callback()

    def _on_right_click(
        self,
        gesture: Gtk.GestureClick,
        n_press: int,
        x: float,
        y: float,
    ) -> None:
        del n_press, x, y
        # Claim the press so the rail button does not also treat it as a click.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.open_menu()

    # -- presence ------------------------------------------------------

    def _install_monitor(self) -> None:
        """Watch ``trash:///`` so the rail icon follows external changes.

        The monitor only schedules the same cheap probe used at startup; the
        probe owns the state transition and the generation counter. If GVfs
        does not support monitoring, the icon still refreshes on startup and
        after our own operations.
        """
        if self._probe is None:
            return

        try:
            monitor = Gio.File.new_for_uri(self._uri).monitor_directory(
                Gio.FileMonitorFlags.NONE,
                None,
            )
        except GLib.Error as exc:
            _LOG.warning("cannot monitor the trash: %r", exc.message)
            self._journal.record(
                Level.WARNING,
                "app",
                _("Не удалось следить за корзиной"),
                exc.message,
            )
            return

        monitor.connect("changed", self._on_monitor_changed)
        self._monitor = monitor

    def _on_monitor_changed(self, *_args: object) -> None:
        if self._host.closing or self._refresh_timeout is not None:
            return
        self._refresh_timeout = GLib.timeout_add(250, self._refresh_from_monitor)

    def _refresh_from_monitor(self) -> bool:
        self._refresh_timeout = None
        if not self._host.closing:
            self.refresh()
        return False

    def _run_probe(self, probe: Callable[[str], bool], generation: int) -> None:
        try:
            has_items: bool | None = probe(self._uri)
        except Exception:  # noqa: BLE001 — the icon keeps its last known state
            _LOG.debug("trash presence check failed", exc_info=True)
            has_items = None

        GLib.idle_add(self._on_presence, has_items, generation)

    def _on_presence(self, has_items: bool | None, generation: int) -> bool:
        self._probe_running = False
        if (
            not self._host.closing
            and generation == self._probe_generation
            and has_items is not None
        ):
            # A ready trash tab is fresher than a probe started before it
            # opened.
            tab = self._host.active_tab()
            if not (
                tab is not None
                and is_trash_location(tab.path)
                and tab.model.state is ScanState.READY
            ):
                self._set_has_items(has_items)

        if self._probe_pending:
            self._probe_pending = False
            self.refresh()
        return False

    def _set_has_items(self, has_items: bool) -> None:
        if self._has_items is has_items:
            return

        self._has_items = has_items
        self._sync_icon()

    def _sync_icon(self) -> None:
        """Use the filled glyph when the trash has at least one object."""
        if self.icon is None:
            return

        name = "trash-full" if self._has_items is True else "trash"
        if name == self._icon_name:
            return

        self._icon_name = name
        self.icon.set_from_file(str(icon_path(name, px(20))))
        self.icon.set_pixel_size(px(20))
        adapt_icon(self.icon, name)

    # -- restore -------------------------------------------------------

    def _confirm_restore(
        self,
        targets: Sequence[RestoreTarget],
        *,
        hidden: int = 0,
        bulk: bool = False,
    ) -> None:
        if self._host.closing or not targets:
            return

        invalid = sum(1 for target in targets if original_path(target.origin) is None)

        if not bulk and len(targets) == 1:
            target = targets[0]
            origin = original_path(target.origin)
            self.restore_dialog.open_single(
                name=target.name,
                origin=str(origin) if origin is not None else None,
                is_dir=target.is_dir,
                on_confirm=lambda: self.start_restore(targets),
            )
            return

        if bulk:
            self.restore_dialog.open_all(
                count=len(targets),
                hidden=hidden,
                invalid=invalid,
                on_confirm=lambda: self.start_restore(targets),
            )
            return

        # A restore of a selection is not «Восстановить всё»: the dialog says
        # what it restores and how many.
        self.restore_dialog.open_set(
            count=len(targets),
            invalid=invalid,
            on_confirm=lambda: self.start_restore(targets),
        )

    def start_restore(self, targets: Sequence[RestoreTarget]) -> None:
        """Queue one restore; a second request waits its turn."""
        if self._host.closing or not targets:
            return

        queued = tuple(targets)
        operation = self._operations.add(
            "back",
            restore_title(queued),
            total=len(queued),
        )
        self._restore_queue.append(
            _RestoreRequest(operation.id, queued, self._host.active_tab())
        )
        self._pump_restore_queue()

    def _pump_restore_queue(self) -> None:
        if self._job is not None or self._host.closing or not self._restore_queue:
            return

        request = self._restore_queue.popleft()
        self._job = _Job.RESTORE
        self._operations.start(request.operation_id)
        self._host.update_status()
        threading.Thread(
            target=self._run_restore,
            args=(request,),
            name="volna-restore",
            daemon=True,
        ).start()

    def _run_restore(self, request: _RestoreRequest) -> None:
        """Restore one target at a time so the row's counter can move."""
        results: list[RestoreResult] = []
        for index, target in enumerate(request.targets, start=1):
            try:
                results.extend(self._restorer((target,)))
            except Exception as exc:  # noqa: BLE001 — one target, not the batch
                _LOG.exception("restore failed")
                results.append(RestoreResult(target, RestoreOutcome.FAILED, str(exc)))
            GLib.idle_add(self._on_progress, request.operation_id, index)

        GLib.idle_add(
            self._on_restore_done,
            request.operation_id,
            tuple(results),
            request.source_tab,
        )

    def _on_progress(self, operation_id: int, done: int) -> bool:
        if not self._host.closing:
            self._operations.progress(operation_id, done)
        return False

    def _on_restore_done(
        self,
        operation_id: int,
        results: Sequence[RestoreResult],
        source_tab: DirectoryTab | None,
    ) -> bool:
        if self._host.closing:
            return False

        self._job = None
        if source_tab is not None and is_trash_location(source_tab.path):
            source_tab.reload()

        failures = [result for result in results if not result.restored]
        if not failures:
            level = Level.INFO
        elif len(failures) < len(results):
            level = Level.WARNING
        else:
            level = Level.ERROR
        detail = ""
        if len(results) == 1 and failures:
            detail = failures[0].error or ""
        note = restore_summary(results)
        self._journal.record(level, "trash", note, detail)
        if len(results) > 1:
            for result in failures:
                self._journal.record(
                    Level.ERROR,
                    "trash",
                    _("Не удалось восстановить: %(name)s")
                    % {"name": result.target.name},
                    result.error or "",
                )

        self._finish_restore(operation_id, results, note)
        self._note = note
        self._pump_restore_queue()
        self._host.update_status()
        self.refresh()
        return False

    def _finish_restore(
        self,
        operation_id: int,
        results: Sequence[RestoreResult],
        note: str,
    ) -> None:
        failures = [result for result in results if not result.restored]
        if not results:
            state = OperationState.FAILED
            status = _("Не удалось")
        elif not failures:
            state = OperationState.DONE
            status = _("Готово")
        elif len(failures) < len(results):
            state = OperationState.PARTIAL
            status = _("Частично")
        else:
            state = OperationState.FAILED
            status = _("Не удалось")

        detail = note
        reasons = "\n".join(result.error or "" for result in failures if result.error)
        if reasons:
            detail = f"{detail}\n{reasons}"
        self._operations.finish(operation_id, state, status=status, detail=detail)

    # -- empty ---------------------------------------------------------

    def _start_empty(self) -> None:
        if self._job is not None or self._host.closing:
            return

        operation = self._operations.add("trash", _("Очистка корзины"), total=1)
        self._job = _Job.EMPTY
        self._operations.start(operation.id)
        self._host.update_status()
        threading.Thread(
            target=self._run_empty,
            args=(operation.id,),
            name="volna-empty-trash",
            daemon=True,
        ).start()

    def _run_empty(self, operation_id: int) -> None:
        results: tuple[EmptyResult, ...] | None
        failure = ""
        try:
            results = tuple(self._emptier(self._uri))
        except Exception as exc:  # noqa: BLE001 — surfaced as a status note
            _LOG.exception("empty trash failed")
            note = _("Не удалось очистить корзину")
            results = None
            failure = str(exc)
        else:
            for result in results:
                if result.removed:
                    continue
                _LOG.warning(
                    "empty trash %r failed: %r",
                    result.target.name,
                    result.error,
                )
            note = empty_summary(results)

        GLib.idle_add(self._on_empty_done, operation_id, note, results, failure)

    def _on_empty_done(
        self,
        operation_id: int,
        note: str,
        results: Sequence[EmptyResult] | None,
        failure: str = "",
    ) -> bool:
        if self._host.closing:
            return False

        self._job = None
        for tab in self._host.tabs():
            if is_trash_location(tab.path):
                tab.reload()

        if results is None:
            self._journal.record(Level.ERROR, "trash", note, failure)
        else:
            failures = [result for result in results if not result.removed]
            if not failures:
                level = Level.INFO
            elif len(failures) < len(results):
                level = Level.WARNING
            else:
                level = Level.ERROR
            detail = ""
            if len(results) == 1 and failures:
                detail = failures[0].error or ""
            self._journal.record(level, "trash", note, detail)
            if len(results) > 1:
                for result in failures:
                    self._journal.record(
                        Level.ERROR,
                        "trash",
                        _("Не удалось удалить: %(name)s")
                        % {"name": result.target.name},
                        result.error or "",
                    )

        self._finish_empty(operation_id, note, results, failure)
        self._note = note
        self._pump_restore_queue()
        self._host.update_status()
        self.refresh()
        return False

    def _finish_empty(
        self,
        operation_id: int,
        note: str,
        results: Sequence[EmptyResult] | None,
        failure: str,
    ) -> None:
        if results is None:
            self._operations.finish(
                operation_id,
                OperationState.FAILED,
                status=_("Не удалось"),
                detail=failure or note,
            )
            return

        failures = [result for result in results if not result.removed]
        if not failures:
            state = OperationState.DONE
            status = _("Готово")
        elif len(failures) < len(results):
            state = OperationState.PARTIAL
            status = _("Частично")
        else:
            state = OperationState.FAILED
            status = _("Не удалось")

        detail = note
        reasons = "\n".join(result.error or "" for result in failures if result.error)
        if reasons:
            detail = f"{detail}\n{reasons}"
        self._operations.finish(operation_id, state, status=status, detail=detail)
