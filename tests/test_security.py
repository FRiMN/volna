"""Security helper before a release tag: PR labels, commits and final diffstat.

System tests on temporary git repositories (issue #122). They run the real
``invoke security`` task as a subprocess, with a fake ``gh`` or without it, and
check the observable result: which PRs and commits are reported, whether the
diffstat starts at the previous tag, and that missing gh/network degrades to a
warning instead of a failure (R-DEGRADE).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RELEASING = ROOT / "RELEASING.md"
LABEL = "security/owasp-passed"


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
        timeout=120,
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


def _commit(
    repo: Path,
    env: dict[str, str],
    name: str,
    message: str,
) -> str:
    with (repo / name).open("a", encoding="utf-8") as handle:
        handle.write(message + "\n")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-qm", message)

    return _git(repo, env, "rev-parse", "HEAD").stdout.strip()


def _security(
    repo: Path,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return _run([sys.executable, "-m", "invoke", "security"], repo, env)


def _base_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"

    return env


def _fake_gh(directory: Path, output: str, *, exit_code: int = 0) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    payload = directory / "prs.json"
    payload.write_text(output, encoding="utf-8")
    script = directory / "gh"
    if exit_code == 0:
        body = f"#!/bin/sh\ncat {shlex.quote(str(payload))}\n"
    else:
        body = (
            "#!/bin/sh\n"
            "echo 'error connecting to api.github.com' >&2\n"
            f"exit {exit_code}\n"
        )
    script.write_text(body, encoding="utf-8")
    script.chmod(0o755)

    return script


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, dict[str, str], dict[str, str]]:
    env = _base_env()
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _run(["git", "init", "-q", "-b", "main", str(repo_dir)], tmp_path, env, check=True)
    _git(repo_dir, env, "config", "user.email", "test@volna.local")
    _git(repo_dir, env, "config", "user.name", "Volna Tests")
    shutil.copy2(ROOT / "tasks.py", repo_dir / "tasks.py")
    shutil.copytree(
        ROOT / "tasklib",
        repo_dir / "tasklib",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    old = _commit(repo_dir, env, "old.txt", "feat(core): Initial listing")
    _git(repo_dir, env, "tag", "v0.1.0")
    new = _commit(repo_dir, env, "new.txt", "feat(view): After the tag")
    labeled = _commit(repo_dir, env, "labeled.txt", "fix(view): Labeled change")

    return repo_dir, env, {"old": old, "new": new, "labeled": labeled}


def test_reports_commits_unlabeled_prs_and_diffstat_since_previous_tag(
    repo: tuple[Path, dict[str, str], dict[str, str]],
    tmp_path: Path,
) -> None:
    repo_dir, env, commits = repo
    prs = [
        {
            "number": 19,
            "title": "Old PR before tag",
            "labels": [],
            "mergeCommit": {"oid": commits["old"]},
        },
        {
            "number": 20,
            "title": "PR without security label",
            "labels": [],
            "mergeCommit": {"oid": commits["new"]},
        },
        {
            "number": 21,
            "title": "PR with security label",
            "labels": [{"name": LABEL}],
            "mergeCommit": {"oid": commits["labeled"]},
        },
    ]
    bin_dir = tmp_path / "bin"
    _fake_gh(bin_dir, json.dumps(prs))
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"

    result = _security(repo_dir, env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "v0.1.0" in result.stdout
    assert "After the tag" in result.stdout
    assert "Labeled change" in result.stdout
    assert "Initial listing" not in result.stdout
    assert "#20" in result.stdout
    assert "PR without security label" in result.stdout
    assert "#21" not in result.stdout
    assert "Old PR before tag" not in result.stdout
    assert "new.txt" in result.stdout
    assert "labeled.txt" in result.stdout
    assert "old.txt" not in result.stdout


def test_without_gh_warns_and_still_prints_local_data(
    repo: tuple[Path, dict[str, str], dict[str, str]],
    tmp_path: Path,
) -> None:
    repo_dir, env, _commits = repo
    git = shutil.which("git")
    assert git is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").symlink_to(git)
    env["PATH"] = str(bin_dir)

    result = _security(repo_dir, env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "gh" in result.stderr
    assert "вручную" in result.stderr
    assert "After the tag" in result.stdout
    assert "new.txt" in result.stdout
    assert "old.txt" not in result.stdout


def test_gh_network_failure_warns_and_succeeds(
    repo: tuple[Path, dict[str, str], dict[str, str]],
    tmp_path: Path,
) -> None:
    repo_dir, env, _commits = repo
    bin_dir = tmp_path / "bin"
    _fake_gh(bin_dir, "", exit_code=1)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"

    result = _security(repo_dir, env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "error connecting to api.github.com" in result.stderr
    assert "After the tag" in result.stdout
    assert "new.txt" in result.stdout


def test_without_previous_tag_checks_the_whole_history(
    tmp_path: Path,
) -> None:
    env = _base_env()
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _run(["git", "init", "-q", "-b", "main", str(repo_dir)], tmp_path, env, check=True)
    _git(repo_dir, env, "config", "user.email", "test@volna.local")
    _git(repo_dir, env, "config", "user.name", "Volna Tests")
    shutil.copy2(ROOT / "tasks.py", repo_dir / "tasks.py")
    shutil.copytree(
        ROOT / "tasklib",
        repo_dir / "tasklib",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    head = _commit(repo_dir, env, "old.txt", "feat(core): Initial listing")
    _commit(repo_dir, env, "new.txt", "feat(view): After the tag")

    prs = [
        {
            "number": 7,
            "title": "First release PR without label",
            "labels": [],
            "mergeCommit": {"oid": head},
        }
    ]
    bin_dir = tmp_path / "bin"
    _fake_gh(bin_dir, json.dumps(prs))
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"

    result = _security(repo_dir, env)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "тега нет" in result.stdout
    assert "Initial listing" in result.stdout
    assert "After the tag" in result.stdout
    assert "#7" in result.stdout
    assert "First release PR without label" in result.stdout
    assert "old.txt" in result.stdout
    assert "new.txt" in result.stdout


def test_releasing_documents_the_mandatory_step_and_trace_form() -> None:
    text = RELEASING.read_text(encoding="utf-8")
    section = re.search(
        r"^## 13\. Безопасность и цепочка поставки\n(.*?)(?=^## |\Z)",
        text,
        re.M | re.S,
    )
    assert section is not None
    body = section.group(1)
    assert "invoke security" in body
    assert LABEL in body
    for word in ("дата", "cheat sheets", "Находки", "Вердикт"):
        assert word.lower() in body.lower(), word
    process = re.search(
        r"^## 5\. Процесс выпуска\n(.*?)(?=^## |\Z)",
        text,
        re.M | re.S,
    )
    assert process is not None
    assert "invoke security" in process.group(1)
