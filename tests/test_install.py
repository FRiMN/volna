"""Install interface for packagers: PREFIX/DESTDIR, tree contents and version.

Issue #116: a release source tree has no ``.git`` and packagers build offline
with the system Python. The test copies the install inputs without ``.git`` or
``_version.py`` and runs only ``make install`` with a minimal PATH, so ``uv``
and the development environment are not available.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP_ID = "io.github.frimn.volna"
ICON_SIZES = (16, 32, 48, 64, 128, 256, 512)
SYSTEM_PYTHON = Path("/usr/bin/python3")


def _source(tmp_path: Path, *, version_file: str | None = None) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    shutil.copy2(ROOT / "Makefile", source / "Makefile")
    shutil.copytree(
        ROOT / "src" / "volna",
        source / "src" / "volna",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_version.py"),
    )
    shutil.copytree(ROOT / "data", source / "data")
    shutil.copytree(ROOT / "locale", source / "locale")
    if version_file is not None:
        (source / "src" / "volna" / "_version.py").write_text(
            version_file,
            encoding="utf-8",
        )

    return source


def _make_install(
    source: Path,
    dest: Path,
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    if shutil.which("make") is None:
        pytest.skip("make is not installed")
    if not SYSTEM_PYTHON.is_file():
        pytest.skip("/usr/bin/python3 is not installed")

    run_env = {"PATH": "/usr/bin:/bin", "HOME": str(source.parent)}
    if env:
        run_env.update(env)

    return subprocess.run(
        [
            "make",
            "install",
            "PREFIX=/usr",
            f"DESTDIR={dest}",
        ],
        cwd=source,
        env=run_env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _files(root: Path) -> set[str]:
    return {
        path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()
    }


def _expected_tree(source: Path, version: str) -> set[str]:
    package_files = {
        f"usr/lib/python3/dist-packages/volna/{path.relative_to(source / 'src' / 'volna').as_posix()}"
        for path in (source / "src" / "volna").rglob("*")
        if path.is_file()
    }
    metadata = f"usr/lib/python3/dist-packages/volna-{version}.dist-info/METADATA"
    data = {
        f"usr/share/applications/{APP_ID}.desktop",
        f"usr/share/metainfo/{APP_ID}.metainfo.xml",
        *(
            f"usr/share/icons/hicolor/{size}x{size}/apps/{APP_ID}.png"
            for size in ICON_SIZES
        ),
        *(
            f"usr/share/locale/{path.relative_to(source / 'locale').as_posix()}"
            for path in (source / "locale").rglob("*.mo")
        ),
    }

    return package_files | data | {"usr/bin/volna", metadata}


def _installed_version(
    dest: Path,
    tmp_path: Path,
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "PYTHONPATH": str(dest / "usr" / "lib" / "python3" / "dist-packages"),
    }
    return subprocess.run(
        [str(dest / "usr" / "bin" / "volna"), "--version"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_install_stages_the_tree_and_uses_the_archive_version(tmp_path: Path) -> None:
    version = "1.4.0-rc.1"
    source = _source(tmp_path)
    before = _files(source)
    dest = tmp_path / "dest"

    result = _make_install(
        source,
        dest,
        env={"SETUPTOOLS_SCM_PRETEND_VERSION": version},
    )
    assert result.returncode == 0, result.stdout + result.stderr

    assert _files(dest) == _expected_tree(source, version)
    assert _files(source) == before

    launcher = dest / "usr" / "bin" / "volna"
    assert launcher.read_text(encoding="utf-8").splitlines()[0] == "#!/usr/bin/python3"
    assert os.access(launcher, os.X_OK)
    metadata = (
        dest
        / "usr"
        / "lib"
        / "python3"
        / "dist-packages"
        / f"volna-{version}.dist-info"
        / "METADATA"
    )
    assert f"Version: {version}\n" in metadata.read_text(encoding="utf-8")

    installed = _installed_version(dest, tmp_path)
    assert installed.returncode == 0, installed.stderr
    assert installed.stdout == f"{version}\n"
    assert installed.stderr == ""

    for path in dest.rglob("*"):
        if path.is_file():
            assert path.stat().st_mode & 0o022 == 0, path


def test_install_reads_the_generated_version_file_from_the_sdist(
    tmp_path: Path,
) -> None:
    version = "2.3.0"
    source = _source(
        tmp_path,
        version_file=f"__version__ = version = '{version}'\n",
    )
    dest = tmp_path / "dest"

    result = _make_install(source, dest)
    assert result.returncode == 0, result.stdout + result.stderr

    installed = _installed_version(dest, tmp_path)
    assert installed.returncode == 0, installed.stderr
    assert installed.stdout == f"{version}\n"
    assert installed.stderr == ""


def test_install_without_a_version_refuses_instead_of_installing_zero(
    tmp_path: Path,
) -> None:
    source = _source(tmp_path)
    dest = tmp_path / "dest"

    result = _make_install(source, dest)

    assert result.returncode != 0
    assert "version" in (result.stdout + result.stderr).lower()
    assert not dest.exists()


def test_install_installs_the_compiled_catalogs(tmp_path: Path) -> None:
    version = "1.4.0"
    source = _source(tmp_path)
    dest = tmp_path / "dest"

    result = _make_install(
        source,
        dest,
        env={"SETUPTOOLS_SCM_PRETEND_VERSION": version},
    )
    assert result.returncode == 0, result.stdout + result.stderr

    for language in ("ru", "en"):
        catalog = (
            dest / "usr" / "share" / "locale" / language / "LC_MESSAGES" / "volna.mo"
        )
        assert catalog.is_file(), catalog

    for language, locale, translated in (
        ("en", "en_US.UTF-8", "About"),
        ("ru", "ru_RU.UTF-8", "О программе"),
    ):
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path),
            "PYTHONPATH": str(dest / "usr" / "lib" / "python3" / "dist-packages"),
            "VOLNA_LOCALEDIR": str(dest / "usr" / "share" / "locale"),
            "LC_ALL": locale,
            "LANGUAGE": language,
        }
        result = subprocess.run(
            [
                str(SYSTEM_PYTHON),
                "-c",
                (
                    "import volna.i18n as i; "
                    f"assert i.language() == {language!r}; "
                    "print(i._('About'))"
                ),
            ],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == translated
