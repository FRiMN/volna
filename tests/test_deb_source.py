"""Debian source package from a signed tag for OBS.

System tests on temporary repositories. They run the real ``invoke deb`` task
as a subprocess and check the observable result: the files of the source
package, their versions and what enters the orig and debian tarballs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def gpg_key(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, str]:
    if shutil.which("gpg") is None:
        pytest.skip("gpg is not installed")

    home = tmp_path_factory.mktemp("gnupg")
    os.chmod(home, 0o700)
    env = os.environ.copy()
    env["GNUPGHOME"] = str(home)
    result = subprocess.run(
        [
            "gpg",
            "--batch",
            "--passphrase",
            "",
            "--pinentry-mode",
            "loopback",
            "--quick-generate-key",
            "Volna Tests <test@volna.local>",
            "ed25519",
            "sign",
            "0",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    listing = subprocess.run(
        ["gpg", "--with-colons", "--list-secret-keys"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    fingerprints = [
        line.split(":")[9]
        for line in listing.stdout.splitlines()
        if line.startswith("fpr:")
    ]
    assert fingerprints, listing.stdout

    return str(home), fingerprints[0]


def _env(gpg_key: tuple[str, str]) -> dict[str, str]:
    env = os.environ.copy()
    env["GNUPGHOME"] = gpg_key[0]
    env["GIT_TERMINAL_PROMPT"] = "0"

    return env


def _run(
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    *,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    if check:
        assert result.returncode == 0, (
            f"{' '.join(command)} failed: {result.stdout}\n{result.stderr}"
        )

    return result


def _git(
    repo: Path,
    env: dict[str, str],
    *args: str,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    return _run(["git", *args], repo, env, check=check)


def _repo(
    tmp_path: Path,
    gpg_key: tuple[str, str],
    *,
    tag: str,
    debian_version: str,
    sign: bool = True,
) -> tuple[Path, dict[str, str]]:
    env = _env(gpg_key)
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(["git", "init", "-q", "-b", "main", str(repo)], tmp_path, env, check=True)
    _git(repo, env, "config", "user.email", "test@volna.local")
    _git(repo, env, "config", "user.name", "Volna Tests")
    _git(repo, env, "config", "user.signingkey", gpg_key[1])
    shutil.copy2(ROOT / "tasks.py", repo / "tasks.py")
    shutil.copy2(ROOT / ".gitignore", repo / ".gitignore")
    shutil.copytree(
        ROOT / "tasklib",
        repo / "tasklib",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copy2(ROOT / "Makefile", repo / "Makefile")
    shutil.copytree(ROOT / "debian", repo / "debian")
    shutil.copytree(
        ROOT / "src" / "volna",
        repo / "src" / "volna",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "_version.py"),
    )
    shutil.copytree(ROOT / "data", repo / "data")
    shutil.copytree(ROOT / "locale", repo / "locale")
    (repo / "debian" / "changelog").write_text(
        f"volna ({debian_version}) noble; urgency=medium\n\n"
        "  * Initial release candidate.\n\n"
        " -- Nikolay Volkov <freezemandix@ya.ru>  Sun, 20 Dec 2026 09:34:38 +0700\n",
        encoding="utf-8",
    )
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-qm", "feat(core): Initial source")
    if sign:
        _git(
            repo,
            env,
            "tag",
            "-s",
            "-u",
            gpg_key[1],
            "-m",
            f"Release {tag}",
            tag,
        )
    else:
        _git(repo, env, "tag", tag)
    return repo, env


def _deb(
    repo: Path,
    env: dict[str, str],
    *args: str,
) -> subprocess.CompletedProcess[str]:
    return _run([sys.executable, "-m", "invoke", "deb", *args], repo, env)


def test_deb_source_builds_rc_package(tmp_path: Path, gpg_key: tuple[str, str]) -> None:
    if shutil.which("dpkg-source") is None:
        pytest.skip("dpkg-source is not installed")
    if shutil.which("make") is None:
        pytest.skip("make is not installed")

    repo, env = _repo(
        tmp_path,
        gpg_key,
        tag="v0.1.0-rc.1",
        debian_version="0.1.0~rc.1-1",
    )
    result = _deb(repo, env)

    assert result.returncode == 0, result.stdout + result.stderr
    out = repo / "dist" / "debian"
    dsc = out / "volna_0.1.0~rc.1-1.dsc"
    orig = out / "volna_0.1.0~rc.1.orig.tar.gz"
    debian_tar = out / "volna_0.1.0~rc.1-1.debian.tar.gz"
    assert {dsc.name, orig.name, debian_tar.name} <= {
        path.name for path in out.iterdir()
    }
    text = dsc.read_text(encoding="utf-8")
    assert "Format: 3.0 (quilt)" in text
    assert "Source: volna" in text
    assert "Version: 0.1.0~rc.1-1" in text
    assert "Architecture: all" in text

    with tarfile.open(orig) as archive:
        names = archive.getnames()
    assert names
    assert all(
        name == "volna-0.1.0~rc.1" or name.startswith("volna-0.1.0~rc.1/")
        for name in names
    )
    assert "volna-0.1.0~rc.1/Makefile" in names
    assert not any("/debian" in name or name.endswith("/debian") for name in names)
    assert not any("/.git/" in name or name.endswith("/.git") for name in names)

    with tarfile.open(debian_tar) as archive:
        members = {member.name: member for member in archive.getmembers()}
    for name in (
        "debian/control",
        "debian/changelog",
        "debian/rules",
        "debian/copyright",
        "debian/source/format",
        "debian/volna.install",
    ):
        assert name in members, name
    assert members["debian/rules"].mode & 0o111

    extracted = tmp_path / "extracted"
    _run(["dpkg-source", "-x", str(dsc), str(extracted)], tmp_path, env, check=True)
    _run(
        ["make", "-f", "debian/rules", "override_dh_auto_install"],
        extracted,
        env,
        check=True,
    )
    for language in ("ru", "en"):
        assert (
            extracted
            / "debian"
            / "tmp"
            / "usr"
            / "share"
            / "locale"
            / language
            / "LC_MESSAGES"
            / "volna.mo"
        ).is_file()
    metadata = (
        extracted
        / "debian"
        / "tmp"
        / "usr"
        / "lib"
        / "python3"
        / "dist-packages"
        / "volna-0.1.0-rc.1.dist-info"
        / "METADATA"
    )
    assert "Version: 0.1.0-rc.1\n" in metadata.read_text(encoding="utf-8")


def test_deb_source_uses_the_stable_debian_version(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    if shutil.which("dpkg-source") is None:
        pytest.skip("dpkg-source is not installed")

    repo, env = _repo(tmp_path, gpg_key, tag="v0.2.0", debian_version="0.2.0-1")
    out = tmp_path / "out"
    result = _deb(repo, env, "--tag", "v0.2.0", "--output", str(out))

    assert result.returncode == 0, result.stdout + result.stderr
    assert (out / "volna_0.2.0-1.dsc").is_file()
    assert (out / "volna_0.2.0.orig.tar.gz").is_file()
    assert (out / "volna_0.2.0-1.debian.tar.gz").is_file()
    with tarfile.open(out / "volna_0.2.0.orig.tar.gz") as archive:
        names = archive.getnames()
    assert names and all(
        name == "volna-0.2.0" or name.startswith("volna-0.2.0/") for name in names
    )


def test_deb_source_refuses_mismatched_changelog(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    if shutil.which("dpkg-source") is None:
        pytest.skip("dpkg-source is not installed")

    repo, env = _repo(
        tmp_path,
        gpg_key,
        tag="v0.1.0-rc.2",
        debian_version="0.1.0~rc.1-1",
    )
    result = _deb(repo, env)

    assert result.returncode != 0
    assert "не совпадает с тегом" in result.stdout + result.stderr
    assert not (repo / "dist" / "debian").exists()


def test_deb_source_refuses_unsigned_tag(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    if shutil.which("dpkg-source") is None:
        pytest.skip("dpkg-source is not installed")

    repo, env = _repo(
        tmp_path,
        gpg_key,
        tag="v0.1.0-rc.1",
        debian_version="0.1.0~rc.1-1",
        sign=False,
    )
    result = _deb(repo, env)

    assert result.returncode != 0
    assert "подпись" in (result.stdout + result.stderr).lower()
    assert not (repo / "dist" / "debian").exists()


def test_deb_source_refuses_dirty_tree(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    if shutil.which("dpkg-source") is None:
        pytest.skip("dpkg-source is not installed")

    repo, env = _repo(
        tmp_path,
        gpg_key,
        tag="v0.1.0-rc.1",
        debian_version="0.1.0~rc.1-1",
    )
    (repo / "Makefile").write_text(
        (repo / "Makefile").read_text(encoding="utf-8") + "\n# dirty\n",
        encoding="utf-8",
    )
    result = _deb(repo, env)

    assert result.returncode != 0
    assert "рабочее дерево" in result.stdout + result.stderr
    assert not (repo / "dist" / "debian").exists()
