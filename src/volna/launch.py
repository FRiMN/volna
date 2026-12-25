"""Act on a listing entry: open it with the desktop or run it as a program.

The decision is made at activation time, not from the scanned listing: the
executable bit may have changed since the directory was read. A regular file
with an execute bit is started as a program (no terminal) only when its content
is executable too; data that merely carries the bit — every file on a typical
ntfs-3g/vfat mount — goes through its default application. Everything without
an execute bit is opened by its content type.

The program is started with exec, not through a shell command: its path is one
argv element and is never re-parsed. A text file without a shebang still ends up
in ``/bin/sh`` through the exec fallback, which is how the system runs such
files.

Running an executable is the user's decision here, not a sandbox: the child
inherits this process's environment and runs as the same user.
"""

from __future__ import annotations

import logging
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio, GLib  # noqa: E402

from .core import is_executable_mode  # noqa: E402
from .text import one_line  # noqa: E402

_LOG = logging.getLogger("volna.launch")

# A header is all the content type needs; the file may be gigabytes long and
# must not be read in full just to decide whether its execute bit means code.
_SNIFF_BYTES = 4096


class LaunchKind(Enum):
    OPENED = "opened"
    RAN = "ran"
    OPEN_FAILED = "open-failed"
    RUN_FAILED = "run-failed"


@dataclass(frozen=True, slots=True)
class LaunchResult:
    """What activation did; ``detail`` is for the log, not for the status bar."""

    kind: LaunchKind
    detail: str = ""


Launcher = Callable[[Path, Path], LaunchResult]
"""``(file, directory) -> result``: the seam tests replace."""

# A GSubprocess object must stay alive until its child is reaped; otherwise
# the handle is finalized and the exit status is never collected.
_CHILDREN: set[Gio.Subprocess] = set()


def activate(path: Path, directory: Path) -> LaunchResult:
    """Open ``path`` with its default application, or run it if executable."""
    try:
        mode = os.stat(path).st_mode
    except OSError as exc:
        _LOG.warning("cannot activate %s: %s", one_line(path), one_line(exc))
        return LaunchResult(LaunchKind.OPEN_FAILED, str(exc))

    if is_executable_mode(mode) and _has_executable_content(path):
        return run(path, directory)

    # A socket, FIFO or device is not something to hand to an application:
    # opening a FIFO, for instance, would block the main loop.
    if not stat.S_ISREG(mode):
        _LOG.warning("refusing to open a non-regular file: %s", one_line(path))
        return LaunchResult(LaunchKind.OPEN_FAILED, "not a regular file")

    return open_with_default_app(path)


def _has_executable_content(path: Path) -> bool:
    """Whether an x-bit file is code, not just data on a synthetic-mode mount.

    Permission bits on ntfs-3g, vfat, exfat and network mounts often claim that
    every regular file is executable. Running such a file hands it to the
    exec fallback, so a video ends up in ``/bin/sh`` and prints a syntax error.
    Content speaks for itself: native executables and scripts/text may run,
    other readable data is opened by its application. If the header cannot be
    read, the x-bit is trusted: an execute-only program is legitimate.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as exc:
        _LOG.info(
            "cannot read the header of %s, trusting its execute bit: %s",
            one_line(path),
            one_line(exc),
        )
        return True

    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return True

        header = os.read(fd, _SNIFF_BYTES)
    except OSError as exc:
        _LOG.info(
            "cannot read the header of %s, trusting its execute bit: %s",
            one_line(path),
            one_line(exc),
        )
        return True
    finally:
        os.close(fd)

    return _header_is_executable(header)


def _header_is_executable(header: bytes) -> bool:
    """Whether a bounded prefix describes a program or a script.

    The type is guessed from content only: a native executable named ``.webm``
    is still an executable, and a video named ``.sh`` is still data. Text
    covers scripts without a shebang, which the owner's rule still runs through
    the shell fallback; an empty file is the same zero-length script as before.
    """
    if not header:
        return True

    content_type, _uncertain = Gio.content_type_guess(None, header)
    if content_type.startswith("text/"):
        return True

    return any(
        Gio.content_type_is_a(content_type, executable_type)
        for executable_type in (
            "application/x-executable",
            "application/x-sharedlib",
            "application/x-ms-dos-executable",
        )
    )


def open_with_default_app(path: Path) -> LaunchResult:
    """Open ``path`` through the desktop's default application."""
    uri = Gio.File.new_for_path(os.fspath(path)).get_uri()
    try:
        launched = _launch_uri(uri)
    except GLib.Error as exc:
        _LOG.warning("cannot open %s: %s", one_line(path), one_line(exc.message))
        return LaunchResult(LaunchKind.OPEN_FAILED, exc.message)

    if not launched:
        _LOG.warning("no default application for %s", one_line(path))
        return LaunchResult(LaunchKind.OPEN_FAILED, "no default application")

    _LOG.info("opened %s", one_line(path))
    return LaunchResult(LaunchKind.OPENED)


def run(path: Path, directory: Path) -> LaunchResult:
    """Start the executable ``path`` with ``directory`` as its working directory.

    The path is one argv element, so no shell command is built from it; a text
    file without a shebang is still interpreted by ``/bin/sh`` through the exec
    fallback. There is no terminal, so a command-line program's output is lost.
    """
    if not path.is_absolute():
        _LOG.warning("refusing to run a relative path: %s", one_line(path))
        return LaunchResult(LaunchKind.RUN_FAILED, "not an absolute path")

    # With neither STDIN_PIPE nor STDIN_INHERIT, GSubprocess connects stdin to
    # /dev/null: a command-line program must not consume the file manager's
    # keystrokes.
    launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.NONE)
    launcher.set_cwd(os.fspath(directory))
    try:
        process = launcher.spawnv([os.fspath(path)])
    except GLib.Error as exc:
        _LOG.warning(
            "cannot run %s in %s: %s",
            one_line(path),
            one_line(directory),
            one_line(exc.message),
        )
        return LaunchResult(LaunchKind.RUN_FAILED, exc.message)

    _CHILDREN.add(process)
    process.wait_check_async(None, _on_child_exit)
    _LOG.info("ran %s (cwd %s)", one_line(path), one_line(directory))
    return LaunchResult(LaunchKind.RAN)


def _launch_uri(uri: str) -> bool:
    """Thin Gio call, kept separate so tests can replace the desktop."""
    return bool(Gio.AppInfo.launch_default_for_uri(uri, None))


def _on_child_exit(process: Gio.Subprocess, result: Gio.AsyncResult) -> None:
    _CHILDREN.discard(process)
    try:
        process.wait_check_finish(result)
    except GLib.Error as exc:
        # A program may legitimately exit non-zero; this is a debug trace, not
        # a failure of the launch itself.
        _LOG.info(
            "child %s stopped: %s",
            process.get_identifier(),
            one_line(exc.message),
        )
