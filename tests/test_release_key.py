"""Release signing key: the public part and its fingerprint are in the repository.

The private key lives offline, so the repository carries only the public key.
README tells users which fingerprint to expect and how to verify a tag and a
checksum file; RELEASING.md §8 points at that section. Without this check the
key could be rotated or the README rewritten and the two would drift apart.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_KEY = ROOT / "volna-release-key.asc"
README = ROOT / "README.md"
RELEASING = ROOT / "RELEASING.md"
KEY_IDENTITY = "Volna Release Signing Key <freezemandix@ya.ru>"
PRIVATE_BLOCK = ("-----BEGIN PGP " + "PRIVATE KEY BLOCK-----").encode()


def _fingerprint() -> str:
    result = subprocess.run(
        ["gpg", "--show-keys", "--with-colons", str(PUBLIC_KEY)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    fingerprints = [
        line.split(":")[9]
        for line in result.stdout.splitlines()
        if line.startswith("fpr:")
    ]
    assert fingerprints, result.stdout

    return fingerprints[0]


def _readme_verification() -> str:
    text = README.read_text(encoding="utf-8")
    match = re.search(r"^## Проверка релиза\n(.*?)(?=^## )", text, re.M | re.S)
    assert match is not None, "README has no «Проверка релиза» section"

    return match.group(1)


@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg is not installed")
def test_public_key_is_public_and_matches_its_identity() -> None:
    text = PUBLIC_KEY.read_text(encoding="utf-8")

    assert "-----BEGIN PGP PUBLIC KEY BLOCK-----" in text
    assert PRIVATE_BLOCK not in PUBLIC_KEY.read_bytes()
    result = subprocess.run(
        ["gpg", "--show-keys", "--with-colons", str(PUBLIC_KEY)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    uids = [
        line.split(":")[9]
        for line in result.stdout.splitlines()
        if line.startswith("uid:")
    ]
    assert uids == [KEY_IDENTITY]


@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg is not installed")
def test_readme_publishes_the_key_fingerprint_and_verification_commands() -> None:
    fingerprint = _fingerprint()
    section = _readme_verification()
    compact = re.sub(r"\s+", "", section)

    assert fingerprint in compact.replace(" ", "")
    assert PUBLIC_KEY.name in section
    assert "gpg --verify" in section
    assert "git verify-tag" in section


def test_releasing_points_to_the_readme_section() -> None:
    text = RELEASING.read_text(encoding="utf-8")
    section = re.search(
        r"^## 8\. Подпись и воспроизводимость\n(.*?)(?=^## )",
        text,
        re.M | re.S,
    )
    assert section is not None

    assert "Проверка релиза" in section.group(1)
    assert PUBLIC_KEY.name in section.group(1)


def test_private_key_block_is_not_in_the_repository() -> None:
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        skipped = {
            ".git",
            ".venv",
            ".tmp",
            ".pytest_cache",
            ".ruff_cache",
            "__pycache__",
        }
        if any(part in skipped for part in path.parts):
            continue
        if path.relative_to(ROOT).parts[:2] == (".github", "temp"):
            continue
        if PRIVATE_BLOCK in path.read_bytes():
            pytest.fail(f"private key block found in {path.relative_to(ROOT)}")
