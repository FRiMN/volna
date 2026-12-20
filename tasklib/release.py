import os
import re
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

from invoke import Exit

TAG_RE = re.compile(
    r"^v(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-rc\.(?P<rc>[1-9]\d*))?$"
)
RC_SUFFIX_RE = re.compile(r"-rc\.\d+$")
CLIFF = "git-cliff@2.14.2"
STABLE_TAGS_IGNORE = r"v.*-rc\..*"
CHANGELOG = "CHANGELOG.md"
METAINFO = Path("data") / "io.github.frimn.volna.metainfo.xml"
DEPENDENCY_FILES = ("pyproject.toml", "uv.lock")


def _release_fail(message):
    raise Exit(message, code=1)


def _run(command, cwd, check=True):
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        _release_fail(f"не удалось запустить {command[0]}: {exc}")
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        _release_fail(f"команда {' '.join(command)} завершилась с ошибкой: {detail}")
    return result


def _git_release(cwd, *args, check=True):
    return _run(["git", *args], cwd, check=check)


def _release_root():
    result = _run(["git", "rev-parse", "--show-toplevel"], Path.cwd(), check=False)
    if result.returncode != 0:
        _release_fail("release нужно запускать внутри git-репозитория")
    return Path(result.stdout.strip())


def _check_release_repo(root, require_remote):
    branch = _git_release(
        root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False
    )
    if branch.returncode != 0 or branch.stdout.strip() != "main":
        _release_fail("release можно запускать только из ветки main")

    status = _git_release(root, "status", "--porcelain")
    if status.stdout.strip():
        _release_fail("рабочее дерево не чистое: закоммитьте или уберите изменения")

    if _git_release(root, "rev-parse", "--verify", "HEAD", check=False).returncode != 0:
        _release_fail("в репозитории нет коммитов")

    remote = _git_release(root, "remote", "get-url", "origin", check=False)
    if remote.returncode == 0:
        fetched = _git_release(root, "fetch", "--quiet", "origin", "main", check=False)
        if fetched.returncode != 0:
            local_origin_main = _git_release(
                root,
                "rev-parse",
                "--verify",
                "--quiet",
                "refs/remotes/origin/main",
                check=False,
            )
            if local_origin_main.returncode == 0:
                detail = (fetched.stderr or fetched.stdout).strip()
                _release_fail(f"не удалось получить origin/main: {detail}")
    elif require_remote:
        _release_fail("не настроен remote origin")

    behind = _git_release(root, "rev-list", "--count", "HEAD..origin/main", check=False)
    if behind.returncode == 0 and int(behind.stdout.strip() or "0") > 0:
        _release_fail("локальная ветка main отстаёт от origin/main")


def _last_release_tag(root):
    result = _git_release(
        root,
        "describe",
        "--tags",
        "--abbrev=0",
        "--match",
        "v[0-9]*",
        "HEAD",
        check=False,
    )
    if result.returncode != 0:
        return None
    tag = result.stdout.strip()
    if not TAG_RE.match(tag):
        return None
    return tag


def _previous_stable_tag(root):
    result = _git_release(root, "tag", "--merged", "HEAD", "--list", "v*", check=False)
    stable = []
    for tag in result.stdout.splitlines():
        match = TAG_RE.match(tag)
        if match and match.group("rc") is None:
            stable.append(tag)
    if not stable:
        return None

    def version_key(tag):
        match = TAG_RE.match(tag)
        return tuple(int(match.group(name)) for name in ("major", "minor", "patch"))

    return max(stable, key=version_key)


def _tag_exists(root, tag):
    return (
        _git_release(
            root, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}", check=False
        ).returncode
        == 0
    )


def _changed_dependency_files(root, *diff_args):
    result = _git_release(
        root,
        "diff",
        "--name-only",
        "--no-renames",
        *diff_args,
        "--",
        *DEPENDENCY_FILES,
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def _reject_dependency_changes(files):
    _release_fail(
        "релизный коммит не должен менять зависимости: "
        + ", ".join(files)
        + " — вынесите изменение в отдельный PR с аудитом uv.lock (RELEASING.md §13)"
    )


def _dependency_diff(root, base_tag):
    if base_tag is None:
        base = _git_release(
            root, "hash-object", "-t", "tree", os.devnull
        ).stdout.strip()
    else:
        base = base_tag
    result = _git_release(
        root,
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        base,
        "HEAD",
        "--",
        *DEPENDENCY_FILES,
    )
    return result.stdout


def _bumped_version(root):
    result = _run(
        [
            "uvx",
            CLIFF,
            "--offline",
            "--config",
            "cliff.toml",
            "--bumped-version",
        ],
        root,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        _release_fail(f"git-cliff не смог посчитать версию: {detail}")
    for line in reversed(result.stdout.splitlines()):
        candidate = line.strip()
        if TAG_RE.match(candidate):
            return candidate
    _release_fail(f"git-cliff вернул неожиданную версию: {result.stdout.strip()!r}")


def _new_commits_count(root, last_tag):
    if last_tag is None:
        return 1
    result = _git_release(root, "rev-list", "--count", f"{last_tag}..HEAD")
    return int(result.stdout.strip() or "0")


def _release_version(root, version, rc, last_tag):
    if version is not None and not TAG_RE.match(version):
        _release_fail("некорректная версия: ожидается vX.Y.Z или vX.Y.Z-rc.N")
    if version is not None and _tag_exists(root, version):
        _release_fail(f"тег {version} уже существует: тег не переиспользуется")

    if _new_commits_count(root, last_tag) == 0:
        _release_fail(f"нет новых коммитов после тега {last_tag}")

    if version is not None:
        return version

    bumped = _bumped_version(root)
    if bumped == last_tag:
        _release_fail(f"git-cliff не видит изменений для релиза после {last_tag}")
    if rc:
        if RC_SUFFIX_RE.search(bumped):
            return bumped
        return f"{bumped}-rc.1"
    return RC_SUFFIX_RE.sub("", bumped)


def _cliff_render(root, tag, previous_stable, changelog_exists):
    is_rc = bool(RC_SUFFIX_RE.search(tag))
    command = [
        "uvx",
        CLIFF,
        "--offline",
        "--config",
        "cliff.toml",
    ]
    if is_rc:
        command.extend(["--unreleased", "--tag", tag])
    else:
        command.extend(["--ignore-tags", STABLE_TAGS_IGNORE, "--tag", tag])
        if previous_stable is not None:
            command.append(f"{previous_stable}..HEAD")
    if changelog_exists:
        command.extend(["--strip", "all"])
    result = _run(command, root)
    return result.stdout


def _prepend_section(existing, section):
    marker = "\n## ["
    if marker in existing:
        header, rest = existing.split(marker, 1)
        return f"{header}\n{section.rstrip()}\n\n## [{rest}"
    return f"{existing.rstrip()}\n\n{section.rstrip()}\n"


def _update_metainfo(text, tag, release_date):
    version = tag.removeprefix("v")
    existing = re.search(
        r'<release\b[^>]*\bversion="' + re.escape(version) + r'"[^>]*>',
        text,
    )
    if existing is not None:
        element = existing.group(0)
        if 'date="' in element:
            updated = re.sub(r'\bdate="[^"]*"', f'date="{release_date}"', element)
        elif element.endswith("/>"):
            updated = element[:-2].rstrip() + f' date="{release_date}"/>'
        else:
            updated = element[:-1].rstrip() + f' date="{release_date}">'
        return text[: existing.start()] + updated + text[existing.end() :]

    opening = re.search(r"<releases\b[^>]*>", text)
    entry = (
        f'<release version="{version}" date="{release_date}"><description/></release>\n'
    )
    if opening is not None:
        newline = text.find("\n", opening.end())
        if newline != -1:
            insert_at = newline + 1
            indent_match = re.match(r"[ \t]*", text[insert_at:])
            indent = indent_match.group(0) if indent_match else ""
            if text[insert_at:].lstrip().startswith("</"):
                indent += "  "
            return text[:insert_at] + indent + entry + text[insert_at:]
        return (
            text[: opening.end()] + "\n" + "    " + entry + "  " + text[opening.end() :]
        )

    closing = text.find("</component>")
    if closing == -1:
        _release_fail("в metainfo нет ни <releases>, ни </component>")
    block = (
        "  <releases>\n"
        f'    <release version="{version}" date="{release_date}"><description/></release>\n'
        "  </releases>\n"
    )
    return text[:closing] + block + text[closing:]


def _write_text_atomically(path, content):
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def run_release(dry_run=False, rc=False, version=None):
    """Подготовить релиз: версия, CHANGELOG.md, метаданные, коммит, тег, push."""
    root = _release_root()
    if rc and version is not None:
        _release_fail("флаги --rc и --version взаимоисключающие")

    _check_release_repo(root, require_remote=not dry_run)
    last_tag = _last_release_tag(root)
    tag = _release_version(root, version, rc, last_tag)
    if _tag_exists(root, tag):
        _release_fail(f"тег {tag} уже существует: тег не переиспользуется")

    changelog_path = root / CHANGELOG
    metainfo_path = root / METAINFO
    previous_stable = _previous_stable_tag(root)
    rendered = _cliff_render(root, tag, previous_stable, changelog_path.exists())

    if dry_run:
        print(f"Версия релиза: {tag}")
        base = f"тега {last_tag}" if last_tag else "начала истории"
        dependency_diff = _dependency_diff(root, last_tag)
        if dependency_diff.strip():
            print(f"Изменения зависимостей относительно {base}:")
            print(dependency_diff.rstrip())
        else:
            print(f"Зависимости не менялись относительно {base}.")
        if changelog_path.exists():
            preview = _prepend_section(
                changelog_path.read_text(encoding="utf-8"),
                rendered,
            )
        else:
            preview = rendered
        print(preview)
        return

    previous_head = _git_release(root, "rev-parse", "HEAD").stdout.strip()
    release_date = date.today().isoformat()
    metainfo_text = None
    if metainfo_path.is_file():
        old_metainfo = metainfo_path.read_text(encoding="utf-8")
        new_metainfo = _update_metainfo(old_metainfo, tag, release_date)
        try:
            ET.fromstring(new_metainfo)
        except ET.ParseError as exc:
            _release_fail(f"обновлённый metainfo не разбирается: {exc}")
        if new_metainfo != old_metainfo:
            metainfo_text = new_metainfo

    if changelog_path.exists():
        new_changelog = _prepend_section(
            changelog_path.read_text(encoding="utf-8"),
            rendered,
        )
    else:
        new_changelog = rendered
    _write_text_atomically(changelog_path, new_changelog)
    if metainfo_text is not None:
        _write_text_atomically(metainfo_path, metainfo_text)

    files = [CHANGELOG]
    if metainfo_text is not None:
        files.append(str(METAINFO))
    _git_release(root, "add", *files)
    staged_dependencies = _changed_dependency_files(root, "--cached")
    if staged_dependencies:
        _reject_dependency_changes(staged_dependencies)
    if _git_release(root, "diff", "--cached", "--quiet", check=False).returncode == 0:
        _release_fail("нет изменений для релизного коммита")

    _git_release(root, "commit", "-m", f"chore(release): {tag}")
    committed_dependencies = _changed_dependency_files(root, previous_head, "HEAD")
    if committed_dependencies:
        # A commit hook can stage dependency files after the clean-tree check;
        # drop the release commit so nothing is tagged or pushed.
        _git_release(root, "reset", "--hard", previous_head)
        _reject_dependency_changes(committed_dependencies)
    commit = _git_release(root, "rev-parse", "HEAD").stdout.strip()
    _git_release(root, "tag", "-s", "-m", f"Release {tag}", tag)
    _git_release(root, "push", "--atomic", "origin", "main", tag)
    print(f"Релиз {tag} создан и отправлен: коммит {commit}, тег {tag}")
