import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from invoke import task


def _sessions_root():
    """Корень хранилища сессий: $DSH_HOME/sessions или ~/.dsh/sessions."""
    home = os.environ.get("DSH_HOME")
    base = Path(home) if home else Path.home() / ".dsh"
    return base / "sessions"


def _session_dir(session_id, sessions_root=None):
    """Найти каталог сессии по её id под корнем харнеса (~/.dsh/sessions).

    Корень содержит каталоги, закодированные из рабочего каталога (например
    `--home-nik-code-my-volna--`); внутри них лежат сессии по своему id. Суб-
    агентские сессии лежат в том же каталоге, что и родительская.
    """
    root = Path(sessions_root) if sessions_root else _sessions_root()
    if not root.is_dir():
        return None
    for entry in root.iterdir():
        if entry.is_dir() and (entry / session_id).is_dir():
            return entry / session_id
    return None


def _collect_models(session_dir, children):
    """Модели (provider, model) и дочерние сессии из журнала одной сессии."""
    models = set()
    log = session_dir / "session.v4.jsonl.zstd"
    if not log.is_file():
        return models
    try:
        raw = subprocess.run(
            ["zstd", "-d", "-c", str(log)],
            capture_output=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return models
    for line in raw.decode("utf-8", "replace").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        data = event.get("data") or {}
        if kind in ("model/selection", "request/context"):
            if data.get("provider") and data.get("model"):
                models.add((data["provider"], data["model"]))
        elif kind == "subagent/descriptor":
            if data.get("agentProvider") and data.get("agentModel"):
                models.add((data["agentProvider"], data["agentModel"]))
        elif kind == "subagent/catalog":
            child_id = data.get("childId")
            if child_id:
                children.add(child_id)
    return models


@task
def models(c, session=None):
    """Все модели, участвовавшие в решении (lead + субагенты) — из журнала сессии харнеса.

    Формат вывода: по строке `модель / провайдер`, отсортировано. Внешние субагенты
    (codex, claude-code) локальной записи о модели не оставляют — их модель, если
    важна, дописывай вручную.
    """
    session_id = session or os.environ.get("DSH_SESSION_ID")
    if not session_id:
        print(
            "Не найден id сессии: задай DSH_SESSION_ID или передай --session <id>",
            file=sys.stderr,
        )
        return

    if shutil.which("zstd") is None:
        print("Не найден `zstd` — распаковать журнал сессии нечем", file=sys.stderr)
        return

    session_dir = _session_dir(session_id)
    if session_dir is None:
        print(f"Сессия {session_id} не найдена под ~/.dsh/sessions", file=sys.stderr)
        return

    # Родительская и все дочерние сессии лежат в одном каталоге (рабочий каталог
    # в закодированном виде), поэтому детей ищем прямо рядом с родителем.
    root = session_dir.parent
    seen = set()
    queue = [session_id]
    models = set()
    while queue:
        current = queue.pop()
        if current in seen:
            continue
        seen.add(current)
        current_dir = root / current
        if not current_dir.is_dir():
            continue
        children = set()
        models |= _collect_models(current_dir, children)
        queue.extend(children - seen)

    for provider, model in sorted(models):
        print(f"{model} / {provider}")


@task
def deps(c):
    """Установить системные зависимости: GIR-типелибы GTK4 и Xvfb для виджет-тестов (нужен sudo)"""
    # Без Xvfb `tests/conftest.py` пропускает виджетные тесты локально и падает
    # в CI; без libXtst пропускаются тесты, которым нужен синтетический
    # указатель (R-GTK-TESTS). Остальное приходит зависимостями пакетов.
    c.run("sudo apt-get install -y gir1.2-gtk-4.0 gir1.2-graphene-1.0 xvfb libxtst6")


@task
def venv(c):
    """Пересоздать окружение на системном Python 3.12 (PyGObject из system-site-packages)"""
    c.run("uv venv --clear --system-site-packages --python /usr/bin/python3.12")
    c.run("uv sync")


@task
def hooks(c):
    """Включить git-хуки из .githooks (один раз после клонирования).
    Отключить: `git config --unset core.hooksPath`.
    """
    c.run("git config core.hooksPath .githooks")


@task
def check(c):
    """Проверка кода (ruff)"""
    c.run("uv run ruff check")


@task
def fmt(c):
    """Форматирование кода (ruff)"""
    c.run("uv run ruff format")


@task
def types(c):
    """Проверка типов (mypy, strict)"""
    c.run("uv run mypy")


@task
def testing(c):
    """Запуск тестов"""
    c.run("uv run pytest")


@task(pre=[check, types])
def static(c):
    """Статический гейт: линт, формат, типы (без тестов)"""
    c.run("uv run ruff format --check")


@task(pre=[static])
def verify(c):
    """Полный гейт: статика и тесты — то, что должен пройти каждый пуш"""
    c.run("uv run pytest")
