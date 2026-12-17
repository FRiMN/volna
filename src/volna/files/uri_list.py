"""Exchange formats of the system clipboard and foreign drags.

``text/uri-list`` is the file-list format (RFC 2483); ``text/plain`` is the
lossy fallback for targets that can only paste text; the GNOME and KDE markers
tell another file manager whether the set was copied or cut. The parsers are
the trust boundary for foreign data: only local ``file:`` URIs are accepted,
input is bounded, and paths are normalized and deduplicated before the
transfer engine sees them.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote_to_bytes, urlsplit

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio  # noqa: E402

URI_LIST_MIME = "text/uri-list"
TEXT_MIME = "text/plain;charset=utf-8"
GNOME_CLIPBOARD_MIME = "x-special/gnome-copied-files"
KDE_CUT_MIME = "application/x-kde-cutselection"

MAX_TEXT_BYTES = 1024 * 1024
MAX_ENTRIES = 10_000

_BAD_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")


@dataclass(frozen=True, slots=True)
class ParsedPaths:
    """A local-path set read from a foreign format, with what was dropped."""

    paths: tuple[Path, ...]
    ignored: int = 0
    error: str | None = None


@dataclass(frozen=True, slots=True)
class GnomeCopied:
    """The GNOME clipboard format: a copy/cut flag and the URI list."""

    cut: bool
    paths: tuple[Path, ...]
    ignored: int = 0
    error: str | None = None


def encode_uri_list(paths: Sequence[Path]) -> str:
    """Render paths as RFC 2483 lines, each terminated by CRLF."""
    lines = [_file_uri(path) for path in paths]
    if not lines:
        return ""
    return "\r\n".join(lines) + "\r\n"


def parse_uri_list(data: bytes | str) -> ParsedPaths:
    """Read local paths from a ``text/uri-list`` payload."""
    text, error = _decode_text(data)
    if text is None:
        return ParsedPaths((), error=error)
    return _parse_uri_lines(_lines(text))


def encode_gnome_copied_files(paths: Sequence[Path], *, cut: bool) -> str:
    """The de-facto clipboard format read by Nautilus and Thunar."""
    lines = ["cut" if cut else "copy", *(_file_uri(path) for path in paths)]
    return "\n".join(lines)


def parse_gnome_copied_files(data: bytes | str) -> GnomeCopied | None:
    """Read the GNOME clipboard format; ``None`` when the header is absent."""
    text, error = _decode_text(data)
    if text is None:
        return None

    lines = _lines(text)
    if not lines:
        return None
    header = lines[0].strip()
    if header not in ("copy", "cut"):
        return None

    parsed = _parse_uri_lines(lines[1:])
    return GnomeCopied(
        cut=header == "cut",
        paths=parsed.paths,
        ignored=parsed.ignored,
        error=parsed.error,
    )


def encode_kde_cut(cut: bool) -> str:
    """The value KIO expects in ``application/x-kde-cutselection``."""
    return "1" if cut else "0"


def read_kde_cut(data: bytes | str) -> bool | None:
    """Whether KIO marked the clipboard as cut; ``None`` for an unknown value."""
    text, error = _decode_text(data)
    if text is None or error is not None:
        return None
    value = text.strip("\x00 \t\r\n")
    if value.startswith("1"):
        return True
    if value.startswith("0"):
        return False
    return None


def text_paths(paths: Sequence[Path]) -> str:
    """Absolute paths for a target that only pastes text."""
    return "\n".join(os.fspath(path) for path in paths)


def text_names(names: Iterable[str]) -> str:
    """Base names for the «Копировать имя» action, one per line."""
    return "\n".join(names)


def _file_uri(path: Path) -> str:
    absolute = Path(os.path.abspath(os.fspath(path)))
    return str(Gio.File.new_for_path(os.fspath(absolute)).get_uri())


def _decode_text(data: bytes | str) -> tuple[str | None, str | None]:
    if isinstance(data, bytes):
        if len(data) > MAX_TEXT_BYTES:
            return None, "the payload is too large"
        try:
            return data.decode("utf-8"), None
        except UnicodeDecodeError:
            return None, "the payload is not UTF-8"

    try:
        size = len(data.encode("utf-8"))
    except UnicodeEncodeError:
        return None, "the payload is not UTF-8"
    if size > MAX_TEXT_BYTES:
        return None, "the payload is too large"
    return data, None


def _lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _parse_uri_lines(lines: Iterable[str]) -> ParsedPaths:
    paths: list[Path] = []
    seen: set[Path] = set()
    ignored = 0

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue

        path = _local_path(line)
        if path is None:
            ignored += 1
            continue
        if path in seen:
            ignored += 1
            continue
        if len(paths) >= MAX_ENTRIES:
            return ParsedPaths((), ignored, "too many entries")

        seen.add(path)
        paths.append(path)

    return ParsedPaths(tuple(paths), ignored)


def _local_path(uri: str) -> Path | None:
    """One local file URI as a normalized path, or ``None`` to ignore it."""
    try:
        parts = urlsplit(uri)
    except ValueError:
        return None

    if parts.scheme.lower() != "file":
        return None
    if parts.netloc.lower() not in ("", "localhost"):
        return None
    if parts.query or parts.fragment or not parts.path.startswith("/"):
        return None

    raw = bytearray()
    segments = parts.path.split("/")
    for index, segment in enumerate(segments):
        if index:
            raw.extend(b"/")
        if _BAD_PERCENT.search(segment):
            return None
        decoded = unquote_to_bytes(segment)
        # A slash cannot be part of a POSIX file name; %2F would silently
        # change the path structure when decoded.
        if b"/" in decoded or b"\x00" in decoded:
            return None
        raw.extend(decoded)

    try:
        path = Path(os.path.normpath(os.fsdecode(bytes(raw))))
    except (UnicodeDecodeError, ValueError):
        return None

    if not path.is_absolute() or path == path.parent:
        return None
    return path
