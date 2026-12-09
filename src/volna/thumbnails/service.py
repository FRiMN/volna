"""Generate previews off the main thread and hand them to the views.

The contract with a view is deliberately simple and cheap:

* :meth:`Thumbnailer.lookup` answers from a warm cache in a fraction of a
  millisecond and is safe to call in a bind;
* :meth:`Thumbnailer.request` queues generation for a miss and calls back once,
  on the main loop, with a texture;
* a :class:`Ticket` can be cancelled by whoever asked. A recycled row cancels
  the ticket it no longer needs, so scrolling does not leave a queue of work
  for tiles that are already showing something else (R-REBIND).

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

import logging
import os
import queue
import shutil
import subprocess
import tempfile
import threading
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


_REASON_TEXT: dict[FailureReason, str] = {
    FailureReason.UNRECOGNIZED: "формат не распознан или для него нет декодера",
    FailureReason.UNREADABLE: "файл повреждён или не читается",
    FailureReason.TOO_LARGE: "изображение слишком большое для превью",
    FailureReason.NOT_MEDIA: "тип файла не считается медиа",
    FailureReason.VIDEO_GENERATOR_MISSING: "не установлен ffmpegthumbnailer",
    FailureReason.VIDEO_FAILED: "ffmpegthumbnailer не смог открыть файл",
    FailureReason.VIDEO_TIMEOUT: "ffmpegthumbnailer не уложился в таймаут",
    FailureReason.CACHE_UNWRITABLE: "не удалось записать превью в общий кэш",
}


@dataclass(frozen=True, slots=True)
class _Job:
    path: str
    mtime: float
    size: ThumbnailSize
    device_px: int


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
        # Requests by (path, size): two views asking for the same file share
        # one generation, and each keeps its own callback.
        self._pending: dict[tuple[str, ThumbnailSize, int], list[Ticket]] = {}
        self._failures: dict[tuple[str, ThumbnailSize], int] = {}
        self._squares: OrderedDict[tuple[str, float, int], Gdk.Texture] = OrderedDict()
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
        self._video_lock = threading.Lock()
        self._lock = threading.Lock()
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
        info = GdkPixbuf.Pixbuf.get_file_info(path)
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

    def _defer(self, job: _Job, key: tuple[str, ThumbnailSize, int]) -> bool:
        """Hold a job the queue cannot take; ``True`` when it is dropped.

        Dropping is the last resort: the backlog keeps the request alive until a
        worker frees a slot, so a preview still arrives without a rebind.
        """
        with self._lock:
            if len(self._backlog) >= self._backlog_limit:
                self._pending.pop(key, None)
                dropped = True
            else:
                # Newest first: that is where the user is looking right now,
                # and stale entries are skipped when their ticket is gone.
                self._backlog.appendleft(job)
                dropped = False

        if dropped:
            _LOG.debug("preview backlog is full, dropping %s", job.path)
            self._report_queue()
        else:
            _LOG.debug("preview deferred: %s", job.path)

        return dropped

    def _admit_backlog(self) -> None:
        """Move one still-wanted deferred job into the queue once it has room."""
        while True:
            with self._lock:
                if not self._backlog:
                    return

                job = self._backlog.popleft()
                key = (job.path, job.size, job.device_px)
                waiting = self._pending.get(key)
                if not waiting or all(ticket.cancelled for ticket in waiting):
                    self._pending.pop(key, None)
                    continue

            try:
                self._jobs.put_nowait(job)
                return
            except queue.Full:
                with self._lock:
                    self._backlog.appendleft(job)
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
            self._threads = []
            for group in self._pending.values():
                for ticket in group:
                    ticket.cancelled = True
            self._pending.clear()
            self._backlog.clear()

        for _thread in threads:
            try:
                self._jobs.put_nowait(None)
            except queue.Full:
                break

        for thread in threads:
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

        for thread in self._threads:
            thread.start()

    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return

            # The slot this job just freed belongs to the oldest deferred
            # request, not to whatever arrives next.
            self._admit_backlog()

            key = (job.path, job.size, job.device_px)
            with self._lock:
                waiting = self._pending.get(key)
                if not waiting:
                    continue
                if all(ticket.cancelled for ticket in waiting):
                    self._pending.pop(key, None)
                    continue

            pixbuf, reason = self._render(job)
            if pixbuf is None:
                self._remember_failure(job)
                self._report_failure(job, reason)
            GLib.idle_add(self._deliver, key, pixbuf, job.device_px)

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

        scaled_width, scaled_height = _fit(width, height, target)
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

        png = _encode(pixbuf, uri, job.mtime)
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
            return GdkPixbuf.Pixbuf.new_from_file(str(found.path))
        except GLib.Error as error:
            _LOG.warning("unreadable thumbnail %s: %s", found.path, error)
            with self._lock:
                if len(self._corrupt) >= _FAILURE_LIMIT:
                    self._corrupt.clear()
                self._corrupt.add(found.path)
            return None

    def _remember_square(
        self, key: tuple[str, float, int], texture: Gdk.Texture
    ) -> None:
        self._remember(self._squares, key, texture)

    def _remember(
        self,
        store: OrderedDict[tuple[str, float, int], Gdk.Texture],
        key: tuple[str, float, int],
        texture: Gdk.Texture,
    ) -> None:
        store[key] = texture
        while len(store) > _SQUARE_LIMIT:
            store.popitem(last=False)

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
        device_px: int,
    ) -> bool:
        with self._lock:
            tickets = self._pending.pop(key, [])

        if pixbuf is None:
            return False

        texture = Gdk.Texture.new_for_pixbuf(_square(pixbuf, device_px))
        for ticket in tickets:
            if ticket.cancelled:
                continue

            try:
                ticket.callback(texture)
            except Exception:  # a view bug must not stop the other callbacks
                _LOG.exception("preview callback failed for %s", ticket.path)

        return False


def _square(pixbuf: GdkPixbuf.Pixbuf, size: int) -> GdkPixbuf.Pixbuf:
    """``pixbuf`` fitted and centred on a transparent ``size`` square.

    The composited square is what a ``Gtk.Image`` can show without growing: the
    preview keeps its aspect, and the widget's measured size stays the slot's.
    """
    width, height = _fit(pixbuf.get_width(), pixbuf.get_height(), size)
    canvas = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, size, size)
    canvas.fill(0x00000000)

    if width == size and height == size:
        return pixbuf

    scaled = pixbuf.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
    x = (size - width) // 2
    y = (size - height) // 2
    scaled.composite(
        canvas, x, y, width, height, x, y, 1.0, 1.0, GdkPixbuf.InterpType.NEAREST, 255
    )

    return canvas


def _fit(width: int, height: int, target: int) -> tuple[int, int]:
    """The image's size scaled into a ``target`` square, aspect preserved."""
    if width <= target and height <= target:
        return width, height

    if width >= height:
        return target, max(1, round(target * height / width))

    return max(1, round(target * width / height)), target


def _encode(pixbuf: GdkPixbuf.Pixbuf, uri: str, mtime: float) -> bytes | None:
    """PNG bytes carrying the standard's metadata, or ``None`` on failure."""
    written, data = pixbuf.save_to_bufferv(
        "png",
        ["tEXt::Thumb::URI", "tEXt::Thumb::MTime", "tEXt::Software"],
        [uri, str(int(mtime)), "volna"],
    )

    return data if written else None
