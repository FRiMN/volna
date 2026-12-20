"""Release task: version from commits, changelog, signed tag and push.

These are system tests on temporary git repositories (issue #111). They run
the real ``invoke release`` task as a subprocess against a local bare origin
and a throwaway GPG key, so the observable result is the repository state:
commits, tags, CHANGELOG.md, metainfo and what reached origin.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
METAINFO = Path("data") / "io.github.frimn.volna.metainfo.xml"


@pytest.fixture(scope="module")
def gpg_key(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, str]:
    """A throwaway signing key: the task must sign the tag without the real key."""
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
        timeout=300,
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


def _init_repo(
    tmp_path: Path,
    gpg_key: tuple[str, str],
    *,
    metainfo: bool = True,
) -> tuple[Path, Path, dict[str, str]]:
    env = _env(gpg_key)
    origin = tmp_path / "origin.git"
    _run(["git", "init", "--bare", "-q", str(origin)], tmp_path, env, check=True)
    repo = tmp_path / "repo"
    repo.mkdir()
    _run(["git", "init", "-q", "-b", "main", str(repo)], tmp_path, env, check=True)
    _git(repo, env, "config", "user.email", "test@volna.local")
    _git(repo, env, "config", "user.name", "Volna Tests")
    _git(repo, env, "config", "user.signingkey", gpg_key[1])
    shutil.copy2(ROOT / "tasks.py", repo / "tasks.py")
    shutil.copy2(ROOT / "cliff.toml", repo / "cliff.toml")
    shutil.copytree(
        ROOT / "tasklib",
        repo / "tasklib",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "volna"\nversion = "0.0.0"\n',
        encoding="utf-8",
    )
    (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    if metainfo:
        (repo / "data").mkdir()
        shutil.copy2(ROOT / METAINFO, repo / METAINFO)
    _git(repo, env, "remote", "add", "origin", str(origin))

    return repo, origin, env


def _commit(
    repo: Path,
    env: dict[str, str],
    message: str,
    *,
    push: bool = True,
) -> None:
    notes = repo / "notes.txt"
    with notes.open("a", encoding="utf-8") as handle:
        handle.write(message + "\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-qm", message)
    if push:
        _git(repo, env, "push", "-q", "origin", "main")


def _tag(repo: Path, env: dict[str, str], name: str) -> None:
    _git(repo, env, "tag", name)
    _git(repo, env, "push", "-q", "origin", name)


def _release(
    repo: Path,
    env: dict[str, str],
    *args: str,
) -> subprocess.CompletedProcess[str]:
    return _run([sys.executable, "-m", "invoke", "release", *args], repo, env)


def _head(repo: Path, env: dict[str, str]) -> str:
    return _git(repo, env, "rev-parse", "HEAD").stdout.strip()


def _tags(repo: Path, env: dict[str, str]) -> list[str]:
    return _git(repo, env, "tag", "--list").stdout.splitlines()


def _status(repo: Path, env: dict[str, str]) -> str:
    return _git(repo, env, "status", "--porcelain").stdout


def _origin_refs(origin: Path, env: dict[str, str]) -> str:
    return _run(["git", "ls-remote", str(origin)], origin, env, check=True).stdout


def _section(changelog: str, version: str) -> str:
    match = re.search(
        rf"^## \[{re.escape(version)}\] — .*?(?=^## \[|\Z)",
        changelog,
        re.M | re.S,
    )
    assert match is not None, f"no section for {version} in:\n{changelog}"

    return match.group(0)


@pytest.fixture
def repo(tmp_path: Path, gpg_key: tuple[str, str]):
    repo, origin, env = _init_repo(tmp_path, gpg_key)
    _commit(repo, env, "feat(core): Initial listing")
    yield repo, origin, env


def test_dry_run_computes_rc_and_final_versions(
    repo: tuple[Path, Path, dict[str, str]],
) -> None:
    repo_dir, origin, env = repo
    head_before = _head(repo_dir, env)
    tags_before = _tags(repo_dir, env)
    refs_before = _origin_refs(origin, env)
    changelog_before = (repo_dir / "CHANGELOG.md").exists()
    metainfo_before = (repo_dir / METAINFO).read_text(encoding="utf-8")

    def dry_run(*args: str) -> subprocess.CompletedProcess[str]:
        result = _release(repo_dir, env, *args, "--dry-run")
        assert result.returncode == 0, result.stdout + result.stderr
        assert _head(repo_dir, env) == head_before
        assert _status(repo_dir, env) == ""
        assert _tags(repo_dir, env) == tags_before
        assert _origin_refs(origin, env) == refs_before
        assert (repo_dir / "CHANGELOG.md").exists() is changelog_before
        assert (repo_dir / METAINFO).read_text(encoding="utf-8") == metainfo_before

        return result

    # No tags yet: the first candidate starts from the initial tag.
    assert "v0.1.0-rc.1" in dry_run("--rc").stdout

    _tag(repo_dir, env, "v0.1.0")
    head_before = _head(repo_dir, env)
    tags_before = _tags(repo_dir, env)
    refs_before = _origin_refs(origin, env)
    _commit(repo_dir, env, "feat(view): Add the icon view")
    head_before = _head(repo_dir, env)
    tags_before = _tags(repo_dir, env)
    refs_before = _origin_refs(origin, env)
    assert "v0.2.0-rc.1" in dry_run("--rc").stdout

    _tag(repo_dir, env, "v0.2.0-rc.1")
    _commit(repo_dir, env, "fix(view): Keep the view after rename")
    head_before = _head(repo_dir, env)
    tags_before = _tags(repo_dir, env)
    refs_before = _origin_refs(origin, env)
    assert "v0.2.0-rc.2" in dry_run("--rc").stdout
    assert "v0.2.0" in dry_run().stdout


def test_dry_run_without_new_commits_refuses(
    repo: tuple[Path, Path, dict[str, str]],
) -> None:
    repo_dir, _origin, env = repo
    _tag(repo_dir, env, "v0.1.0")

    assert _release(repo_dir, env, "--dry-run").returncode != 0
    assert _release(repo_dir, env, "--rc", "--dry-run").returncode != 0


def test_dry_run_prints_dependency_diff_since_previous_tag(
    repo: tuple[Path, Path, dict[str, str]],
) -> None:
    repo_dir, _origin, env = repo
    _tag(repo_dir, env, "v0.1.0")
    with (repo_dir / "pyproject.toml").open("a", encoding="utf-8") as handle:
        handle.write("# dependency audit marker\n")
    with (repo_dir / "uv.lock").open("a", encoding="utf-8") as handle:
        handle.write('name = "new-release-tool"\n')
    _commit(repo_dir, env, "build(deps): Add a release tool")
    _commit(repo_dir, env, "feat(view): Add the icon view")
    head_before = _head(repo_dir, env)
    tags_before = _tags(repo_dir, env)
    status_before = _status(repo_dir, env)

    result = _release(repo_dir, env, "--rc", "--dry-run")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "pyproject.toml" in result.stdout
    assert "uv.lock" in result.stdout
    assert "+# dependency audit marker" in result.stdout
    assert '+name = "new-release-tool"' in result.stdout
    assert _head(repo_dir, env) == head_before
    assert _tags(repo_dir, env) == tags_before
    assert _status(repo_dir, env) == status_before


@pytest.mark.parametrize("dependency", ["pyproject.toml", "uv.lock"])
def test_release_refuses_dependency_changes_in_release_commit(
    repo: tuple[Path, Path, dict[str, str]],
    dependency: str,
) -> None:
    repo_dir, origin, env = repo
    _tag(repo_dir, env, "v0.1.0")
    _commit(repo_dir, env, "feat(view): Add the icon view")

    # A commit hook is one way for a dependency file to slip into the release
    # commit after the clean-tree check has already passed.
    hooks = repo_dir.parent / "hooks"
    hooks.mkdir()
    hook = hooks / "pre-commit"
    hook.write_text(
        f"#!/bin/sh\nprintf '# injected\\n' >> {dependency}\ngit add {dependency}\n",
        encoding="utf-8",
    )
    hook.chmod(0o755)
    _git(repo_dir, env, "config", "core.hooksPath", str(hooks))

    head_before = _head(repo_dir, env)
    tags_before = _tags(repo_dir, env)
    refs_before = _origin_refs(origin, env)

    result = _release(repo_dir, env, "--rc")

    assert result.returncode != 0
    assert dependency in result.stdout + result.stderr
    assert _head(repo_dir, env) == head_before
    assert _tags(repo_dir, env) == tags_before
    assert _origin_refs(origin, env) == refs_before
    assert _status(repo_dir, env) == ""


def test_dependency_change_in_earlier_commit_is_allowed(
    repo: tuple[Path, Path, dict[str, str]],
) -> None:
    repo_dir, _origin, env = repo
    _tag(repo_dir, env, "v0.1.0")
    with (repo_dir / "uv.lock").open("a", encoding="utf-8") as handle:
        handle.write('name = "audited-tool"\n')
    _commit(repo_dir, env, "build(deps): Pin an audited tool")
    _commit(repo_dir, env, "feat(view): Add the icon view")

    result = _release(repo_dir, env, "--rc")

    assert result.returncode == 0, result.stdout + result.stderr
    changed = _git(
        repo_dir,
        env,
        "show",
        "--name-only",
        "--format=",
        "HEAD",
    ).stdout.splitlines()
    assert "CHANGELOG.md" in changed
    assert "pyproject.toml" not in changed
    assert "uv.lock" not in changed


def test_invalid_version_and_explicit_version(
    repo: tuple[Path, Path, dict[str, str]],
) -> None:
    repo_dir, _origin, env = repo
    head_before = _head(repo_dir, env)

    for bad in (
        "0.2.0",
        "v0.2",
        "v0.2.0-rc",
        "v0.2.0-rc.0",
        "v0.2.0+meta",
        "v0.01.0",
    ):
        result = _release(repo_dir, env, "--version", bad, "--dry-run")
        assert result.returncode != 0, bad
        assert _head(repo_dir, env) == head_before

    result = _release(repo_dir, env, "--version", "v0.9.0-rc.3", "--dry-run")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "v0.9.0-rc.3" in result.stdout

    result = _release(repo_dir, env, "--version", "v0.9.0-rc.3", "--rc", "--dry-run")
    assert result.returncode != 0
    assert _status(repo_dir, env) == ""


def test_dirty_tree_wrong_branch_and_behind_origin_refuse(
    repo: tuple[Path, Path, dict[str, str]],
) -> None:
    repo_dir, origin, env = repo
    head_before = _head(repo_dir, env)
    tags_before = _tags(repo_dir, env)

    with (repo_dir / "notes.txt").open("a", encoding="utf-8") as handle:
        handle.write("dirty\n")
    result = _release(repo_dir, env, "--dry-run")
    assert result.returncode != 0
    _git(repo_dir, env, "checkout", "--", "notes.txt")

    _git(repo_dir, env, "checkout", "-qb", "feature")
    result = _release(repo_dir, env, "--dry-run")
    assert result.returncode != 0
    _git(repo_dir, env, "checkout", "-q", "main")

    other = repo_dir.parent / "other"
    _run(
        ["git", "clone", "-q", "-b", "main", str(origin), str(other)],
        repo_dir.parent,
        env,
    )
    _git(other, env, "config", "user.email", "other@volna.local")
    _git(other, env, "config", "user.name", "Other")
    with (other / "notes.txt").open("a", encoding="utf-8") as handle:
        handle.write("remote change\n")
    _git(other, env, "add", "-A")
    _git(other, env, "commit", "-qm", "feat(core): Remote change")
    _git(other, env, "push", "-q", "origin", "main")

    result = _release(repo_dir, env, "--dry-run")
    assert result.returncode != 0, result.stdout + result.stderr
    assert _head(repo_dir, env) == head_before
    assert _tags(repo_dir, env) == tags_before
    assert _status(repo_dir, env) == ""


def test_release_creates_commit_signed_tag_and_pushes(
    repo: tuple[Path, Path, dict[str, str]],
) -> None:
    repo_dir, origin, env = repo
    _git(repo_dir, env, "tag", "v0.1.0")
    _git(repo_dir, env, "push", "-q", "origin", "v0.1.0")
    _commit(repo_dir, env, "feat(view): Add the icon view")

    before = _head(repo_dir, env)
    result = _release(repo_dir, env, "--rc")
    assert result.returncode == 0, result.stdout + result.stderr
    head = _head(repo_dir, env)
    assert _git(repo_dir, env, "rev-parse", f"{head}~1").stdout.strip() == before
    assert _git(repo_dir, env, "log", "-1", "--format=%s").stdout.strip() == (
        "chore(release): v0.2.0-rc.1"
    )
    assert _status(repo_dir, env) == ""
    assert _tags(repo_dir, env) == ["v0.1.0", "v0.2.0-rc.1"]
    assert _run(["git", "verify-tag", "v0.2.0-rc.1"], repo_dir, env).returncode == 0
    assert _git(repo_dir, env, "cat-file", "-t", "v0.2.0-rc.1").stdout.strip() == "tag"
    changelog = (repo_dir / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "Add the icon view" in _section(changelog, "0.2.0-rc.1")
    assert _origin_refs(origin, env).count("\trefs/tags/v0.2.0-rc.1\n") == 1
    assert _origin_refs(origin, env).count("\trefs/heads/main\n") == 1

    _commit(repo_dir, env, "fix(view): Keep the view after rename")
    before = _head(repo_dir, env)
    result = _release(repo_dir, env, "--rc")
    assert result.returncode == 0, result.stdout + result.stderr
    head = _head(repo_dir, env)
    assert _git(repo_dir, env, "rev-parse", f"{head}~1").stdout.strip() == before
    assert _git(repo_dir, env, "log", "-1", "--format=%s").stdout.strip() == (
        "chore(release): v0.2.0-rc.2"
    )
    changelog = (repo_dir / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "Keep the view after rename" in _section(changelog, "0.2.0-rc.2")
    assert "Add the icon view" in _section(changelog, "0.2.0-rc.1")

    _commit(repo_dir, env, "fix(view): Final polish")
    before = _head(repo_dir, env)
    result = _release(repo_dir, env)
    assert result.returncode == 0, result.stdout + result.stderr
    head = _head(repo_dir, env)
    assert _git(repo_dir, env, "rev-parse", f"{head}~1").stdout.strip() == before
    assert _git(repo_dir, env, "log", "-1", "--format=%s").stdout.strip() == (
        "chore(release): v0.2.0"
    )
    assert _status(repo_dir, env) == ""
    assert _run(["git", "verify-tag", "v0.2.0"], repo_dir, env).returncode == 0
    changelog = (repo_dir / "CHANGELOG.md").read_text(encoding="utf-8")
    final = _section(changelog, "0.2.0")
    for text in ("Add the icon view", "Keep the view after rename", "Final polish"):
        assert text in final
    assert "Add the icon view" in _section(changelog, "0.2.0-rc.1")
    assert "Keep the view after rename" in _section(changelog, "0.2.0-rc.2")

    metainfo = ET.parse(repo_dir / METAINFO).getroot()
    versions = [
        release.get("version") for release in metainfo.findall("releases/release")
    ]
    assert versions[:3] == ["0.2.0", "0.2.0-rc.2", "0.2.0-rc.1"]
    first_release = metainfo.findall("releases/release")[0]
    assert first_release.find("description") is not None

    changed = _git(
        repo_dir,
        env,
        "show",
        "--name-only",
        "--format=",
        "HEAD",
    ).stdout.splitlines()
    assert "CHANGELOG.md" in changed
    assert str(METAINFO) in changed
    assert "pyproject.toml" not in changed
    assert "uv.lock" not in changed


def test_release_skips_missing_metainfo_and_accepts_explicit_version(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    repo_dir, origin, env = _init_repo(tmp_path, gpg_key, metainfo=False)
    _commit(repo_dir, env, "feat(core): Initial listing")

    result = _release(repo_dir, env, "--version", "v0.4.0-rc.1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _git(repo_dir, env, "log", "-1", "--format=%s").stdout.strip() == (
        "chore(release): v0.4.0-rc.1"
    )
    assert "v0.4.0-rc.1" in _tags(repo_dir, env)
    changed = _git(repo_dir, env, "show", "--name-only", "--format=", "HEAD").stdout
    assert changed.splitlines() == ["CHANGELOG.md"]
    assert "Initial listing" in (repo_dir / "CHANGELOG.md").read_text(encoding="utf-8")
    assert _origin_refs(origin, env).count("\trefs/tags/v0.4.0-rc.1\n") == 1

    # An already existing tag must never be reused or moved.
    head_before = _head(repo_dir, env)
    result = _release(repo_dir, env, "--version", "v0.4.0-rc.1")
    assert result.returncode != 0
    assert _head(repo_dir, env) == head_before
