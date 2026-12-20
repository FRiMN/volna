"""Pre-release security check: OWASP trail of merged PRs and final diff stat."""

import json
import shutil
import subprocess
import sys
from datetime import datetime

from .release import _git_release, _last_release_tag, _release_root

SECURITY_LABEL = "security/owasp-passed"
GH_TIMEOUT = 60
# Хеш пустого дерева git: диапазон «от начала истории», пока релизного тега нет.
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _parse_timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _label_names(pr):
    names = []
    for label in pr.get("labels") or []:
        name = label.get("name") if isinstance(label, dict) else label
        if isinstance(name, str):
            names.append(name)
    return names


def _pr_merge_oid(pr):
    merge = pr.get("mergeCommit")
    if isinstance(merge, dict):
        return merge.get("oid")
    if isinstance(merge, str):
        return merge
    return None


def _pr_in_range(root, pr, last_tag):
    """Входит ли merged PR в диапазон после прошлого тега.

    Основной признак — коммит слияния в `(last_tag, HEAD]`. Если `gh` его не
    отдал, берём время слияния относительно времени тега; если нет и его,
    оставляем PR в списке: пропустить непроверенный PR хуже лишней строки.
    """
    oid = _pr_merge_oid(pr)
    if oid:
        known = (
            _git_release(
                root, "cat-file", "-e", f"{oid}^{{commit}}", check=False
            ).returncode
            == 0
        )
        if known:
            if (
                _git_release(
                    root, "merge-base", "--is-ancestor", oid, "HEAD", check=False
                ).returncode
                != 0
            ):
                return False
            if last_tag is None:
                return True
            return (
                _git_release(
                    root,
                    "merge-base",
                    "--is-ancestor",
                    oid,
                    last_tag,
                    check=False,
                ).returncode
                != 0
            )
    merged_at = _parse_timestamp(pr.get("mergedAt"))
    if merged_at is not None and last_tag is not None:
        tag_time = _parse_timestamp(
            _git_release(
                root, "show", "-s", "--format=%cI", last_tag, check=False
            ).stdout.strip()
        )
        if tag_time is not None:
            return merged_at > tag_time
    return True


def _fetch_merged_prs(root):
    """Вернуть (список PR, причина_отказа).

    Сеть и `gh` необязательны: без них шаг остаётся выполнимым вручную
    (R-DEGRADE), поэтому ошибка возвращается строкой, а не исключением.
    """
    if shutil.which("gh") is None:
        return None, "gh не найден в PATH"
    try:
        result = subprocess.run(
            [
                "gh",
                "pr",
                "list",
                "--state",
                "merged",
                "--limit",
                "500",
                "--json",
                "number,title,labels,mergeCommit,mergedAt",
            ],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return None, f"gh не ответил за {GH_TIMEOUT} с"
    except OSError as exc:
        return None, f"не удалось запустить gh: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return None, f"gh завершился с ошибкой: {detail or result.returncode}"
    try:
        prs = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return None, f"gh вернул не JSON: {exc}"
    if not isinstance(prs, list):
        return None, "gh вернул не список PR"
    return prs, None


def run_security():
    """Проверка OWASP-следа PR и итогового диффа перед релизом (RELEASING.md §13).

    Печатает коммиты с прошлого релизного тега, merged PR без метки
    `security/owasp-passed` и diffstat `git diff <тег>..HEAD`. Без `gh` или
    сети предупреждает и завершается успешно: коммиты и diffstat считаются
    локально, список PR тогда сверяется вручную.
    """
    root = _release_root()
    last_tag = _last_release_tag(root)
    base = last_tag or EMPTY_TREE

    if last_tag is None:
        print("Прошлого релизного тега нет — проверяется вся история.")
    else:
        print(f"Прошлый релизный тег: {last_tag}")

    commits = _git_release(
        root,
        "log",
        "--format=%h %s",
        f"{base}..HEAD" if last_tag else "HEAD",
    ).stdout.splitlines()
    print(f"\nКоммиты с прошлого тега ({len(commits)}):")
    for line in commits:
        print(f"  {line}")

    prs, failure = _fetch_merged_prs(root)
    if failure is not None:
        print(
            "Предупреждение: список PR не получен "
            f"({failure}). Сверь merged PR вручную на GitHub: "
            "метка security/owasp-passed и комментарий-след; "
            "коммиты и diffstat ниже посчитаны локально.",
            file=sys.stderr,
        )
    else:
        in_range = [pr for pr in prs if _pr_in_range(root, pr, last_tag)]
        missing = [pr for pr in in_range if SECURITY_LABEL not in _label_names(pr)]
        print(f"\nPR с прошлого тега без метки {SECURITY_LABEL}: {len(missing)}")
        for pr in sorted(missing, key=lambda item: item.get("number", 0)):
            number = pr.get("number", "?")
            title = pr.get("title", "")
            print(f"  #{number} {title}")
        if not missing:
            print("  нет")
        print(
            "  Проверь также комментарий-след на каждом PR: дата, cheat sheets, "
            "находки, вердикт."
        )

    diffstat = _git_release(root, "diff", "--stat", f"{base}..HEAD").stdout
    print(f"\nDiffstat итогового диффа {base}..HEAD:")
    print(diffstat.rstrip() or "  (изменений нет)")
    print(
        "\nФокус просмотра: разбор путей и симлинков, FIFO/устройства, запуск "
        "процессов, корзина, разбор медиа."
    )
    print(
        "След (дата, cheat sheets, находки, вердикт) запиши в PR или issue "
        "выпуска (RELEASING.md §13)."
    )
