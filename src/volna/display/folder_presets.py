"""Folder presets: bind a directory subtree to a named view preset (pure).

A rule maps one normalized directory path to a preset id; it covers the
directory and everything below it, and the deepest rule wins. The paths are
lexical (``normpath``, never ``resolve``) and the model never touches the
filesystem, so a dead network mount cannot block startup
(design/decisions/product/folder-presets.md).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from ..i18n import _
from ..rebasing import rebase_text
from ..trash import is_trash_location


class FolderBindingError(ValueError):
    """A path or preset id the folder binding list cannot accept."""


@dataclass(frozen=True, slots=True)
class FolderBinding:
    """One rule: normalized directory path -> preset id."""

    path: str
    preset_id: str

    def to_mapping(self) -> dict[str, str]:
        return {"path": self.path, "preset_id": self.preset_id}


@dataclass(frozen=True, slots=True)
class BindingResolution:
    """The nearest rule for a path and whether its preset still exists."""

    binding: FolderBinding
    live: bool
    own: bool


def _utf8_text(raw: object) -> str:
    if not isinstance(raw, str):
        raise FolderBindingError(_("A string is required"))
    try:
        raw.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise FolderBindingError(_("String is not UTF-8")) from exc

    return raw


def normalize_path(raw: str | Path) -> str:
    """Return the lexical absolute path, rejecting relative and trash paths.

    ``abspath``/``normpath`` collapse ``..``, repeated separators and a
    trailing slash; symlinks are deliberately left alone. Nothing here stats
    the filesystem.
    """
    try:
        text = _utf8_text(os.fspath(raw) if isinstance(raw, Path) else raw)
    except TypeError as exc:
        raise FolderBindingError(_("A path is required")) from exc

    if not text or "\x00" in text:
        raise FolderBindingError(_("Path is empty or contains NUL"))
    if is_trash_location(Path(raw)) or is_trash_location(Path(text)):
        raise FolderBindingError(_("The trash cannot be bound to a preset"))
    if not os.path.isabs(text):
        raise FolderBindingError(_("An absolute path is required"))

    normalized = os.path.normpath(text)
    # POSIX keeps a leading double slash in normpath; the app has one root.
    if normalized.startswith("//"):
        normalized = "/" + normalized.lstrip("/")
    if is_trash_location(Path(normalized)):
        raise FolderBindingError(_("The trash cannot be bound to a preset"))

    return normalized


def is_under(path: str | Path, parent: str | Path) -> bool:
    """``path`` is ``parent`` or lies lexically inside it."""
    try:
        Path(path).relative_to(Path(parent))
    except ValueError:
        return False

    return True


def single_line_path(path: str) -> str:
    """A stored path shown on one line: control characters become spaces."""
    return "".join(
        " " if ord(character) < 32 or ord(character) == 127 else character
        for character in path
    )


def _valid_preset_id(raw: object) -> str:
    text = _utf8_text(raw)
    if not text or "\x00" in text:
        raise FolderBindingError(_("A preset id is required"))

    return text


def _depth(path: str) -> int:
    return len(Path(path).parts)


class FolderPresetBook:
    """Ordered folder bindings with one rule per normalized path.

    A broken rule (its preset is missing) stops resolution: it is not treated
    as a binding for the temporary view and the parent rule is not substituted.
    """

    def __init__(self, bindings: Iterable[FolderBinding] = ()) -> None:
        self._items: list[FolderBinding] = []
        for binding in bindings:
            try:
                normalized = normalize_path(binding.path)
                preset_id = _valid_preset_id(binding.preset_id)
            except FolderBindingError:
                continue
            self._put(FolderBinding(normalized, preset_id))

    @property
    def bindings(self) -> tuple[FolderBinding, ...]:
        return tuple(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def own_binding(self, path: str | Path) -> FolderBinding | None:
        try:
            normalized = normalize_path(path)
        except FolderBindingError:
            return None

        return next((b for b in self._items if b.path == normalized), None)

    def binding_for(
        self,
        path: str | Path,
        preset_exists: Callable[[str], bool] | None = None,
    ) -> FolderBinding | None:
        """The deepest rule covering ``path``.

        With ``preset_exists`` a broken rule returns ``None`` and stops the
        lookup instead of falling back to a parent rule.
        """
        resolution = self.resolve(path, preset_exists)
        if resolution is None or (preset_exists is not None and not resolution.live):
            return None

        return resolution.binding

    def resolve(
        self,
        path: str | Path,
        preset_exists: Callable[[str], bool] | None = None,
    ) -> BindingResolution | None:
        try:
            normalized = normalize_path(path)
        except FolderBindingError:
            return None

        matches = [
            binding
            for binding in self._items
            if binding.path == normalized or is_under(normalized, binding.path)
        ]
        if not matches:
            return None

        nearest = max(matches, key=lambda binding: _depth(binding.path))
        live = True if preset_exists is None else bool(preset_exists(nearest.preset_id))
        return BindingResolution(
            binding=nearest,
            live=live,
            own=nearest.path == normalized,
        )

    def bind(self, path: str | Path, preset_id: str) -> FolderBinding:
        binding = FolderBinding(
            normalize_path(path),
            _valid_preset_id(preset_id),
        )
        self._put(binding)
        return binding

    def unbind(self, path: str | Path) -> bool:
        try:
            normalized = normalize_path(path)
        except FolderBindingError:
            return False

        existing = next((b for b in self._items if b.path == normalized), None)
        if existing is None:
            return False

        self._items.remove(existing)
        return True

    def rebase(self, old: str | Path, new: str | Path) -> int:
        """Move rules at or under a renamed directory; returns how many moved."""
        try:
            old_path = normalize_path(old)
            new_path = normalize_path(new)
        except FolderBindingError:
            return 0
        if old_path == new_path:
            return 0

        moved = 0
        items: list[FolderBinding] = []
        for binding in self._items:
            rebased_path = rebase_text(binding.path, old_path, new_path)
            if rebased_path is not None:
                binding = FolderBinding(rebased_path, binding.preset_id)
                moved += 1
            existing = next((b for b in items if b.path == binding.path), None)
            if existing is not None:
                items.remove(existing)
            items.append(binding)
        if not moved:
            return 0

        self._items = items
        return moved

    def count_preset(self, preset_id: str) -> int:
        return sum(1 for binding in self._items if binding.preset_id == preset_id)

    def forget_preset(self, preset_id: str) -> int:
        """Drop every rule naming ``preset_id``; returns how many were removed."""
        kept = [binding for binding in self._items if binding.preset_id != preset_id]
        removed = len(self._items) - len(kept)
        self._items = kept
        return removed

    def _put(self, binding: FolderBinding) -> None:
        existing = next(
            (b for b in self._items if b.path == binding.path),
            None,
        )
        if existing is not None:
            self._items.remove(existing)
        self._items.append(binding)


__all__ = [
    "BindingResolution",
    "FolderBinding",
    "FolderBindingError",
    "FolderPresetBook",
    "is_under",
    "normalize_path",
    "single_line_path",
]
