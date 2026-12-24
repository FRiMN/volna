"""Build backend and release tool are locked and available offline.

Issue #120: hatchling, hatch-vcs and git-cliff used to be fetched from PyPI at
build or release time and stayed outside uv.lock, so uv audit did not cover them.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GIT_CLIFF_VERSION = "2.14.2"
LOCKED_TOOLS = {"hatchling", "hatch-vcs", "git-cliff"}


def _requirement_name(spec: str) -> str:
    match = re.match(r"[A-Za-z0-9_.-]+", spec)
    assert match is not None, spec

    return match.group(0).lower()


def _lock_packages() -> dict[str, dict[str, object]]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))

    return {package["name"]: package for package in lock["package"]}


def test_build_backend_and_release_tool_are_locked() -> None:
    packages = _lock_packages()

    for name in LOCKED_TOOLS:
        assert name in packages, f"{name} is missing from uv.lock"
    assert packages["git-cliff"]["version"] == GIT_CLIFF_VERSION


def test_build_backend_and_release_tool_are_dev_dependencies() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    build_names = {
        _requirement_name(requirement)
        for requirement in project["build-system"]["requires"]
    }
    dev = project["dependency-groups"]["dev"]
    dev_names = {_requirement_name(requirement) for requirement in dev}

    assert build_names == {"hatchling", "hatch-vcs"}
    assert build_names | {"git-cliff"} <= dev_names
    assert "git-cliff==2.14.2" in dev


def test_pinned_git_cliff_runs_through_uv() -> None:
    if shutil.which("uv") is None:
        pytest.skip("uv is not installed")

    result = subprocess.run(
        [
            "uv",
            "run",
            "--project",
            str(ROOT),
            "--frozen",
            "--no-sync",
            "--offline",
            "git-cliff",
            "--version",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"git-cliff {GIT_CLIFF_VERSION}"


def test_build_runs_offline_from_the_synced_environment(tmp_path: Path) -> None:
    if shutil.which("uv") is None:
        pytest.skip("uv is not installed")

    result = subprocess.run(
        [
            "uv",
            "build",
            "--no-build-isolation",
            "--offline",
            "--no-cache",
            "--out-dir",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=ROOT,
    )

    assert result.returncode == 0, result.stderr
    wheels = list(tmp_path.glob("volna-*.whl"))
    sdists = list(tmp_path.glob("volna-*.tar.gz"))
    assert wheels
    assert sdists
    with zipfile.ZipFile(wheels[0]) as archive:
        wheel_names = archive.namelist()
    assert any(
        name.endswith("volna/locale/en/LC_MESSAGES/volna.mo") for name in wheel_names
    )
    assert any(
        name.endswith("volna/locale/ru/LC_MESSAGES/volna.mo") for name in wheel_names
    )
    with tarfile.open(sdists[0]) as archive:
        names = archive.getnames()
    for suffix in (
        "/Makefile",
        "/src/volna/_version.py",
        "/data/io.github.frimn.volna.desktop",
        "/data/io.github.frimn.volna.metainfo.xml",
        "/locale/en/LC_MESSAGES/volna.mo",
        "/locale/ru/LC_MESSAGES/volna.po",
    ):
        assert any(name.endswith(suffix) for name in names), suffix

    from_sdist = tmp_path / "from-sdist"
    from_sdist.mkdir()
    result = subprocess.run(
        [
            "uv",
            "build",
            "--wheel",
            "--no-build-isolation",
            "--offline",
            "--no-cache",
            "--out-dir",
            str(from_sdist),
            str(sdists[0]),
        ],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=ROOT,
    )

    assert result.returncode == 0, result.stderr
    assert list(from_sdist.glob("volna-*.whl"))
