"""Debian source package (.dsc) from a signed tag for OBS.

The upstream tree comes from the tag, ``debian/`` comes from the clean
working tree. The package version follows RELEASING.md §2: ``vX.Y.Z`` becomes
``X.Y.Z-1`` and ``vX.Y.Z-rc.N`` becomes ``X.Y.Z~rc.N-1``.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path

from .artifacts import (
    _check_clean_tree,
    _resolve_tag,
    _run,
    _tag_epoch,
    _verify_tag,
    _write_archive,
)
from .release import TAG_RE, _release_fail, _release_root

DEFAULT_OUTPUT = Path("dist") / "debian"


def _debian_version(tag):
    match = TAG_RE.match(tag)
    if match is None:
        _release_fail(f"некорректный тег: {tag}")
    version = f"{match.group('major')}.{match.group('minor')}.{match.group('patch')}"
    rc = match.group("rc")
    if rc is not None:
        version += f"~rc.{rc}"
    return f"{version}-1"


def _upstream_version(debian_version):
    return debian_version.rsplit("-", 1)[0]


def _changelog_version(root):
    path = root / "debian" / "changelog"
    if not path.is_file():
        _release_fail("debian/changelog не найден")
    first_line = path.read_text(encoding="utf-8").splitlines()[0]
    match = re.match(r"^volna \(([^)]+)\) ", first_line)
    if match is None:
        _release_fail("debian/changelog: первая строка не содержит пакет и версию")
    return match.group(1)


def _copy_atomically(source, destination):
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", dir=destination.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        shutil.copyfile(source, temporary)
        os.chmod(temporary, 0o644)
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def _copy_tree(source, destination):
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination, copy_function=shutil.copy2)


def _build_source(root, tag, debian_version, output_dir):
    upstream = _upstream_version(debian_version)
    top = f"volna-{upstream}"
    orig_name = f"volna_{upstream}.orig.tar.gz"
    expected = (
        f"volna_{debian_version}.dsc",
        orig_name,
        f"volna_{debian_version}.debian.tar.gz",
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(
        prefix=".deb-source-", dir=output_dir.parent
    ) as temp:
        work = Path(temp) / "build"
        work.mkdir()
        orig = work / orig_name
        _write_archive(root, tag, orig, top=top, exclude=("debian",))
        _run(
            [
                "tar",
                "--extract",
                "--file",
                str(orig),
                "--directory",
                str(work),
            ],
            work,
        )
        _copy_tree(root / "debian", work / top / "debian")

        env = os.environ.copy()
        env["LC_ALL"] = "C"
        env["SOURCE_DATE_EPOCH"] = str(_tag_epoch(root, tag))
        _run(["dpkg-source", "-b", "-Zgzip", top], work, env=env)

        artifacts = []
        for name in expected:
            produced = work / name
            if not produced.is_file():
                _release_fail(f"dpkg-source не создал {name}")
            destination = output_dir / name
            _copy_atomically(produced, destination)
            artifacts.append(destination)
        return artifacts


def run_deb(tag=None, output=None):
    """Собрать Debian-исходник (.dsc) из подписанного тега для OBS."""
    root = _release_root()
    _check_clean_tree(root)
    tag = _resolve_tag(root, tag)
    _verify_tag(root, tag)
    debian_version = _debian_version(tag)
    changelog_version = _changelog_version(root)
    if changelog_version != debian_version:
        _release_fail(
            f"debian/changelog: версия {changelog_version} не совпадает с тегом "
            f"{tag} (ожидается {debian_version})"
        )
    if shutil.which("dpkg-source") is None:
        _release_fail("dpkg-source не найден: установите dpkg-dev")

    output_dir = Path(output) if output else root / DEFAULT_OUTPUT
    if not output_dir.is_absolute():
        output_dir = root / output_dir
    for artifact in _build_source(root, tag, debian_version, output_dir):
        print(f"Артефакт: {artifact}")
