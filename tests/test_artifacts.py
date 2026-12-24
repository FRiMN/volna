"""Release artifacts: deterministic source archive, checksum, signature and draft.

System tests on temporary repositories (issue #112). They run the real
``invoke artifacts`` task as a subprocess with a throwaway GPG key and a fake
``gh`` in PATH, so the observable result is the files on disk and the release
state the fake ``gh`` records.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASING = ROOT / "RELEASING.md"
ARTIFACTS = ("volna-0.2.0.tar.gz", "SHA256SUMS", "SHA256SUMS.sig")

FAKE_GH = r"""#!__PYTHON__
import json
import os
import sys

state_path = os.environ["FAKE_GH_STATE"]
log_path = os.environ["FAKE_GH_LOG"]
args = sys.argv[1:]
with open(log_path, "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\n")

state = (
    json.load(open(state_path, encoding="utf-8"))
    if os.path.exists(state_path)
    else {"releases": {}}
)


def save():
    with open(state_path, "w", encoding="utf-8") as handle:
        json.dump(state, handle)


def take_value(opts, index, flag):
    value = opts[index + 1]
    return value, index + 1


def take_files(opts):
    files = []
    index = 0
    while index < len(opts):
        option = opts[index]
        if option in ("--notes", "--title", "--target", "--repo"):
            index += 2
            continue
        if option.startswith("--"):
            index += 1
            continue
        files.append(option)
        index += 1
    return files


command = args[:2]
if command == ["release", "view"]:
    tag = args[2]
    release = state["releases"].get(tag)
    if release is None:
        print("release not found", file=sys.stderr)
        sys.exit(1)
    print(
        json.dumps(
            {
                "tagName": tag,
                "isDraft": release["draft"],
                "isPrerelease": release["prerelease"],
                "assets": [{"name": name} for name in release["assets"]],
            }
        )
    )
elif command == ["release", "create"]:
    tag = args[2]
    if tag in state["releases"]:
        print("release already exists", file=sys.stderr)
        sys.exit(1)
    opts = args[3:]
    draft = "--draft" in opts or "--draft=true" in opts
    prerelease = "--prerelease" in opts or "--prerelease=true" in opts
    notes = ""
    if "--notes" in opts:
        notes = opts[opts.index("--notes") + 1]
    elif any(item.startswith("--notes=") for item in opts):
        notes = next(item.split("=", 1)[1] for item in opts if item.startswith("--notes="))
    files = [os.path.basename(path) for path in take_files(opts)]
    state["releases"][tag] = {
        "draft": draft,
        "prerelease": prerelease,
        "notes": notes,
        "assets": files,
    }
    save()
elif command == ["release", "edit"]:
    tag = args[2]
    release = state["releases"][tag]
    opts = args[3:]
    for option in opts:
        if option == "--prerelease" or option == "--prerelease=true":
            release["prerelease"] = True
        elif option == "--prerelease=false":
            release["prerelease"] = False
        elif option == "--draft" or option == "--draft=true":
            release["draft"] = True
        elif option == "--draft=false":
            release["draft"] = False
    if "--notes" in opts:
        release["notes"] = opts[opts.index("--notes") + 1]
    save()
elif command == ["release", "upload"]:
    tag = args[2]
    release = state["releases"][tag]
    opts = args[3:]
    clobber = "--clobber" in opts
    for path in take_files(opts):
        name = os.path.basename(path)
        if name in release["assets"]:
            if not clobber:
                print(f"asset {name} already exists", file=sys.stderr)
                sys.exit(1)
        else:
            release["assets"].append(name)
    save()
else:
    print(f"fake gh: unsupported args {args}", file=sys.stderr)
    sys.exit(2)
"""


@pytest.fixture(scope="module")
def gpg_key(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, str]:
    if shutil.which("gpg") is None:
        pytest.skip("gpg is not installed")

    home = tmp_path_factory.mktemp("gnupg-artifacts")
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
            "Volna Artifacts Tests <artifacts@volna.local>",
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


def _fake_gh(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "gh"
    script.write_text(FAKE_GH.replace("__PYTHON__", sys.executable), encoding="utf-8")
    script.chmod(0o755)
    state = tmp_path / "gh-state.json"
    log = tmp_path / "gh-log.jsonl"
    return state, log


def _init_repo(
    tmp_path: Path,
    gpg_key: tuple[str, str],
    tag: str | None = "v0.2.0",
) -> tuple[Path, dict[str, str]]:
    env = os.environ.copy()
    env["GNUPGHOME"] = gpg_key[0]
    env["GIT_TERMINAL_PROMPT"] = "0"
    state, log = _fake_gh(tmp_path)
    env["FAKE_GH_STATE"] = str(state)
    env["FAKE_GH_LOG"] = str(log)
    env["PATH"] = f"{tmp_path / 'bin'}{os.pathsep}{env['PATH']}"

    repo = tmp_path / "repo"
    repo.mkdir()
    _run(["git", "init", "-q", "-b", "main", str(repo)], tmp_path, env, check=True)
    _git(repo, env, "config", "user.email", "test@volna.local")
    _git(repo, env, "config", "user.name", "Volna Tests")
    _git(repo, env, "config", "user.signingkey", gpg_key[1])
    shutil.copy2(ROOT / "tasks.py", repo / "tasks.py")
    shutil.copy2(ROOT / "pyproject.toml", repo / "pyproject.toml")
    shutil.copy2(ROOT / "README.md", repo / "README.md")
    shutil.copy2(ROOT / "LICENSE", repo / "LICENSE")
    shutil.copy2(ROOT / ".gitignore", repo / ".gitignore")
    shutil.copytree(ROOT / "locale", repo / "locale")
    shutil.copytree(
        ROOT / "tasklib",
        repo / "tasklib",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (repo / "src" / "volna").mkdir(parents=True)
    (repo / "src" / "volna" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "notes.txt").write_text("release notes\n", encoding="utf-8")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-qm", "feat(core): Initial listing")
    if tag is not None:
        _git(repo, env, "tag", "-s", "-m", f"Release {tag}", tag)

    return repo, env


def _artifacts(
    repo: Path,
    env: dict[str, str],
    *args: str,
) -> subprocess.CompletedProcess[str]:
    return _run(
        [sys.executable, "-m", "invoke", "artifacts", *args],
        repo,
        env,
    )


def _gh_state(env: dict[str, str]) -> dict[str, object]:
    path = Path(env["FAKE_GH_STATE"])
    if not path.exists():
        return {"releases": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def _gh_log(env: dict[str, str]) -> list[list[str]]:
    path = Path(env["FAKE_GH_LOG"])
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _dist(repo: Path) -> Path:
    return repo / "dist"


def test_dry_run_builds_signed_deterministic_archive_without_gh(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    repo, env = _init_repo(tmp_path, gpg_key)
    dist = _dist(repo)

    first = _artifacts(repo, env, "--tag", "v0.2.0", "--dry-run")
    assert first.returncode == 0, first.stdout + first.stderr
    for name in ARTIFACTS:
        assert (dist / name).is_file(), name
        assert (dist / name).stat().st_mode & 0o777 == 0o644, name
    assert _gh_log(env) == []
    assert _gh_state(env)["releases"] == {}

    archive = dist / "volna-0.2.0.tar.gz"
    sums = dist / "SHA256SUMS"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert sums.read_text(encoding="utf-8") == f"{digest}  volna-0.2.0.tar.gz\n"

    _run(["sha256sum", "-c", "SHA256SUMS"], dist, env, check=True)
    _run(["gpg", "--verify", "SHA256SUMS.sig", "SHA256SUMS"], dist, env, check=True)

    with tarfile.open(archive) as source:
        names = source.getnames()
    assert names
    for name in names:
        parts = name.split("/")
        assert ".git" not in parts, name
        assert parts[0] == "volna-0.2.0", name
    for suffix in ("pyproject.toml", "src/volna/__init__.py"):
        assert f"volna-0.2.0/{suffix}" in names, suffix
    with tarfile.open(archive) as source:
        members = {member.name: member for member in source.getmembers()}
    assert all(member.uid == 0 and member.gid == 0 for member in members.values())
    assert all(
        member.mtime == members["volna-0.2.0"].mtime for member in members.values()
    )

    bytes_before = archive.read_bytes()
    for path in (repo / "notes.txt", repo / "pyproject.toml"):
        os.utime(path, (1_000_000_000, 1_000_000_000))
    second = _artifacts(repo, env, "--dry-run")
    assert second.returncode == 0, second.stdout + second.stderr
    assert archive.read_bytes() == bytes_before
    assert _gh_log(env) == []

    if shutil.which("uv") is not None:
        unpacked_root = tmp_path / "unpacked"
        unpacked_root.mkdir()
        _run(
            ["tar", "-xzf", str(archive), "-C", str(unpacked_root)],
            tmp_path,
            env,
            check=True,
        )
        source = unpacked_root / "volna-0.2.0"
        out = tmp_path / "wheel"
        build_env = env.copy()
        build_env["SETUPTOOLS_SCM_PRETEND_VERSION"] = "0.2.0"
        result = _run(
            [
                "uv",
                "build",
                "--wheel",
                "--no-build-isolation",
                "--offline",
                "--no-cache",
                "--no-create-gitignore",
                "--out-dir",
                str(out),
                str(source),
            ],
            ROOT,
            build_env,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert list(out.glob("volna-0.2.0-*.whl"))


def test_publishes_draft_and_rerun_updates_without_duplicates_or_notes_loss(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    repo, env = _init_repo(tmp_path, gpg_key)

    first = _artifacts(repo, env)
    assert first.returncode == 0, first.stdout + first.stderr
    state = _gh_state(env)
    assert list(state["releases"]) == ["v0.2.0"]
    release = state["releases"]["v0.2.0"]
    assert release["draft"] is True
    assert release["prerelease"] is False
    assert sorted(release["assets"]) == sorted(ARTIFACTS)
    assert release["notes"] == ""

    create = [args for args in _gh_log(env) if args[:2] == ["release", "create"]]
    assert len(create) == 1
    assert "--draft" in create[0]
    assert "--prerelease" not in create[0]
    assert "--notes" in create[0]

    release["notes"] = "Заметки, написанные человеком"
    state_path = Path(env["FAKE_GH_STATE"])
    state_path.write_text(json.dumps(state), encoding="utf-8")

    second = _artifacts(repo, env, "--tag", "v0.2.0")
    assert second.returncode == 0, second.stdout + second.stderr
    after = _gh_state(env)
    assert list(after["releases"]) == ["v0.2.0"]
    release_after = after["releases"]["v0.2.0"]
    assert release_after["draft"] is True
    assert release_after["notes"] == "Заметки, написанные человеком"
    assert sorted(release_after["assets"]) == sorted(ARTIFACTS)
    assert len(release_after["assets"]) == 3

    uploads = [args for args in _gh_log(env) if args[:2] == ["release", "upload"]]
    assert uploads
    assert "--clobber" in uploads[-1]
    edits = [args for args in _gh_log(env) if args[:2] == ["release", "edit"]]
    assert all("--notes" not in args for args in edits)


def test_rc_tag_creates_prerelease_draft(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    repo, env = _init_repo(tmp_path, gpg_key, tag="v0.3.0-rc.1")

    result = _artifacts(repo, env)

    assert result.returncode == 0, result.stdout + result.stderr
    state = _gh_state(env)
    assert list(state["releases"]) == ["v0.3.0-rc.1"]
    release = state["releases"]["v0.3.0-rc.1"]
    assert release["draft"] is True
    assert release["prerelease"] is True
    assert sorted(release["assets"]) == [
        "SHA256SUMS",
        "SHA256SUMS.sig",
        "volna-0.3.0-rc.1.tar.gz",
    ]


def test_unsigned_tag_and_dirty_tree_are_rejected(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    repo, env = _init_repo(tmp_path, gpg_key, tag=None)
    _git(repo, env, "tag", "v0.2.0")

    unsigned = _artifacts(repo, env, "--tag", "v0.2.0", "--dry-run")
    assert unsigned.returncode != 0
    assert not _dist(repo).exists()

    _git(repo, env, "tag", "-d", "v0.2.0")
    _git(repo, env, "tag", "-s", "-m", "Release v0.2.0", "v0.2.0")
    with (repo / "notes.txt").open("a", encoding="utf-8") as handle:
        handle.write("dirty\n")
    dirty = _artifacts(repo, env, "--tag", "v0.2.0", "--dry-run")
    assert dirty.returncode != 0
    assert not _dist(repo).exists()


def test_without_gh_keeps_local_artifacts_with_a_warning(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    repo, env = _init_repo(tmp_path, gpg_key)
    bin_dir = tmp_path / "no-gh-bin"
    bin_dir.mkdir()
    for name in (
        "git",
        "tar",
        "gpg",
        "gpgconf",
        "gpg-agent",
        "sha256sum",
    ):
        executable = shutil.which(name)
        if executable is not None:
            (bin_dir / name).symlink_to(executable)
    env["PATH"] = str(bin_dir)

    result = _artifacts(repo, env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "gh" in result.stderr
    for name in ARTIFACTS:
        assert (_dist(repo) / name).is_file(), name
    assert _gh_state(env)["releases"] == {}
    assert _gh_log(env) == []


def test_published_release_is_not_modified(
    tmp_path: Path,
    gpg_key: tuple[str, str],
) -> None:
    repo, env = _init_repo(tmp_path, gpg_key)
    state = {
        "releases": {
            "v0.2.0": {
                "draft": False,
                "prerelease": False,
                "notes": "Опубликованные заметки",
                "assets": list(ARTIFACTS),
            }
        }
    }
    state_path = Path(env["FAKE_GH_STATE"])
    state_path.write_text(json.dumps(state), encoding="utf-8")

    result = _artifacts(repo, env)

    assert result.returncode != 0
    assert _gh_state(env) == state
    assert all(
        args[:2] not in (["release", "edit"], ["release", "upload"])
        for args in _gh_log(env)
    )


def test_releasing_documents_the_artifacts_task() -> None:
    text = RELEASING.read_text(encoding="utf-8")
    process = text.split("## 5. Процесс выпуска", 1)[1].split("\n## 6.", 1)[0]
    tool = text.split("## 10. Инструмент", 1)[1].split("\n## 11.", 1)[0]
    assert "invoke artifacts" in process
    assert "invoke artifacts" in tool
