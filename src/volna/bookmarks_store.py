"""Bookmarks persistence: ``bookmarks.json`` next to ``settings.json``.

The same contract as the presets store: a failure never raises, it degrades to
an issue message, a memory fallback or a read-only file. Bookmarks are user
data, so they live in their own document instead of the last-view settings:
a broken ``settings.json`` must not take the list with it, and a bookmark
change writes a few lines, not the whole window state.
"""

from __future__ import annotations

import json
import logging
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .bookmarks import Bookmark
from .display.files import preserve_invalid, write_atomically
from .display.store import SettingsPaths

SCHEMA_VERSION = 1
BOOKMARKS_FILE_NAME = "bookmarks.json"

# A user document of a few dozen entries; the cap bounds a hand-written or
# hostile file before it is parsed and turned into widgets (R-DECODE).
MAX_DOCUMENT_BYTES = 1 << 20

_LOG = logging.getLogger("volna.bookmarks_store")

_READ_FAILED = "Не удалось прочитать закладки, список пуст"
_CORRUPT = "Файл закладок повреждён, список пуст"
_SKIPPED = "Часть закладок повреждена и пропущена"
_NEWER = "Закладки созданы более новой версией, изменения не сохраняются"
_NO_DIRECTORY = "Каталог настроек недоступен, закладки не сохранятся"
_NOT_A_FILE = "Закладки не прочитаны: это не обычный файл"
_TOO_LARGE = "Файл закладок слишком большой и не прочитан"


@dataclass(frozen=True, slots=True)
class BookmarkDocument:
    bookmarks: tuple[Bookmark, ...] = ()
    issues: tuple[str, ...] = ()


class BookmarkStore(Protocol):
    def load(self) -> BookmarkDocument: ...

    def save(self, bookmarks: Sequence[Bookmark]) -> bool:
        """Persist the bookmarks; ``False`` means the caller keeps them in memory."""
        ...


class MemoryBookmarkStore:
    """Fallback for tests and for hosts without a config directory."""

    def __init__(
        self,
        bookmarks: Sequence[Bookmark] = (),
        *,
        issues: tuple[str, ...] = (),
    ) -> None:
        self._bookmarks = tuple(bookmarks)
        self._issues = issues
        self.saved: tuple[Bookmark, ...] | None = None

    def load(self) -> BookmarkDocument:
        return BookmarkDocument(self._bookmarks, self._issues)

    def save(self, bookmarks: Sequence[Bookmark]) -> bool:
        self._bookmarks = tuple(bookmarks)
        self.saved = tuple(bookmarks)
        return True


class JsonBookmarkStore:
    """Atomic JSON store; read/write failures become issues, never exceptions."""

    def __init__(self, paths: SettingsPaths) -> None:
        self._directory = paths.directory
        self._file = paths.directory / BOOKMARKS_FILE_NAME
        self._last_payload: str | None = None
        self._discard_invalid_on_save = False
        self._read_only = False

    def load(self) -> BookmarkDocument:
        # A shared-store boundary: stat before reading so a FIFO, device or a
        # huge file cannot block startup or exhaust memory (R-DECODE).
        try:
            info = self._file.stat()
        except FileNotFoundError:
            return BookmarkDocument()
        except OSError as exc:
            _LOG.warning("cannot stat %s: %s", self._file, exc)
            return BookmarkDocument(issues=(_READ_FAILED,))

        if not stat.S_ISREG(info.st_mode):
            _LOG.warning("bookmarks are not a regular file: %s", self._file)
            self._discard_invalid_on_save = True
            return BookmarkDocument(issues=(_NOT_A_FILE,))
        if info.st_size > MAX_DOCUMENT_BYTES:
            _LOG.warning(
                "bookmarks exceed %s bytes: %s", MAX_DOCUMENT_BYTES, self._file
            )
            self._discard_invalid_on_save = True
            return BookmarkDocument(issues=(_TOO_LARGE,))

        try:
            text = self._file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return BookmarkDocument()
        except UnicodeDecodeError as exc:
            _LOG.warning("bookmarks are not UTF-8 in %s: %s", self._file, exc)
            self._discard_invalid_on_save = True
            return BookmarkDocument(issues=(_CORRUPT,))
        except OSError as exc:
            _LOG.warning("cannot read %s: %s", self._file, exc)
            return BookmarkDocument(issues=(_READ_FAILED,))

        try:
            raw = json.loads(text)
        except ValueError as exc:
            _LOG.warning("invalid bookmarks JSON in %s: %s", self._file, exc)
            self._discard_invalid_on_save = True
            return BookmarkDocument(issues=(_CORRUPT,))

        return self._decode(raw)

    def save(self, bookmarks: Sequence[Bookmark]) -> bool:
        if self._read_only:
            _LOG.warning("bookmarks are read-only: %s", self._file)
            return False

        try:
            payload = _encode(bookmarks)
        except (TypeError, ValueError, UnicodeError) as exc:
            # A path with undecodable bytes would not survive UTF-8 writing;
            # keep the in-memory list instead of failing the whole window.
            _LOG.warning("cannot encode bookmarks for %s: %s", self._file, exc)
            return False

        if payload == self._last_payload:
            return True

        try:
            self._directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        except OSError as exc:
            _LOG.warning("cannot create %s: %s", self._directory, exc)
            return False

        try:
            self._preserve_invalid()
            write_atomically(self._directory, self._file, payload)
        except (OSError, UnicodeError) as exc:
            _LOG.warning("cannot write %s: %s", self._file, exc)
            return False

        self._last_payload = payload
        self._discard_invalid_on_save = False
        return True

    def _decode(self, raw: object) -> BookmarkDocument:
        if not isinstance(raw, Mapping):
            _LOG.warning("bookmarks document is not an object: %s", self._file)
            self._discard_invalid_on_save = True
            return BookmarkDocument(issues=(_CORRUPT,))

        version = raw.get("schema_version")
        if not isinstance(version, int) or isinstance(version, bool):
            _LOG.warning("bookmarks without schema_version: %s", self._file)
            self._discard_invalid_on_save = True
            return BookmarkDocument(issues=(_CORRUPT,))

        if version > SCHEMA_VERSION:
            # Never overwrite a file written by a newer build.
            _LOG.warning(
                "bookmarks schema %s is newer than %s", version, SCHEMA_VERSION
            )
            self._read_only = True
            return BookmarkDocument(issues=(_NEWER,))

        entries = raw.get("bookmarks", [])
        if not isinstance(entries, list):
            self._discard_invalid_on_save = True
            return BookmarkDocument(issues=(_CORRUPT,))

        bookmarks, skipped = _decode_entries(entries)
        if skipped:
            _LOG.warning("skipped %s invalid bookmark(s) in %s", skipped, self._file)
            self._discard_invalid_on_save = True
            return BookmarkDocument(bookmarks=bookmarks, issues=(_SKIPPED,))

        return BookmarkDocument(bookmarks=bookmarks)

    def _preserve_invalid(self) -> None:
        if not self._discard_invalid_on_save:
            return

        backup = preserve_invalid(self._file)
        if backup is not None:
            _LOG.warning("preserved invalid bookmarks as %s", backup)


def create_bookmark_store(paths: SettingsPaths | None) -> BookmarkStore:
    """The file store, or memory when no config directory exists."""
    if paths is None:
        return MemoryBookmarkStore(issues=(_NO_DIRECTORY,))

    return JsonBookmarkStore(paths)


def _decode_entries(entries: list[object]) -> tuple[tuple[Bookmark, ...], int]:
    bookmarks: list[Bookmark] = []
    seen: set[Path] = set()
    skipped = 0

    for entry in entries:
        bookmark = Bookmark.from_mapping(entry)
        if bookmark is None or bookmark.path in seen:
            skipped += 1
            continue

        seen.add(bookmark.path)
        bookmarks.append(bookmark)

    return tuple(bookmarks), skipped


def _encode(bookmarks: Sequence[Bookmark]) -> str:
    document = {
        "schema_version": SCHEMA_VERSION,
        "bookmarks": [bookmark.to_mapping() for bookmark in bookmarks],
    }

    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"
