"""Folder preset bindings persistence: ``folder_presets.json`` (schema 1).

Same contract as the other user documents: a failure never raises, it degrades
to an issue message, a memory fallback or a read-only file. A malformed entry
is skipped and the original file is kept as ``*.invalid-*`` before the next
save. Loading never stats or resolves the binding paths themselves.
"""

from __future__ import annotations

import json
import logging
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from .files import preserve_invalid, write_atomically
from .folder_presets import FolderBinding, FolderBindingError, normalize_path
from .store import SettingsPaths

SCHEMA_VERSION = 1
FOLDER_PRESETS_FILE_NAME = "folder_presets.json"
MAX_DOCUMENT_BYTES = 1 << 20

_LOG = logging.getLogger("volna.display.folder_presets_store")

_READ_FAILED = "Не удалось прочитать привязки папок"
_CORRUPT = "Файл привязок папок повреждён, привязки не загружены"
_SKIPPED = "Часть привязок папок повреждена и пропущена"
_NEWER = "Привязки папок созданы более новой версией, изменения не сохраняются"
_NO_DIRECTORY = "Каталог настроек недоступен, привязки папок не сохранятся"
_NOT_A_FILE = "Привязки папок не прочитаны: это не обычный файл"
_TOO_LARGE = "Файл привязок папок слишком большой и не прочитан"


@dataclass(frozen=True, slots=True)
class FolderPresetsDocument:
    bindings: tuple[FolderBinding, ...] = ()
    issues: tuple[str, ...] = ()


class FolderPresetsStore(Protocol):
    def load(self) -> FolderPresetsDocument: ...

    def save(self, bindings: Sequence[FolderBinding]) -> bool:
        """Persist the bindings; ``False`` means the caller keeps them in memory."""
        ...


class MemoryFolderPresetsStore:
    """Fallback for tests and for hosts without a config directory."""

    def __init__(
        self,
        bindings: Sequence[FolderBinding] = (),
        *,
        issues: tuple[str, ...] = (),
    ) -> None:
        self._bindings = tuple(bindings)
        self._issues = issues
        self.saved: tuple[FolderBinding, ...] | None = None

    def load(self) -> FolderPresetsDocument:
        return FolderPresetsDocument(self._bindings, self._issues)

    def save(self, bindings: Sequence[FolderBinding]) -> bool:
        self._bindings = tuple(bindings)
        self.saved = tuple(bindings)
        return True


class JsonFolderPresetsStore:
    """Atomic JSON store; read/write failures become issues, never exceptions."""

    def __init__(self, paths: SettingsPaths) -> None:
        self._directory = paths.directory
        self._file = paths.directory / FOLDER_PRESETS_FILE_NAME
        self._last_payload: str | None = None
        self._discard_invalid_on_save = False
        self._read_only = False

    def load(self) -> FolderPresetsDocument:
        # A shared-store boundary: stat before reading so a FIFO, device or a
        # huge file cannot block startup or exhaust memory (R-DECODE).
        try:
            info = self._file.stat()
        except FileNotFoundError:
            return FolderPresetsDocument()
        except OSError as exc:
            _LOG.warning("cannot stat %s: %s", self._file, exc)
            return FolderPresetsDocument(issues=(_READ_FAILED,))

        if not stat.S_ISREG(info.st_mode):
            _LOG.warning("folder presets are not a regular file: %s", self._file)
            self._discard_invalid_on_save = True
            return FolderPresetsDocument(issues=(_NOT_A_FILE,))
        if info.st_size > MAX_DOCUMENT_BYTES:
            _LOG.warning(
                "folder presets exceed %s bytes: %s",
                MAX_DOCUMENT_BYTES,
                self._file,
            )
            self._discard_invalid_on_save = True
            return FolderPresetsDocument(issues=(_TOO_LARGE,))

        try:
            text = self._file.read_text(encoding="utf-8")
        except FileNotFoundError:
            return FolderPresetsDocument()
        except UnicodeDecodeError as exc:
            _LOG.warning("folder presets are not UTF-8 in %s: %s", self._file, exc)
            self._discard_invalid_on_save = True
            return FolderPresetsDocument(issues=(_CORRUPT,))
        except OSError as exc:
            _LOG.warning("cannot read %s: %s", self._file, exc)
            return FolderPresetsDocument(issues=(_READ_FAILED,))

        try:
            raw = json.loads(text)
        except ValueError as exc:
            _LOG.warning("invalid folder presets JSON in %s: %s", self._file, exc)
            self._discard_invalid_on_save = True
            return FolderPresetsDocument(issues=(_CORRUPT,))

        return self._decode(raw)

    def save(self, bindings: Sequence[FolderBinding]) -> bool:
        if self._read_only:
            _LOG.warning("folder presets are read-only: %s", self._file)
            return False

        try:
            payload = _encode(bindings)
        except (TypeError, ValueError, UnicodeError) as exc:
            _LOG.warning("cannot encode folder presets for %s: %s", self._file, exc)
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

    def _decode(self, raw: object) -> FolderPresetsDocument:
        if not isinstance(raw, Mapping):
            _LOG.warning("folder presets document is not an object: %s", self._file)
            self._discard_invalid_on_save = True
            return FolderPresetsDocument(issues=(_CORRUPT,))

        version = raw.get("schema_version")
        if not isinstance(version, int) or isinstance(version, bool):
            _LOG.warning("folder presets without schema_version: %s", self._file)
            self._discard_invalid_on_save = True
            return FolderPresetsDocument(issues=(_CORRUPT,))

        if version > SCHEMA_VERSION:
            # Never overwrite a file written by a newer build.
            _LOG.warning(
                "folder presets schema %s is newer than %s",
                version,
                SCHEMA_VERSION,
            )
            self._read_only = True
            return FolderPresetsDocument(issues=(_NEWER,))

        entries = raw.get("bindings", [])
        if not isinstance(entries, list):
            self._discard_invalid_on_save = True
            return FolderPresetsDocument(issues=(_CORRUPT,))

        bindings, skipped = _decode_entries(entries)
        if skipped:
            _LOG.warning(
                "skipped %s invalid folder binding(s) in %s",
                skipped,
                self._file,
            )
            self._discard_invalid_on_save = True
            return FolderPresetsDocument(bindings=bindings, issues=(_SKIPPED,))

        return FolderPresetsDocument(bindings=bindings)

    def _preserve_invalid(self) -> None:
        if not self._discard_invalid_on_save:
            return

        backup = preserve_invalid(self._file)
        if backup is not None:
            _LOG.warning("preserved invalid folder presets as %s", backup)


def create_folder_presets_store(paths: SettingsPaths | None) -> FolderPresetsStore:
    """The file store, or memory when no config directory exists."""
    if paths is None:
        return MemoryFolderPresetsStore(issues=(_NO_DIRECTORY,))

    return JsonFolderPresetsStore(paths)


def _decode_entries(
    entries: list[object],
) -> tuple[tuple[FolderBinding, ...], int]:
    by_path: dict[str, FolderBinding] = {}
    skipped = 0

    for entry in entries:
        binding = _decode_entry(entry)
        if binding is None:
            skipped += 1
            continue

        # The last duplicate wins without being an error.
        by_path.pop(binding.path, None)
        by_path[binding.path] = binding

    return tuple(by_path.values()), skipped


def _decode_entry(entry: object) -> FolderBinding | None:
    if not isinstance(entry, Mapping):
        return None

    raw_path = entry.get("path")
    preset_id = entry.get("preset_id")
    if not isinstance(raw_path, str) or not isinstance(preset_id, str):
        return None
    if not preset_id or "\x00" in preset_id:
        return None
    try:
        preset_id.encode("utf-8")
        path = normalize_path(raw_path)
    except (FolderBindingError, UnicodeEncodeError):
        return None

    return FolderBinding(path, preset_id)


def _encode(bindings: Sequence[FolderBinding]) -> str:
    document = {
        "schema_version": SCHEMA_VERSION,
        "bindings": [
            {
                "path": binding.path,
                "preset_id": binding.preset_id,
            }
            for binding in bindings
        ],
    }

    return json.dumps(document, ensure_ascii=False, indent=2) + "\n"


FolderPresetDocument = FolderPresetsDocument
FolderPresetStore = FolderPresetsStore
MemoryFolderPresetStore = MemoryFolderPresetsStore
JsonFolderPresetStore = JsonFolderPresetsStore
create_folder_preset_store = create_folder_presets_store


__all__ = [
    "FOLDER_PRESETS_FILE_NAME",
    "MAX_DOCUMENT_BYTES",
    "SCHEMA_VERSION",
    "FolderPresetsDocument",
    "FolderPresetsStore",
    "FolderPresetDocument",
    "FolderPresetStore",
    "JsonFolderPresetStore",
    "JsonFolderPresetsStore",
    "MemoryFolderPresetStore",
    "MemoryFolderPresetsStore",
    "create_folder_preset_store",
    "create_folder_presets_store",
]
