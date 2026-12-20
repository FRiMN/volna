"""Bounded reads of small regular files from user and shared directories.

A config, state or cache file is foreign input even when it sits in our own
directory: it can be a FIFO, a device, a symlink to one or an enormous file
(R-DECODE, R-SHARED-STORE). ``O_NONBLOCK`` keeps ``open()`` from waiting for
a writer, ``fstat`` after opening rejects a non-regular descriptor, and the
read is bounded before decoding.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path


def read_small_text(
    path: Path,
    limit: int,
    *,
    errors: str = "strict",
) -> tuple[str | None, str | None]:
    """Read text from a regular file no larger than ``limit`` bytes.

    Returns ``(text, None)``, or ``(None, reason)`` where reason is one of
    ``missing``, ``not_regular``, ``too_large``, ``not_utf8`` or
    ``unreadable``. ``errors`` is passed to ``bytes.decode``.
    """
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "unreadable"

    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            return None, "not_regular"
        if info.st_size > limit:
            return None, "too_large"

        chunks: list[bytes] = []
        remaining = limit + 1
        while remaining > 0:
            chunk = os.read(descriptor, remaining)
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    except OSError:
        return None, "unreadable"
    finally:
        os.close(descriptor)

    data = b"".join(chunks)
    if len(data) > limit:
        return None, "too_large"

    try:
        return data.decode("utf-8", errors=errors), None
    except UnicodeDecodeError:
        return None, "not_utf8"
