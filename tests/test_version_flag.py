"""The ``--version`` flag: a release check that needs no display (issue #114).

RELEASING.md §5 step 10 and §7 require ``volna --version`` to match the tag, so
the flag has to work where a GUI cannot: no X11/Wayland session, no window. The
contract is checked in a child process with ``DISPLAY`` and ``WAYLAND_DISPLAY``
removed — the same environment a packaging check runs in — because an import of
``volna.main`` inside this test would already have loaded GTK against whatever
display the test session has.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("DISPLAY", "WAYLAND_DISPLAY")
    }
    return subprocess.run(
        [sys.executable, "-m", "volna", *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=REPO,
        timeout=60,
    )


def test_version_prints_the_package_version_without_a_display() -> None:
    from volna.app_info import app_version

    result = _run(["--version"])

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == app_version()
    assert result.stderr == ""


def test_version_output_is_one_line_without_a_v_prefix() -> None:
    result = _run(["--version"])

    lines = result.stdout.splitlines()
    assert len(lines) == 1, f"expected one line, got {result.stdout!r}"
    assert not lines[0].startswith("v"), lines[0]
