"""Changelog generation: service scopes stay out, product scopes stay in.

The parser picks entries by commit type only, so without a scope filter
service commits (design, dev, agents, ...) land in Added/Fixed next to the
application changes. These tests render a changelog from a temporary git
repository and check both sets; see issue #113.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CLIFF_CONFIG = REPO_ROOT / "cliff.toml"

# Scopes that describe work on the repository itself, not the application.
SERVICE_SCOPES = [
    "design",
    "dev",
    "agents",
    "github",
    "issue",
    "tasks",
    "tests",
    "test",
    "tools",
    "templates",
    "release",
]

# Scopes of the application itself; they must survive any filter.
PRODUCT_SCOPES = [
    "view",
    "window",
    "panels",
    "files",
    "theme",
    "columns",
    "trash",
    "grouping",
    "settings",
    "thumbnails",
    "icons",
    "core",
    "ui",
    "network",
    "naming",
    "journal",
    "operations",
    "selection",
    "outline",
]

# One commit per service scope across the types that reach the changelog,
# plus product commits and the rules that must keep working.
COMMITS = [
    *(f"feat({scope}): Service work {scope}" for scope in SERVICE_SCOPES),
    *(f"fix({scope}): Service fix {scope}" for scope in SERVICE_SCOPES),
    *(f"perf({scope}): Service perf {scope}" for scope in SERVICE_SCOPES),
    *(f"refactor({scope}): Service refactor {scope}" for scope in SERVICE_SCOPES),
    "feat(ui): Live details listing",
    "feat(view): Add the per-tab display settings panel",
    "fix(settings): Remember the theme across restarts",
    "perf(columns): Measure columns once per resize",
    "refactor(core): Split the directory engine",
    "docs: Update the readme",
    "test: Cover the changelog parser",
    "chore: Pin the dev dependencies",
]


def _git(repo: Path, *args: str) -> None:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, f"git {' '.join(args)}: {result.stderr}"


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@volna.local")
    _git(repo, "config", "user.name", "Volna tests")
    (repo / "file.txt").write_text("initial\n")
    _git(repo, "add", "file.txt")
    _git(repo, "commit", "-qm", "feat(core): Directory listing engine")

    for message in COMMITS:
        with (repo / "file.txt").open("a") as handle:
            handle.write(message + "\n")
        _git(repo, "commit", "-qam", message)

    return repo


def _render(repo: Path) -> str:
    """Render the changelog with the repository's cliff.toml."""
    result = subprocess.run(
        [
            "uv",
            "run",
            "--project",
            str(REPO_ROOT),
            "--frozen",
            "--no-sync",
            "--offline",
            "git-cliff",
            "--offline",
            "--config",
            str(CLIFF_CONFIG),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        cwd=repo,
    )
    assert result.returncode == 0, result.stderr

    return result.stdout


@pytest.fixture(scope="module")
def rendered() -> str:
    """One render for the whole module: git-cliff startup dominates the cost."""
    if shutil.which("uv") is None:
        pytest.skip("uv is not installed; git-cliff cannot run")

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        repo = _init_repo(Path(tmp))

        return _render(repo)


def test_service_scopes_are_absent(rendered: str) -> None:
    """Service commits must not reach the changelog under any type."""
    for scope in SERVICE_SCOPES:
        assert f"**{scope}:**" not in rendered, (
            f"service scope {scope!r} leaked into the changelog"
        )


def test_product_scopes_are_present(rendered: str) -> None:
    """Product commits must survive the filter."""
    for scope in PRODUCT_SCOPES:
        if scope in {"ui", "view", "settings", "columns", "core"}:
            assert f"**{scope}:**" in rendered, (
                f"product scope {scope!r} was dropped from the changelog"
            )


def test_existing_rules_still_work(rendered: str) -> None:
    """docs/test/chore stay skipped; conventional commits still group."""
    assert "Update the readme" not in rendered
    assert "Cover the changelog parser" not in rendered
    assert "Pin the dev dependencies" not in rendered
    assert "### Added" in rendered
    assert "### Fixed" in rendered
    assert "Directory listing engine" in rendered


def test_repo_config_matches_the_rule() -> None:
    """The repository's own cliff.toml must carry the scope filter.

    The render tests above would pass with any config that filters scopes;
    this pins the rule to the file the release process actually uses.
    """
    text = CLIFF_CONFIG.read_text()

    assert "commit_parsers" in text
    for scope in SERVICE_SCOPES:
        assert scope in text, f"cliff.toml does not mention service scope {scope!r}"
