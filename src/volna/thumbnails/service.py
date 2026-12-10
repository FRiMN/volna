"""Generate previews off the main thread and hand them to the views.

The contract with a view is deliberately simple and cheap:

* :meth:`Thumbnailer.lookup` answers from a warm cache in a fraction of a
  millisecond and is safe to call in a bind;
* :meth:`Thumbnailer.request` queues generation for a miss and calls back once,
  on the main loop, with a texture;
* a :class:`Ticket` can be cancelled by whoever asked. A recycled row cancels
  the ticket it no longer needs, so scrolling does not leave a queue of work
  for tiles that are already showing something else (R-REBIND);
* folder previews are a second, lower-priority queue. A folder job starts only
  while the media queue is idle, so composing a parent listing never delays the
  files the user is actually looking at (design/decisions/view/folder-thumbnails.md).

Failure is a missing preview, never an exception: a broken file, an absent
video generator, an unwritable cache directory and a full queue all end with
the glyph still on screen (R-DEGRADE). Failures are remembered per file and
size for the session so a directory of broken media does not keep re-decoding
itself on every scroll.

Every failed generation also reaches the journal (R-LOGS): a user who sees a
file without a preview can read the reason instead of guessing. One record per
file and modification time, and a session cap, so one directory of broken files
cannot bury the feed; the technical detail stays in the record and in the log.
"""

from __future__ import annotations

import contextlib
import logging
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GdkPixbuf, GLib  # noqa: E402

from ..journal import Journal, Level  # noqa: E402
from .cache import (  # noqa: E402
    CachedThumbnail,
    ThumbnailCache,
    ThumbnailSize,
    thumbnail_uri,
)
from .compose import compose_folder, fit  # noqa: E402
from .folders import FOLDER_TILES, scan_folder  # noqa: E402
from .media import MediaKind, media_kind  # noqa: E402

_LOG = logging.getLogger("volna.thumbnails")

VIDEO_GENERATOR = "ffmpegthumbnailer"

# A preview of a 90-megapixel panorama is not worth a 360 MB decoded pixbuf on
# a file manager's worker; the glyph stays instead.
MAX_IMAGE_PIXELS = 80_000_000

_READ_CHUNK = 1 << 16
_FAILURE_LIMIT = 4096
# «Превью» in the journal: the source key stays ASCII, the panel translates it.
_JOURNAL_SOURCE = "preview"
# Requests the job queue cannot take right now wait here instead of dying: a
# tile that already shows its glyph does not ask again, so a dropped request
# would stay a glyph for the rest of the session.
_BACKLOG_LIMIT = 2048
# A directory of unsupported files must not bury the feed; past this many
# records the journal gets one notice and the log keeps the rest.
_REPORT_LIMIT = 50
# Composed squares (a preview fitted into the slot) by (cache file, mtime,
# device px): the same 128 px thumbnail is asked for again on every bind, and
# composing it anew would cost a scale and a composite per row.
_SQUARE_LIMIT = 128
# One folder should not keep a folder worker busy for four full JPEG decodes:
# after this budget the collage uses what is ready and stays memory-only.
_FOLDER_BUDGET = 1.0
# Marking a parent stale is cheap; the cap only stops child generations from
# growing the set without bound over a long session.
_STALE_LIMIT = 4096
# Our folder composites carry their own format version. A cache entry written
# by an older volna build (Software=volna, no version) is not trusted: changing
# the collage layout must not leave every folder on the old picture forever.
_FOLDER_VERSION_TAG = "Thumb::Volna::FolderVersion"
_FOLDER_VERSION = "3"
_SOFTWARE_TAG = "Software"
_SOFTWARE = "volna"


class FailureReason(StrEnum):
    """Why a preview was not produced, in the journal's user-facing terms."""

    UNRECOGNIZED = "unrecognized"
    UNREADABLE = "unreadable"
    TOO_LARGE = "too_large"
    NOT_MEDIA = "not_media"
    VIDEO_GENERATOR_MISSING = "video_generator_missing"
    VIDEO_FAILED = "video_failed"
    VIDEO_TIMEOUT = "video_timeout"
    CACHE_UNWRITABLE = "cache_unwritable"
    DIRECTORY_UNREADABLE = "directory_unreadable"


_REASON_TEXT: dict[FailureReason, str] = {
    FailureReason.UNRECOGNIZED: "формат не распознан или для него нет декодера",
    FailureReason.UNREADABLE: "файл повреждён или не читается",
    FailureReason.TOO_LARGE: "изображение слишком большое для превью",
    FailureReason.NOT_MEDIA: "тип файла не считается медиа",
    FailureReason.VIDEO_GENERATOR_MISSING: "не установлен ffmpegthumbnailer",
    FailureReason.VIDEO_FAILED: "ffmpegthumbnailer не смог открыть файл",
    FailureReason.VIDEO_TIMEOUT: "ffmpegthumbnailer не уложился в таймаут",
    FailureReason.CACHE_UNWRITABLE: "не удалось записать превью в общий кэш",
    FailureReason.DIRECTORY_UNREADABLE: "папка не читается или недоступна",
}


@dataclass(frozen=True, slots=True)
class FolderPreview:
    """A folder's composite and the child textures it was composed from.

    The composite is what «Свои иконки» paints and what the shared cache
    stores. The cards let the view draw the same collage over the desktop
    theme's folder icon instead of baking that combination into a texture
    (design/decisions/view/folder-preview-over-theme.md).
    """

    texture: Gdk.Texture
    cards: tuple[Gdk.Texture, ...]


@dataclass(frozen=True, slots=True)
class _Rendered:
    """One job's result, with the child images a folder collage was made of."""

    pixbuf: GdkPixbuf.Pixbuf | None
    reason: FailureReason | None = None
    report: bool = False
    cards: tuple[GdkPixbuf.Pixbuf, ...] = ()


@dataclass(frozen=True, slots=True)
class _Job:
    path: str
    mtime: float
    size: ThumbnailSize
    device_px: int
    folder: bool = False


@dataclass(slots=True)
class Ticket:
    """One caller's request; cancelling it suppresses the callback."""

    path: str
    size: ThumbnailSize
    device_px: int
    callback: Callable[[Gdk.Texture], None]
    cancelled: bool = False


class Thumbnailer:
    """Cache lookups on the caller's thread, generation on worker threads."""

    def __init__(
        self,
        cache: ThumbnailCache,
        *,
        workers: int = 2,
        # Deep enough that a fast scroll through a large directory does not
        # drop visible tiles: a dropped request only comes back on the next
        # bind, so the tile would sit on its glyph.
        queue_limit: int = 256,
        backlog_limit: int = _BACKLOG_LIMIT,
        video_timeout: float = 10.0,
        journal: Journal | None = None,
    ) -> None:
        self._cache = cache
        # The cache's own files are shown as they are; see ``_inside_cache``.
        self._cache_prefix = (
            None if cache.root is None else os.path.normpath(str(cache.root))
        )
        # Optional so tests and a headless build need no journal; the app hands
        # its own over in ``main.py``.
        self._journal = journal
        self._worker_count = max(1, workers)
        self._queue_limit = max(1, queue_limit)
        self._video_timeout = video_timeout
        self._video_generator = shutil.which(VIDEO_GENERATOR)
        if self._video_generator is None:
            _LOG.info("%s is not installed: videos get no previews", VIDEO_GENERATOR)

        self._jobs: queue.Queue[_Job | None] = queue.Queue(maxsize=self._queue_limit)
        self._backlog: deque[_Job] = deque()
        self._backlog_limit = max(1, backlog_limit)
        # Folder jobs live in their own queue so they never occupy a media
        # worker. The folder worker waits until the media queue is idle.
        self._folder_jobs: queue.Queue[_Job | None] = queue.Queue(
            maxsize=self._queue_limit
        )
        self._folder_backlog: deque[_Job] = deque()
        self._folder_backlog_limit = max(1, backlog_limit)
        # Requests by (path, size): two views asking for the same file share
        # one generation, and each keeps its own callback.
        self._pending: dict[tuple[str, ThumbnailSize, int], list[Ticket]] = {}
        # Viewers of the folder's child textures draw the collage over the
        # theme's folder icon themselves; their tickets wait beside the
        # composite ones, on the same job.
        self._pending_faces: dict[tuple[str, ThumbnailSize, int], list[Ticket]] = {}
        self._failures: dict[tuple[str, ThumbnailSize], int] = {}
        self._squares: OrderedDict[tuple[str, float, int], Gdk.Texture] = OrderedDict()
        self._folder_squares: OrderedDict[tuple[str, float, int], Gdk.Texture] = (
            OrderedDict()
        )
        self._folder_faces: OrderedDict[tuple[str, float, int], FolderPreview] = (
            OrderedDict()
        )
        # Cache files shown as their own previews are keyed separately: the
        # same path is also a cache *entry* for some other file, and the two
        # meanings must not share a memo slot.
        self._own: OrderedDict[tuple[str, float, int], Gdk.Texture] = OrderedDict()
        self._corrupt: set[Path] = set()
        self._reported: set[tuple[str, int]] = set()
        self._report_capped = False
        self._cache_reported = False
        self._queue_reported = False
        self._threads: list[threading.Thread] = []
        self._folder_thread: threading.Thread | None = None
        # A media job currently inside a worker; the folder worker waits for
        # this to reach zero and for the media queue to empty.
        self._media_active = 0
        self._video_lock = threading.Lock()
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        # A child preview that just appeared makes a parent's collage stale.
        # The set is cleared for a folder when a recomposition finishes; the
        # epoch tells that composition whether a child changed under it.
        self._stale_folders: set[str] = set()
        self._folder_epochs: dict[str, int] = {}
        self._closed = False

    # -- caller side ---------------------------------------------------------

    def lookup(self, path: str, mtime: float, device_px: int) -> Gdk.Texture | None:
        """A ready preview of exactly ``device_px`` square, or ``None``.

        A file inside the cache is its own preview: it already is a small
        picture, so it is decoded and fitted into the square, and nothing is
        generated or written (see :meth:`_inside_cache`).

        Square on purpose: the view draws it with ``Gtk.Image``, which measures
        at its pixel size whatever the texture is, and the preview fits inside
        the square without touching the layout around it.
        """
        if self._inside_cache(path):
            return self._own_preview(path, mtime, device_px)

        found = self._cache.lookup(path, mtime, self._cache.size_for(device_px))
        if found is None:
            return None

        key = (str(found.path), mtime, device_px)
        ready = self._squares.get(key)
        if ready is not None:
            self._squares.move_to_end(key)
            return ready

        pixbuf = self._decode(found)
        if pixbuf is None:
            return None

        ready = Gdk.Texture.new_for_pixbuf(_square(pixbuf, device_px))
        self._remember_square(key, ready)
        return ready

    def lookup_folder(
        self, path: str, mtime: float, device_px: int
    ) -> Gdk.Texture | None:
        """A ready folder collage of exactly ``device_px`` square, or ``None``.

        The memory memo is checked first, then the shared cache. A folder that
        a child preview has just invalidated is never answered from either: the
        next bind must recompose it (see :meth:`_invalidate_folder`).
        """
        if self._inside_cache(path):
            return None

        with self._lock:
            if path in self._stale_folders:
                return None

        key = (path, mtime, device_px)
        ready = self._folder_squares.get(key)
        if ready is not None:
            self._folder_squares.move_to_end(key)
            return ready

        found = self._cache.lookup(path, mtime, self._cache.size_for(device_px))
        if found is None or not self._folder_is_current(found):
            return None

        pixbuf = self._decode(found)
        if pixbuf is None:
            return None

        ready = Gdk.Texture.new_for_pixbuf(_square(pixbuf, device_px))
        self._remember(self._folder_squares, key, ready)
        return ready

    def lookup_folder_face(
        self, path: str, mtime: float, device_px: int
    ) -> FolderPreview | None:
        """A ready folder face from this session, or ``None``.

        The shared cache holds only the composite: it cannot say which cards
        were used, so a face is never served from disk. The first bind asks
        for the job, and its cards are remembered from then on.
        """
        if self._inside_cache(path):
            return None

        with self._lock:
            if path in self._stale_folders:
                return None

        found = self._folder_faces.get((path, mtime, device_px))
        if found is not None:
            self._folder_faces.move_to_end((path, mtime, device_px))
        return found

    @staticmethod
    def _folder_is_current(found: CachedThumbnail) -> bool:
        """Only our own, current-version folder collage is trusted.

        A foreign folder thumbnail encodes another application's layout, and
        an older volna one encodes ours before the version key. Neither is
        served: the folder is recomposed and the cache entry replaced.
        """
        tags = found.tags
        return (
            tags.get(_SOFTWARE_TAG) == _SOFTWARE
            and tags.get(_FOLDER_VERSION_TAG) == _FOLDER_VERSION
        )

    def _cached_child(
        self, path: str, mtime: float, size: ThumbnailSize
    ) -> GdkPixbuf.Pixbuf | None:
        """A child's ready thumbnail, decoded; no generation is implied."""
        found = self._cache.lookup(path, mtime, size)
        if found is None:
            return None

        return self._decode(found)

    def _own_preview(
        self, path: str, mtime: float, device_px: int
    ) -> Gdk.Texture | None:
        """The cache's own file, drawn as it is: nothing to generate or store."""
        key = (path, mtime, device_px)
        ready = self._own.get(key)
        if ready is not None:
            self._own.move_to_end(key)
            return ready

        # The same pixel budget as for media: the cache is written by other
        # applications, and a bogus IHDR must not become a huge allocation.
        try:
            info = GdkPixbuf.Pixbuf.get_file_info(path)
        except GLib.Error:
            return None
        if info is None:
            return None

        image_format, width, height = info
        if image_format is None or width * height > MAX_IMAGE_PIXELS:
            _LOG.debug("cache file is not a usable preview: %s", path)
            return None

        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
        except GLib.Error:
            # A half-written foreign entry is not an error worth the journal:
            # the glyph stays, and the next bind tries again.
            _LOG.debug("cannot read a cache file as its own preview: %s", path)
            return None

        ready = Gdk.Texture.new_for_pixbuf(_square(pixbuf, device_px))
        self._remember(self._own, key, ready)
        return ready

    def request(
        self,
        path: str,
        mtime: float,
        device_px: int,
        callback: Callable[[Gdk.Texture], None],
    ) -> Ticket:
        """Queue a preview generation; ``callback`` runs once, on the main loop."""
        ticket = Ticket(
            path=path,
            size=self._cache.size_for(device_px),
            device_px=device_px,
            callback=callback,
        )
        if self._closed or self._inside_cache(path):
            ticket.cancelled = True
            return ticket

        key = (path, ticket.size, device_px)
        with self._lock:
            if self._failures.get((path, ticket.size)) == int(mtime):
                ticket.cancelled = True
                return ticket

            waiting = self._pending.get(key)
            if waiting is not None:
                waiting.append(ticket)
                return ticket

            self._pending[key] = [ticket]

        self._start_workers()
        job = _Job(path=path, mtime=mtime, size=ticket.size, device_px=device_px)
        try:
            self._jobs.put_nowait(job)
        except queue.Full:
            if self._defer(job, key):
                ticket.cancelled = True

        return ticket

    def request_folder(
        self,
        path: str,
        mtime: float,
        device_px: int,
        callback: Callable[[Gdk.Texture], None],
    ) -> Ticket:
        """Queue a folder collage; it starts only while the media queue is idle."""
        ticket = Ticket(
            path=path,
            size=self._cache.size_for(device_px),
            device_px=device_px,
            callback=callback,
        )
        if self._closed or self._inside_cache(path):
            ticket.cancelled = True
            return ticket

        key = (path, ticket.size, device_px)
        with self._lock:
            if self._failures.get((path, ticket.size)) == int(mtime):
                ticket.cancelled = True
                return ticket

            waiting = self._pending.get(key)
            if waiting is not None:
                waiting.append(ticket)
                return ticket

            self._pending[key] = [ticket]

        self._start_workers()
        job = _Job(
            path=path,
            mtime=mtime,
            size=ticket.size,
            device_px=device_px,
            folder=True,
        )
        try:
            self._folder_jobs.put_nowait(job)
        except queue.Full:
            if self._defer_folder(job, key):
                ticket.cancelled = True

        return ticket

    def request_folder_face(
        self,
        path: str,
        mtime: float,
        device_px: int,
        callback: Callable[[FolderPreview], None],
    ) -> Ticket:
        """Queue a folder job whose result carries the child textures too.

        The same job serves «Свои иконки» (composite) and the theme-folder face
        (cards): one scan, one set of child previews, two consumers.
        """
        ticket = Ticket(
            path=path,
            size=self._cache.size_for(device_px),
            device_px=device_px,
            callback=callback,
        )
        if self._closed or self._inside_cache(path):
            ticket.cancelled = True
            return ticket

        key = (path, ticket.size, device_px)
        with self._lock:
            if self._failures.get((path, ticket.size)) == int(mtime):
                ticket.cancelled = True
                return ticket

            waiting = self._pending_faces.get(key)
            if waiting is not None:
                waiting.append(ticket)
                return ticket

            self._pending_faces[key] = [ticket]

            # A composite ticket for the same folder already queued the job.
            if self._pending.get(key):
                return ticket

        self._start_workers()
        job = _Job(
            path=path,
            mtime=mtime,
            size=ticket.size,
            device_px=device_px,
            folder=True,
        )
        try:
            self._folder_jobs.put_nowait(job)
        except queue.Full:
            if self._defer_folder(job, key):
                ticket.cancelled = True

        return ticket

    def _defer(self, job: _Job, key: tuple[str, ThumbnailSize, int]) -> bool:
        """Hold a job the queue cannot take; ``True`` when it is dropped.

        Dropping is the last resort: the backlog keeps the request alive until a
        worker frees a slot, so a preview still arrives without a rebind.
        """
        return self._defer_job(job, key, self._backlog, self._backlog_limit)

    def _defer_folder(self, job: _Job, key: tuple[str, ThumbnailSize, int]) -> bool:
        return self._defer_job(
            job, key, self._folder_backlog, self._folder_backlog_limit
        )

    def _defer_job(
        self,
        job: _Job,
        key: tuple[str, ThumbnailSize, int],
        backlog: deque[_Job],
        limit: int,
    ) -> bool:
        with self._lock:
            if len(backlog) >= limit:
                self._pending.pop(key, None)
                dropped = True
            else:
                # Newest first: that is where the user is looking right now,
                # and stale entries are skipped when their ticket is gone.
                backlog.appendleft(job)
                dropped = False

        if dropped:
            _LOG.debug("preview backlog is full, dropping %s", job.path)
            self._report_queue()
        else:
            _LOG.debug("preview deferred: %s", job.path)

        return dropped

    def _admit_backlog(self) -> None:
        """Move one still-wanted deferred job into the queue once it has room."""
        self._admit_one(self._jobs, self._backlog)

    def _admit_folder_backlog(self) -> None:
        self._admit_one(self._folder_jobs, self._folder_backlog)

    def _admit_one(self, jobs: queue.Queue[_Job | None], backlog: deque[_Job]) -> None:
        while True:
            with self._lock:
                if not backlog:
                    return

                job = backlog.popleft()
                key = (job.path, job.size, job.device_px)
                waiting = self._pending.get(key)
                if not waiting or all(ticket.cancelled for ticket in waiting):
                    self._pending.pop(key, None)
                    continue

            try:
                jobs.put_nowait(job)
                return
            except queue.Full:
                with self._lock:
                    backlog.appendleft(job)
                return

    def _inside_cache(self, path: str) -> bool:
        """Whether ``path`` is one of the shared cache's own files.

        Such a file is already a small picture, so it is its own preview: the
        caller decodes it instead of looking anything up. Generating a preview
        for it would write a thumbnail of a thumbnail into the same directory,
        and every later scan of that directory would find a new file to
        thumbnail: opening it once doubles the cache, twice triples it.

        The comparison is normalised text, so a cache reached through a symlink
        is not recognised — the old behaviour, not a crash.
        """
        prefix = self._cache_prefix
        if prefix is None:
            return False

        candidate = os.path.normpath(path)
        return candidate == prefix or candidate.startswith(prefix + os.sep)

    def cancel(self, ticket: Ticket) -> None:
        """Drop the callback of a request nobody needs any more."""
        ticket.cancelled = True
        key = (ticket.path, ticket.size, ticket.device_px)
        with self._lock:
            waiting = self._pending.get(key)
            if waiting is None:
                return
            if all(entry.cancelled for entry in waiting):
                self._pending.pop(key, None)

    def close(self) -> None:
        """Stop the workers; pending callbacks are suppressed."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            threads = self._threads
            folder_thread = self._folder_thread
            self._threads = []
            self._folder_thread = None
            for group in self._pending.values():
                for ticket in group:
                    ticket.cancelled = True
            self._pending.clear()
            self._backlog.clear()
            self._folder_backlog.clear()
            self._idle.notify_all()

        for _thread in threads:
            try:
                self._jobs.put_nowait(None)
            except queue.Full:
                break

        if folder_thread is not None:
            with contextlib.suppress(queue.Full):
                self._folder_jobs.put_nowait(None)

        for thread in [*threads, *([folder_thread] if folder_thread else [])]:
            thread.join(timeout=0.5)

    # -- worker side ---------------------------------------------------------

    def _start_workers(self) -> None:
        with self._lock:
            if self._threads or self._closed:
                return

            for index in range(self._worker_count):
                self._threads.append(
                    threading.Thread(
                        target=self._work,
                        name=f"volna-thumb-{index}",
                        daemon=True,
                    )
                )

            self._folder_thread = threading.Thread(
                target=self._folder_work,
                name="volna-thumb-folder",
                daemon=True,
            )

        threads = [*self._threads]
        if self._folder_thread is not None:
            threads.append(self._folder_thread)

        for thread in threads:
            thread.start()

    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None or self._closed:
                return

            # The slot this job just freed belongs to the oldest deferred
            # request, not to whatever arrives next.
            self._admit_backlog()

            key = (job.path, job.size, job.device_px)
            with self._lock:
                self._media_active += 1
                waiting = self._pending.get(key)
                if not waiting or all(ticket.cancelled for ticket in waiting):
                    self._pending.pop(key, None)
                    self._media_active -= 1
                    self._idle.notify_all()
                    continue

            try:
                rendered = self._guarded_render(job)
                if rendered.pixbuf is None:
                    self._remember_failure(job)
                    if rendered.report:
                        self._report_failure(job, rendered.reason)
                else:
                    # A child preview has just appeared; the parent collage is
                    # no longer current, in this session at least.
                    self._invalidate_folder(os.path.dirname(job.path))

                GLib.idle_add(
                    self._deliver,
                    key,
                    rendered.pixbuf,
                    rendered.cards,
                    job.device_px,
                    job.mtime,
                    job.folder,
                )
            finally:
                with self._lock:
                    self._media_active = max(0, self._media_active - 1)
                    self._idle.notify_all()

    def _folder_work(self) -> None:
        while True:
            job = self._folder_jobs.get()
            if job is None or self._closed:
                return

            self._admit_folder_backlog()
            if not self._wait_for_media_idle():
                return

            key = (job.path, job.size, job.device_px)
            with self._lock:
                if not self._has_live_tickets(key):
                    self._pending.pop(key, None)
                    self._pending_faces.pop(key, None)
                    continue

            rendered = self._guarded_render(job)
            if rendered.pixbuf is None:
                self._remember_failure(job)
                if rendered.report:
                    self._report_failure(job, rendered.reason)

            GLib.idle_add(
                self._deliver,
                key,
                rendered.pixbuf,
                rendered.cards,
                job.device_px,
                job.mtime,
                job.folder,
            )

    def _wait_for_media_idle(self) -> bool:
        """Wait until no media job is queued or running.

        The folder worker is the only consumer of the folder queue; media
        workers never read it. Waiting here is what makes folder previews come
        after file previews instead of competing with them.
        """
        self._admit_backlog()
        with self._idle:
            while not self._closed and (self._media_active or not self._jobs.empty()):
                self._idle.wait(timeout=0.5)

            return not self._closed

    def _guarded_render(self, job: _Job) -> _Rendered:
        """Keep a worker alive when an unexpected renderer bug escapes.

        Common failures are already turned into reasons inside ``_render``;
        this is the backstop for a new code path (the folder composer) so one
        bad preview cannot reduce the file preview pool.
        """
        try:
            return self._render_job(job)
        except Exception:
            _LOG.exception("preview generation failed for %s", job.path)
            return _Rendered(None, FailureReason.UNREADABLE, True)

    def _render_job(self, job: _Job) -> _Rendered:
        """Render one job and say whether a failure is worth the journal.

        A folder with no media is a perfectly ordinary folder: its missing
        preview is not a failure, so it must not bury the feed.
        """
        if job.folder:
            return self._render_folder(job)

        pixbuf, reason = self._render(job)
        return _Rendered(pixbuf, reason, True)

    def _render(
        self, job: _Job
    ) -> tuple[GdkPixbuf.Pixbuf | None, FailureReason | None]:
        kind = media_kind(job.path)
        if kind is None:
            return None, FailureReason.NOT_MEDIA

        # A FIFO or a device node with an image extension would block a worker
        # in open(); only regular files carry decodable content.
        if not os.path.isfile(job.path):
            return None, FailureReason.UNREADABLE

        try:
            if kind is MediaKind.IMAGE:
                pixbuf, reason = self._render_image(job.path, job.size.pixels)
            else:
                pixbuf, reason = self._render_video(job.path, job.size.pixels)
        except (GLib.Error, OSError, ValueError):
            _LOG.debug("cannot render a preview for %s", job.path, exc_info=True)
            return None, FailureReason.UNREADABLE

        if pixbuf is None:
            return None, reason or FailureReason.UNREADABLE

        self._remember_thumbnail(job, pixbuf)
        return pixbuf, None

    def _render_folder(self, job: _Job) -> _Rendered:
        """Compose a folder collage from the newest children.

        The cache is asked first for every child; only images are generated,
        because one folder must not start several video decoders. The folder
        job is sequential: the media queue is idle by the time it starts, and
        four decodes can still be long, so a wall-clock budget cuts the work
        short and the collage uses what is ready.
        """
        # The text check catches the usual path; the real path catches a
        # symlink into the shared cache. Generating a preview of a cache
        # directory would thumbnail thumbnails and grow the cache by opening
        # it (R-SHARED-STORE).
        if self._inside_cache(job.path) or self._inside_cache(
            os.path.realpath(job.path)
        ):
            return _Rendered(None)

        with self._lock:
            # Drop the old texture: a bind during recomposition must not be
            # served it. Keep the stale marker until the new collage exists;
            # if the scan fails, the glyph must stay instead of an old shared
            # entry becoming visible again.
            epoch = self._folder_epochs.get(job.path, 0)
            for texture_key in [
                key for key in self._folder_squares if key[0] == job.path
            ]:
                del self._folder_squares[texture_key]
            for face_key in [key for key in self._folder_faces if key[0] == job.path]:
                del self._folder_faces[face_key]

        try:
            scan = scan_folder(job.path)
        except OSError as error:
            _LOG.debug("cannot read a folder for a preview: %s (%s)", job.path, error)
            return _Rendered(None, FailureReason.DIRECTORY_UNREADABLE, True)

        if not scan.children:
            return _Rendered(None)

        deadline = time.monotonic() + _FOLDER_BUDGET
        images: list[GdkPixbuf.Pixbuf] = []

        for child in scan.children:
            if time.monotonic() >= deadline:
                break

            pixbuf = self._cached_child(child.path, child.mtime, job.size)
            if pixbuf is None and child.kind is MediaKind.IMAGE:
                with self._lock:
                    known = self._failures.get((child.path, job.size)) == int(
                        child.mtime
                    )
                if known:
                    continue

                child_job = _Job(
                    path=child.path,
                    mtime=child.mtime,
                    size=job.size,
                    device_px=job.device_px,
                )
                pixbuf, reason = self._render(child_job)
                if pixbuf is None:
                    self._remember_failure(child_job)
                    self._report_failure(child_job, reason)

            if pixbuf is not None:
                images.append(pixbuf)

        if not images:
            return _Rendered(None)

        try:
            composite = compose_folder(images, job.size.pixels)
        except (GLib.Error, OSError, ValueError):
            _LOG.warning(
                "cannot compose a folder preview for %s", job.path, exc_info=True
            )
            return _Rendered(None)

        if composite is None:
            return _Rendered(None)

        # Only a collage that covers every child we found (or the 4-tile cap)
        # goes into the shared cache. A partial one would freeze at one image
        # until the directory itself changed; it stays in this session's memory.
        full = len(images) == FOLDER_TILES or (
            scan.complete and len(images) == scan.total_media
        )
        if full:
            self._remember_thumbnail(job, composite)

        with self._lock:
            # A child preview that appeared during composition is newer than
            # this collage; leave the folder stale so the next bind recomposes.
            if self._folder_epochs.get(job.path, 0) == epoch:
                self._stale_folders.discard(job.path)

        return _Rendered(composite, cards=tuple(images))

    def _render_image(
        self, path: str, target: int
    ) -> tuple[GdkPixbuf.Pixbuf | None, FailureReason | None]:
        format_info = GdkPixbuf.Pixbuf.get_file_info(path)
        if format_info is None:
            return None, FailureReason.UNRECOGNIZED

        image_format, width, height = format_info
        if image_format is None:
            return None, FailureReason.UNRECOGNIZED

        if width <= 0 or height <= 0:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, target, target, True)
            return pixbuf, None

        if width * height > MAX_IMAGE_PIXELS:
            _LOG.debug("image too large for a preview: %s (%dx%d)", path, width, height)
            return None, FailureReason.TOO_LARGE

        scaled_width, scaled_height = fit(width, height, target, target)
        # ``set_size`` lets a loader that can (libjpeg) decode at the target
        # size; the others decode fully and scale, which the pixel budget above
        # keeps survivable.
        loader = GdkPixbuf.PixbufLoader()
        loader.set_size(scaled_width, scaled_height)
        with open(path, "rb") as stream:
            while chunk := stream.read(_READ_CHUNK):
                loader.write(chunk)
        loader.close()

        pixbuf = loader.get_pixbuf()
        if pixbuf is None:
            return None, FailureReason.UNREADABLE

        return pixbuf, None

    def _render_video(
        self, path: str, target: int
    ) -> tuple[GdkPixbuf.Pixbuf | None, FailureReason | None]:
        generator = self._video_generator
        if generator is None:
            return None, FailureReason.VIDEO_GENERATOR_MISSING

        # One video decoder at a time: ffmpeg peaks at tens of megabytes, and
        # two at once would make the preview fill compete with the scan.
        with self._video_lock:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
                output = Path(handle.name)

            try:
                subprocess.run(
                    [generator, "-i", path, "-o", str(output), "-s", str(target), "-f"],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=self._video_timeout,
                )

                return GdkPixbuf.Pixbuf.new_from_file(str(output)), None
            except subprocess.TimeoutExpired:
                _LOG.debug("video preview timed out: %s", path)
                return None, FailureReason.VIDEO_TIMEOUT
            except (OSError, subprocess.SubprocessError, GLib.Error):
                _LOG.debug("cannot thumbnail the video %s", path, exc_info=True)
                return None, FailureReason.VIDEO_FAILED
            finally:
                output.unlink(missing_ok=True)

    # -- cache ---------------------------------------------------------------

    def _remember_thumbnail(self, job: _Job, pixbuf: GdkPixbuf.Pixbuf) -> None:
        uri = thumbnail_uri(job.path)
        if uri is None:
            return

        png = _encode(pixbuf, uri, job.mtime, folder=job.folder)
        if png is None:
            _LOG.debug("cannot encode a preview for %s", job.path)
            return

        if self._cache.store(job.path, job.mtime, job.size, png) is None:
            self._report_cache()

    def _decode(self, found: CachedThumbnail) -> GdkPixbuf.Pixbuf | None:
        with self._lock:
            if found.path in self._corrupt:
                return None

        try:
            info = GdkPixbuf.Pixbuf.get_file_info(str(found.path))
        except GLib.Error:
            self._mark_corrupt(found.path)
            return None
        if info is None:
            self._mark_corrupt(found.path)
            return None

        image_format, width, height = info
        if image_format is None or width * height > MAX_IMAGE_PIXELS:
            _LOG.debug("cache file is not a usable preview: %s", found.path)
            self._mark_corrupt(found.path)
            return None

        try:
            return GdkPixbuf.Pixbuf.new_from_file(str(found.path))
        except GLib.Error as error:
            _LOG.warning("unreadable thumbnail %s: %s", found.path, error)
            self._mark_corrupt(found.path)
            return None

    def _mark_corrupt(self, path: Path) -> None:
        with self._lock:
            if len(self._corrupt) >= _FAILURE_LIMIT:
                self._corrupt.clear()
            self._corrupt.add(path)

    def _remember_square(
        self, key: tuple[str, float, int], texture: Gdk.Texture
    ) -> None:
        self._remember(self._squares, key, texture)

    def _invalidate_folder(self, path: str) -> None:
        """A child preview appeared: the parent's collage is stale.

        The memory memo and the session failure memo are dropped. The shared
        cache entry is not deleted: it is valid by the standard for the
        directory's own mtime, and a later recomposition overwrites it.
        """
        with self._lock:
            if len(self._stale_folders) >= _STALE_LIMIT:
                self._stale_folders.clear()
                self._folder_epochs.clear()
            self._stale_folders.add(path)
            self._folder_epochs[path] = self._folder_epochs.get(path, 0) + 1

            for texture_key in [key for key in self._folder_squares if key[0] == path]:
                del self._folder_squares[texture_key]
            for face_key in [key for key in self._folder_faces if key[0] == path]:
                del self._folder_faces[face_key]

            for failure_key in [key for key in self._failures if key[0] == path]:
                del self._failures[failure_key]

    def _remember(
        self,
        store: OrderedDict[tuple[str, float, int], Gdk.Texture],
        key: tuple[str, float, int],
        texture: Gdk.Texture,
    ) -> None:
        store[key] = texture
        while len(store) > _SQUARE_LIMIT:
            store.popitem(last=False)

    def _remember_face(
        self, key: tuple[str, float, int], preview: FolderPreview
    ) -> None:
        self._folder_faces[key] = preview
        while len(self._folder_faces) > _SQUARE_LIMIT:
            self._folder_faces.popitem(last=False)

    def _has_live_tickets(self, key: tuple[str, ThumbnailSize, int]) -> bool:
        """Whether a queued job still has a consumer, of either kind."""
        for tickets in (self._pending.get(key), self._pending_faces.get(key)):
            if tickets and any(not ticket.cancelled for ticket in tickets):
                return True

        return False

    def _report_failure(self, job: _Job, reason: FailureReason | None) -> None:
        """One journal record per file and mtime; past the cap, only the log."""
        reason = reason or FailureReason.UNREADABLE
        _LOG.warning("no preview for %s: %s", job.path, reason.value)

        journal = self._journal
        if journal is None:
            return

        key = (job.path, int(job.mtime))
        with self._lock:
            if key in self._reported:
                return
            self._reported.add(key)
            if len(self._reported) > _REPORT_LIMIT:
                if self._report_capped:
                    return
                self._report_capped = True
                first_over = True
            else:
                first_over = False

        if first_over:
            journal.record(
                Level.WARNING,
                _JOURNAL_SOURCE,
                "Ошибок превью больше предела",
                f"больше {_REPORT_LIMIT} за сессию, дальше только в лог",
            )
            return

        journal.record(
            Level.WARNING,
            _JOURNAL_SOURCE,
            f"Не удалось создать превью: {Path(job.path).name}",
            f"{_REASON_TEXT[reason]}\n{job.path}",
        )

    def _report_queue(self) -> None:
        """Explain a dropped request once; a scroll will ask again anyway."""
        with self._lock:
            if self._queue_reported:
                return
            self._queue_reported = True

        journal = self._journal
        if journal is None:
            return

        journal.record(
            Level.WARNING,
            _JOURNAL_SOURCE,
            "Слишком много запросов превью",
            "часть плиток осталась без превью; они появятся при следующей прокрутке",
        )

    def _report_cache(self) -> None:
        """Say once that previews are not being reused, not once per file."""
        with self._lock:
            if self._cache_reported:
                return
            self._cache_reported = True

        _LOG.warning("cannot write previews to the shared cache")
        journal = self._journal
        if journal is None:
            return

        journal.record(
            Level.WARNING,
            _JOURNAL_SOURCE,
            "Превью не сохраняются в кэш",
            "каталог общего кэша недоступен для записи: превью будут "
            "создаваться заново",
        )

    def _remember_failure(self, job: _Job) -> None:
        with self._lock:
            if len(self._failures) >= _FAILURE_LIMIT:
                self._failures.clear()
            self._failures[(job.path, job.size)] = int(job.mtime)

    def _deliver(
        self,
        key: tuple[str, ThumbnailSize, int],
        pixbuf: GdkPixbuf.Pixbuf | None,
        cards: tuple[GdkPixbuf.Pixbuf, ...],
        device_px: int,
        mtime: float,
        folder: bool,
    ) -> bool:
        with self._lock:
            tickets = self._pending.pop(key, [])
            face_tickets = self._pending_faces.pop(key, []) if folder else []

        if pixbuf is None:
            return False

        texture = Gdk.Texture.new_for_pixbuf(_square(pixbuf, device_px))
        preview: FolderPreview | None = None
        if folder:
            # A partial collage is not in the shared cache; remembering its
            # texture keeps a rebind from rescanning the folder. A child
            # preview invalidates this entry (see _invalidate_folder). The
            # stale marker goes only after the fresh texture is in place, so a
            # bind in between cannot fall back to an old shared entry.
            self._remember(self._folder_squares, (key[0], mtime, device_px), texture)
            preview = FolderPreview(
                texture,
                tuple(Gdk.Texture.new_for_pixbuf(card) for card in cards),
            )
            self._remember_face((key[0], mtime, device_px), preview)

        for ticket in tickets:
            if ticket.cancelled:
                continue

            try:
                ticket.callback(texture)
            except Exception:  # a view bug must not stop the other callbacks
                _LOG.exception("preview callback failed for %s", ticket.path)

        if preview is not None:
            for ticket in face_tickets:
                if ticket.cancelled:
                    continue

                try:
                    ticket.callback(preview)
                except Exception:  # a view bug must not stop the other callbacks
                    _LOG.exception("folder-face callback failed for %s", ticket.path)

        return False


def _square(pixbuf: GdkPixbuf.Pixbuf, size: int) -> GdkPixbuf.Pixbuf:
    """Fill a ``size`` square with ``pixbuf``, cropping the overflow.

    A portrait video at the 48 px column slot used to be a 22x48 strip inside a
    transparent square: it read as a broken preview rather than a thumbnail.
    Filling and centre-cropping keeps the slot's geometry and gives the tile a
    picture; the source in the cache still keeps its aspect for every consumer.
    """
    width = max(1, pixbuf.get_width())
    height = max(1, pixbuf.get_height())
    if width == size and height == size:
        return pixbuf

    scale = max(size / width, size / height)
    scaled_width = max(size, round(width * scale))
    scaled_height = max(size, round(height * scale))
    scaled = pixbuf.scale_simple(
        scaled_width, scaled_height, GdkPixbuf.InterpType.BILINEAR
    )

    x = max(0, (scaled_width - size) // 2)
    y = max(0, (scaled_height - size) // 2)
    return scaled.new_subpixbuf(x, y, size, size)


def _encode(
    pixbuf: GdkPixbuf.Pixbuf, uri: str, mtime: float, *, folder: bool = False
) -> bytes | None:
    """PNG bytes carrying the standard's metadata, or ``None`` on failure."""
    keys = ["tEXt::Thumb::URI", "tEXt::Thumb::MTime", "tEXt::Software"]
    values = [uri, str(int(mtime)), "volna"]
    if folder:
        keys.append(f"tEXt::{_FOLDER_VERSION_TAG}")
        values.append(_FOLDER_VERSION)

    written, data = pixbuf.save_to_bufferv("png", keys, values)

    return data if written else None
