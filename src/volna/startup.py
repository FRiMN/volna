"""Which directory the application opens in (product/startup-directory.md).

Pure: the stored choice and path come from ``settings.json`` and are untrusted,
so both are checked before a window is created. A missing or unusable directory
means home — a deleted folder or a hand-edited file must not stop startup.
"""

from __future__ import annotations

from pathlib import Path

from .display import StartupDirectory


def startup_path(
    mode: StartupDirectory, stored: str | None, *, home: Path | None = None
) -> Path:
    """Resolve the first window's directory from a stored document.

    ``home`` is injectable so a test does not depend on this machine's user.
    """
    fallback = home if home is not None else Path.home()
    if mode is not StartupDirectory.LAST or not stored:
        return fallback

    # The check touches the filesystem, so it belongs inside the guard too:
    # ``is_dir()`` passes ENOENT, ENOTDIR, EBADF and ELOOP through as a result
    # but raises the rest (EACCES, ESTALE, EIO, ENAMETOOLONG).
    try:
        path = Path(stored)
        if not path.is_absolute() or not path.is_dir():
            return fallback
    except (OSError, ValueError):
        return fallback

    return path
