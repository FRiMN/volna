"""Release artifacts from a signed tag and the draft GitHub Release.

Sources, ``SHA256SUMS`` and its detached signature are built locally from the
tag (RELEASING.md §5, §6, §8, §13); ``gh`` only creates or updates the draft.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .release import (
    RC_SUFFIX_RE,
    TAG_RE,
    _git_release,
    _last_release_tag,
    _release_fail,
    _release_root,
    _tag_exists,
)

DIST_DIR = "dist"
GH_TIMEOUT = 120
VALIDSIG_RE = re.compile(r"^\[GNUPG:\] VALIDSIG ([0-9A-Fa-f]{32,64})", re.MULTILINE)


def _run(command, cwd, *, check=True, env=None):
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        _release_fail(f"не удалось запустить {command[0]}: {exc}")
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        _release_fail(f"команда {' '.join(command)} завершилась с ошибкой: {detail}")
    return result


def _resolve_tag(root, tag):
    if not tag:
        tag = _last_release_tag(root)
        if tag is None:
            _release_fail("релизный тег не найден: укажите тег vX.Y.Z или vX.Y.Z-rc.N")
    if not TAG_RE.match(tag):
        _release_fail("некорректный тег: ожидается vX.Y.Z или vX.Y.Z-rc.N")
    if not _tag_exists(root, tag):
        _release_fail(f"тег {tag} не найден")
    return tag


def _check_clean_tree(root):
    status = _git_release(root, "status", "--porcelain")
    if status.stdout.strip():
        _release_fail(
            "рабочее дерево не чистое: соберите артефакты из чистого checkout "
            "(RELEASING.md §13)"
        )


def _verify_tag(root, tag):
    result = _git_release(root, "verify-tag", "--raw", tag, check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        _release_fail(f"тег {tag} не подписан или подпись не прошла проверку: {detail}")
    match = VALIDSIG_RE.search(f"{result.stdout}\n{result.stderr}")
    if match is None:
        _release_fail(f"не удалось определить ключ подписи тега {tag}")
    return match.group(1)


def _tag_epoch(root, tag):
    result = _git_release(root, "show", "-s", "--format=%ct", f"{tag}^{{commit}}")
    return int(result.stdout.strip())


def _normalize_modes(tree):
    for dirpath, _dirnames, filenames in os.walk(tree):
        os.chmod(dirpath, 0o755)
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink():
                continue
            mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
            os.chmod(path, mode)


def _gzip_file(source, destination):
    with (
        source.open("rb") as src,
        destination.open("wb") as dst,
        gzip.GzipFile(
            filename="",
            mode="wb",
            fileobj=dst,
            mtime=0,
            compresslevel=9,
        ) as gz,
    ):
        shutil.copyfileobj(src, gz, length=1024 * 1024)


def _write_archive(root, tag, destination, *, top=None, exclude=()):
    if top is None:
        top = f"volna-{tag.removeprefix('v')}"
    epoch = _tag_epoch(root, tag)
    c_locale = os.environ.copy()
    c_locale["LC_ALL"] = "C"
    c_locale["SOURCE_DATE_EPOCH"] = str(epoch)

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", dir=destination.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with tempfile.TemporaryDirectory(prefix="volna-archive-") as temp:
            temp_path = Path(temp)
            raw_tar = temp_path / "git-archive.tar"
            staging = temp_path / "staging"
            staging.mkdir()
            _git_release(
                root,
                "archive",
                "--format=tar",
                f"--prefix={top}/",
                "--output",
                str(raw_tar),
                tag,
            )
            _run(
                [
                    "tar",
                    "--extract",
                    "--file",
                    str(raw_tar),
                    "--directory",
                    str(staging),
                ],
                temp_path,
                env=c_locale,
            )
            _normalize_modes(staging / top)
            for name in exclude:
                path = staging / top / name
                if path.is_symlink() or path.is_file():
                    path.unlink()
                elif path.is_dir():
                    shutil.rmtree(path)
            normalized_tar = temp_path / "source.tar"
            _run(
                [
                    "tar",
                    "--create",
                    "--format=gnu",
                    "--sort=name",
                    f"--mtime=@{epoch}",
                    "--owner=0",
                    "--group=0",
                    "--numeric-owner",
                    "--file",
                    str(normalized_tar),
                    "-C",
                    str(staging),
                    top,
                ],
                temp_path,
                env=c_locale,
            )
            _gzip_file(normalized_tar, temporary)
        os.chmod(temporary, 0o644)
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_text_atomically(path, content):
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _sign_sums(root, fingerprint, sums_path, signature_path):
    if shutil.which("gpg") is None:
        _release_fail("gpg не найден в PATH: нечем подписать SHA256SUMS")
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{signature_path.name}.", dir=signature_path.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        _run(
            [
                "gpg",
                "--yes",
                "--local-user",
                fingerprint,
                "--detach-sign",
                "--output",
                str(temporary),
                str(sums_path),
            ],
            root,
        )
        os.chmod(temporary, 0o644)
        os.replace(temporary, signature_path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _build_artifacts(root, tag, fingerprint):
    version = tag.removeprefix("v")
    dist = root / DIST_DIR
    dist.mkdir(parents=True, exist_ok=True)
    archive = dist / f"volna-{version}.tar.gz"
    sums = dist / "SHA256SUMS"
    signature = dist / "SHA256SUMS.sig"

    _write_archive(root, tag, archive)
    _write_text_atomically(
        sums,
        f"{_sha256(archive)}  {archive.name}\n",
    )
    _sign_sums(root, fingerprint, sums, signature)
    return archive, sums, signature


def _gh_release_state(root, tag):
    try:
        result = subprocess.run(
            [
                "gh",
                "release",
                "view",
                tag,
                "--json",
                "tagName,isDraft,isPrerelease,assets",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        _release_fail(f"gh не ответил за {GH_TIMEOUT} с")
    except OSError as exc:
        _release_fail(f"не удалось запустить gh: {exc}")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        if "not found" in detail.lower():
            return None
        _release_fail(f"gh release view завершился с ошибкой: {detail}")
    try:
        state = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        _release_fail(f"gh вернул не JSON: {exc}")
    if not isinstance(state, dict):
        _release_fail("gh вернул не описание релиза")
    return state


def _gh_release(root, *args):
    try:
        result = subprocess.run(
            ["gh", *args],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        _release_fail(f"gh не ответил за {GH_TIMEOUT} с")
    except OSError as exc:
        _release_fail(f"не удалось запустить gh: {exc}")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        _release_fail(f"gh {' '.join(args)} завершился с ошибкой: {detail}")
    return result


def _publish_draft(root, tag, artifacts):
    prerelease = bool(RC_SUFFIX_RE.search(tag))
    state = _gh_release_state(root, tag)
    files = [str(path) for path in artifacts]

    if state is None:
        command = ["release", "create", tag, "--draft", "--verify-tag", "--notes", ""]
        if prerelease:
            command.append("--prerelease")
        command.extend(files)
        _gh_release(root, *command)
        print(f"Черновик GitHub Release {tag} создан.")
        return

    if not state.get("isDraft"):
        _release_fail(f"релиз {tag} уже опубликован: черновик не перезаписывается")
    if bool(state.get("isPrerelease")) != prerelease:
        flag = "--prerelease" if prerelease else "--prerelease=false"
        _gh_release(root, "release", "edit", tag, flag)
    _gh_release(root, "release", "upload", tag, "--clobber", *files)
    print(f"Черновик GitHub Release {tag} обновлён.")


def run_artifacts(tag=None, dry_run=False):
    """Собрать артефакты из подписанного тега и создать/обновить черновик релиза.

    Тег можно не указывать — берётся последний релизный тег. `--dry-run`
    собирает и подписывает артефакты локально, не обращаясь к `gh`.
    """
    root = _release_root()
    tag = _resolve_tag(root, tag)
    _check_clean_tree(root)
    fingerprint = _verify_tag(root, tag)

    artifacts = _build_artifacts(root, tag, fingerprint)
    for artifact in artifacts:
        print(f"Артефакт: {artifact}")

    if dry_run:
        print("Dry-run: черновик GitHub Release не создаётся.")
        return
    if shutil.which("gh") is None:
        print(
            "Предупреждение: gh не найден в PATH — черновик GitHub Release не "
            "создан; артефакты собраны локально.",
            file=sys.stderr,
        )
        return
    _publish_draft(root, tag, artifacts)
