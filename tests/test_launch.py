"""Acting on a listing entry: default-app open versus direct execution.

These tests do not need a display: Gio is enough. The successful run is a real
child process, because the contract that matters is that the program starts in
the directory the user is looking at.
"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import time
from pathlib import Path

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gio", "2.0")

from volna import launch  # noqa: E402
from volna.launch import LaunchKind  # noqa: E402


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)

    return False


def test_activate_runs_an_executable_in_the_listed_directory(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "where"
    script = tmp_path / "run.sh"
    script.write_text(
        f"#!/bin/sh\npwd > {shlex.quote(str(marker))}\n", encoding="utf-8"
    )
    script.chmod(0o755)

    result = launch.activate(script, tmp_path)

    assert result.kind is LaunchKind.RAN
    assert _wait_until(marker.exists), "the executable did not start"
    assert Path(marker.read_text(encoding="utf-8").strip()).resolve() == (
        tmp_path.resolve()
    )


def test_a_text_executable_without_a_shebang_runs_through_the_fallback(
    tmp_path: Path,
) -> None:
    marker = tmp_path / "fallback"
    script = tmp_path / "plain"
    script.write_text(f"echo fallback > {shlex.quote(str(marker))}\n", encoding="utf-8")
    script.chmod(0o755)

    result = launch.activate(script, tmp_path)

    assert result.kind is LaunchKind.RAN
    assert _wait_until(marker.exists), "the exec fallback did not start /bin/sh"
    assert marker.read_text(encoding="utf-8").strip() == "fallback"


def test_an_execute_bit_on_a_data_file_opens_it_instead_of_running(
    tmp_path: Path, monkeypatch
) -> None:
    from gi.repository import Gio

    video = tmp_path / "clip.webm"
    video.write_bytes(b"\x1aE\xdf\xa3" + b"\x00" * 64)
    video.chmod(0o777)
    uris: list[str] = []
    monkeypatch.setattr(launch, "_launch_uri", lambda uri: uris.append(uri) or True)
    monkeypatch.setattr(
        launch,
        "run",
        lambda *_args: pytest.fail("a data file must not be executed"),
    )

    result = launch.activate(video, tmp_path)

    assert result.kind is LaunchKind.OPENED
    assert uris == [Gio.File.new_for_path(str(video)).get_uri()]


def test_a_native_executable_still_runs(tmp_path: Path) -> None:
    source = shutil.which("true")
    if source is None:
        pytest.skip("no true binary to copy")
    executable = tmp_path / "true"
    shutil.copy2(source, executable)
    executable.chmod(0o755)

    assert launch.activate(executable, tmp_path).kind is LaunchKind.RAN


def test_content_decides_before_the_file_name(tmp_path: Path) -> None:
    source = shutil.which("true")
    if source is None:
        pytest.skip("no true binary to copy")
    executable = tmp_path / "clip.webm"
    shutil.copy2(source, executable)
    executable.chmod(0o755)

    assert launch.activate(executable, tmp_path).kind is LaunchKind.RAN


def test_activate_opens_a_plain_file_with_its_default_application(
    tmp_path: Path, monkeypatch
) -> None:
    from gi.repository import Gio

    note = tmp_path / "note.txt"
    note.write_text("x", encoding="utf-8")
    uris: list[str] = []
    monkeypatch.setattr(launch, "_launch_uri", lambda uri: uris.append(uri) or True)

    result = launch.activate(note, tmp_path)

    assert result.kind is LaunchKind.OPENED
    assert uris == [Gio.File.new_for_path(str(note)).get_uri()]


def test_a_missing_default_application_is_reported(tmp_path: Path, monkeypatch) -> None:
    note = tmp_path / "note.unknown"
    note.write_text("x", encoding="utf-8")
    monkeypatch.setattr(launch, "_launch_uri", lambda _uri: False)

    result = launch.activate(note, tmp_path)

    assert result.kind is LaunchKind.OPEN_FAILED
    assert result.detail


def test_a_special_file_is_not_handed_to_an_application(tmp_path: Path) -> None:
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)

    result = launch.activate(fifo, tmp_path)

    assert result.kind is LaunchKind.OPEN_FAILED
    assert "regular" in result.detail


def test_a_control_character_in_a_name_cannot_forge_a_log_line(
    tmp_path: Path, caplog, monkeypatch
) -> None:
    weird = tmp_path / "evil\nline"
    weird.write_text("x", encoding="utf-8")
    monkeypatch.setattr(launch, "_launch_uri", lambda _uri: False)

    with caplog.at_level(logging.WARNING, logger="volna.launch"):
        result = launch.activate(weird, tmp_path)

    assert result.kind is LaunchKind.OPEN_FAILED
    message = caplog.records[-1].getMessage()
    assert "\n" not in message
    assert "\\x0a" in message


def test_run_refuses_a_relative_path(tmp_path: Path) -> None:
    result = launch.run(Path("run.sh"), tmp_path)

    assert result.kind is LaunchKind.RUN_FAILED
    assert "absolute" in result.detail
