"""The fixed «Места» registry: the entry points of the left panel.

The panel's order is product policy, not user data: the home folder and the
XDG user directories that exist on this machine always appear in the same
order. The trash is not a place here: the rail already has its own shortcut,
and duplicating it in the panel would break the «no repeated locations» rule.
``settings.json`` only hides entries (:class:`volna.display.PlacesState`); it
never reorders them (design/decisions/panels/places.md).

Labels are the resolved directory names, so a localized or custom
``user-dirs.dirs`` names a row the way the desktop names the directory. The
file is user data: a missing, unreadable or malformed line degrades to the
English fallback names instead of raising (R-BOUNDARY, R-RECOVER).

Pure, no GTK: tests resolve places from a temporary home without a display.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG

HOME_LABEL = "Домашняя папка"

# ``user-dirs.dirs`` is a handful of lines; anything larger is not that file.
_MAX_USER_DIRS_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class PlaceGroup:
    """An optional group of rows below the places, toggled in the settings."""

    id: str
    label: str
    empty_hint: str


# The fixed group order; the settings only switch groups on and off.
PLACE_GROUPS: tuple[PlaceGroup, ...] = (
    PlaceGroup("bookmarks", "Закладки", "Закладок пока нет"),
    PlaceGroup("devices", "Устройства", "Нет доступных устройств"),
    PlaceGroup("network", "Сеть", "Нет подключённых сетевых расположений"),
)

PLACE_GROUP_IDS: tuple[str, ...] = tuple(group.id for group in PLACE_GROUPS)

# (place id, XDG user-dir key, fallback directory name) in panel order. The
# order is the product order from design/spec/04-components.md §5; it is not
# derived from the user-dirs file, which lists its keys in any order.
_XDG_PLACES: tuple[tuple[str, str, str], ...] = (
    ("desktop", "XDG_DESKTOP_DIR", "Desktop"),
    ("documents", "XDG_DOCUMENTS_DIR", "Documents"),
    ("downloads", "XDG_DOWNLOAD_DIR", "Downloads"),
    ("music", "XDG_MUSIC_DIR", "Music"),
    ("pictures", "XDG_PICTURES_DIR", "Pictures"),
    ("videos", "XDG_VIDEOS_DIR", "Videos"),
    ("public", "XDG_PUBLICSHARE_DIR", "Public"),
    ("templates", "XDG_TEMPLATES_DIR", "Templates"),
)

# $HOME or ${HOME}, but not the prefix of another variable name: a malformed
# ``$HOMEDIR`` must not resolve to a path inside the home folder.
_HOME_TOKEN = re.compile(r"\$\{HOME\}|\$HOME(?![A-Za-z0-9_])")

# Every id a stored hidden list may name, in panel order.
PLACE_IDS: tuple[str, ...] = ("home",) + tuple(
    place_id for place_id, _key, _fallback in _XDG_PLACES
)


@dataclass(frozen=True, slots=True)
class Place:
    """One row of «Места»: a stable id, the label and where it navigates.

    ``summary`` overrides the default tooltip (label plus path) for rows whose
    source has something more useful to say, such as free space on a volume.
    """

    id: str
    label: str
    path: Path
    icon: str
    summary: str | None = None


@dataclass(frozen=True, slots=True)
class VolumePlace:
    """A removable volume with no mount point: the row mounts it on click.

    Unlike :class:`Place` it has no path yet, so the panel reports
    ``volume_id`` to its mount callback instead of navigating.
    """

    id: str
    label: str
    volume_id: str
    summary: str
    icon: str = "drive"


PlaceRow = Place | VolumePlace
"""A row of «Места»: a location to open, or a volume that mounts first."""


def read_places(
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> tuple[Place, ...]:
    """Resolve the registry for this machine, in the fixed panel order.

    ``home`` and ``environ`` are injectable for tests. A directory that does
    not exist is left out: a row that cannot be opened is worse than no row.
    Paths repeated by ``user-dirs.dirs`` (or pointing at the home folder
    itself) appear once, at the first place that claims them.
    """
    env = os.environ if environ is None else environ
    home_dir = Path(home) if home is not None else _home_from(env)
    home_dir = _normalize(home_dir) or home_dir

    places: list[Place] = [Place("home", HOME_LABEL, home_dir, "home")]
    seen = {home_dir}
    user_dirs = _read_user_dirs(_user_dirs_file(home_dir, env), home_dir)
    for place_id, key, fallback in _XDG_PLACES:
        path = user_dirs.get(key)
        if path is None:
            path = _normalize(home_dir / fallback)
        if path is None or path in seen or not _is_dir(path):
            continue

        seen.add(path)
        places.append(Place(place_id, path.name or str(path), path, "folder"))

    return tuple(places)


def _home_from(environ: Mapping[str, str]) -> Path:
    """The home the injected environment names, or the process home."""
    value = environ.get("HOME")
    return Path(value) if value else Path.home()


def _user_dirs_file(home: Path, environ: Mapping[str, str]) -> Path:
    """``$XDG_CONFIG_HOME/user-dirs.dirs`` or ``~/.config/user-dirs.dirs``."""
    base = environ.get("XDG_CONFIG_HOME")
    # The XDG spec ignores a relative base directory: it would make the
    # lookup depend on the current directory.
    if base and Path(base).is_absolute():
        return Path(base) / "user-dirs.dirs"

    return home / ".config" / "user-dirs.dirs"


def _read_user_dirs(path: Path, home: Path) -> dict[str, Path]:
    """Parse the keys we know from ``user-dirs.dirs``; bad lines are skipped."""
    data = _read_small_regular_file(path, _MAX_USER_DIRS_BYTES)
    if data is None:
        return {}

    text = data.decode("utf-8", errors="replace")
    wanted = {key for _place_id, key, _fallback in _XDG_PLACES}
    result: dict[str, Path] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        key, separator, raw = stripped.partition("=")
        if not separator or key.strip() not in wanted:
            continue

        parsed = _parse_user_dir(raw, home)
        if parsed is not None:
            result[key.strip()] = parsed

    return result


def _parse_user_dir(raw: str, home: Path) -> Path | None:
    """One value of ``user-dirs.dirs``: a quoted absolute path under ``$HOME``."""
    value = raw.strip()
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    value = _HOME_TOKEN.sub(str(home), value)
    # The spec allows only $HOME expansion and absolute paths; a relative or
    # shell-expanded value is not a directory we can trust.
    if not value.startswith("/"):
        return None

    return _normalize(Path(value))


def _read_small_regular_file(path: Path, limit: int) -> bytes | None:
    """Read a regular file up to ``limit`` bytes, or ``None`` when unusable.

    ``user-dirs.dirs`` is user data on a shared boundary: a FIFO at that path
    must not block startup in ``open()``, and an oversized file must not be
    buffered into memory (R-DECODE, R-BOUNDARY). ``fstat`` after the open
    closes the race between checking the path and reading the descriptor, and
    ``O_NONBLOCK`` makes a FIFO open without waiting for a writer.
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return None

    try:
        info = os.fstat(descriptor)
        if not S_ISREG(info.st_mode) or info.st_size > limit:
            return None

        chunks: list[bytes] = []
        remaining = limit + 1
        while remaining > 0:
            chunk = os.read(descriptor, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    except OSError:
        return None
    finally:
        os.close(descriptor)

    data = b"".join(chunks)
    if len(data) > limit:
        return None

    return data


def _normalize(path: Path) -> Path | None:
    try:
        return Path(os.path.normpath(path))
    except (OSError, ValueError):
        return None


def _is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except (OSError, ValueError):
        return False
