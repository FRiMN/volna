"""The decision log is a directory of files with machine-checked metadata.

The journal used to be one numbered Markdown file. It is now one file per
decision, so parallel branches never contend for a shared counter or a shared
tail. This module keeps that shape honest: identifiers, links and the frozen
old numbers must stay resolvable.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DECISIONS = ROOT / "design/decisions"
AREAS = {"product", "core", "view", "panels", "files", "platform"}
REQUIRED = {
    "id",
    "title",
    "date",
    "status",
    "area",
    "aliases",
    "amends",
    "amended_by",
    "supersedes",
    "superseded_by",
    "related",
}
ALIAS = re.compile(r"^D\d{1,2}[a-z]?$")
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def decision_files() -> list[Path]:
    return sorted(p for p in DECISIONS.glob("*/*.md") if p.name != "rejected.md")


def scalar(raw: str) -> object:
    raw = raw.strip()
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip('"') for item in inner.split(",")]
    if raw.startswith('"'):
        return json.loads(raw)
    return raw


def metadata(path: Path) -> dict[str, object]:
    text = path.read_text()
    assert text.startswith("---\n"), f"{path}: missing frontmatter"
    head, separator, _ = text[4:].partition("\n---\n")
    assert separator, f"{path}: unterminated frontmatter"

    data: dict[str, object] = {}
    for line in head.splitlines():
        key, colon, raw = line.partition(": ")
        assert colon, f"{path}: bad frontmatter line {line!r}"
        assert key not in data, f"{path}: duplicate key {key!r}"
        data[key] = scalar(raw)
    return data


@pytest.fixture(scope="module")
def decisions() -> dict[str, dict[str, object]]:
    return {
        str(data["id"]): data for path in decision_files() for data in [metadata(path)]
    }


def test_every_decision_has_the_required_metadata(
    decisions: dict[str, dict[str, object]],
) -> None:
    assert decisions, "no decision files found"
    for decision_id, data in decisions.items():
        assert set(data) >= REQUIRED, f"{decision_id}: missing {REQUIRED - set(data)}"


def test_id_matches_area_and_file_name(decisions: dict[str, dict[str, object]]) -> None:
    for path in decision_files():
        data = metadata(path)
        area, slug = str(data["id"]).split("/")
        assert area in AREAS, f"{path}: unknown area {area!r}"
        assert SLUG.match(slug), f"{path}: bad slug {slug!r}"
        assert path.parent.name == area and path.stem == slug, f"{path}: path != id"


def test_ids_and_aliases_are_unique(decisions: dict[str, dict[str, object]]) -> None:
    aliases = [alias for data in decisions.values() for alias in data["aliases"]]
    assert len(aliases) == len(set(aliases)), "old D numbers collide"
    for data in decisions.values():
        assert DATE.match(str(data["date"])), f"{data['id']}: bad date"
        assert data["status"] in {"accepted", "superseded"}, f"{data['id']}: bad status"
        for alias in data["aliases"]:
            assert ALIAS.match(str(alias)), f"{data['id']}: bad alias {alias!r}"


def test_cross_references_resolve_and_agree(
    decisions: dict[str, dict[str, object]],
) -> None:
    known = set(decisions)
    for decision_id, data in decisions.items():
        for field in ("amends", "amended_by", "supersedes", "superseded_by"):
            for target in data[field]:
                assert target in known, (
                    f"{decision_id}: unknown {field} target {target!r}"
                )

        for target in data["amends"]:
            assert decision_id in decisions[target]["amended_by"], (
                f"{decision_id} amends {target}, but {target} does not say so"
            )
        for target in data["supersedes"]:
            assert decision_id in decisions[target]["superseded_by"], (
                f"{decision_id} supersedes {target}, but {target} does not say so"
            )


def test_full_supersession_changes_the_status(
    decisions: dict[str, dict[str, object]],
) -> None:
    for decision_id, data in decisions.items():
        if data["superseded_by"]:
            assert data["status"] == "superseded", f"{decision_id}: still accepted"
        if data["status"] == "superseded":
            assert data["superseded_by"], (
                f"{decision_id}: superseded without a successor"
            )
