import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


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


def run_models(session=None):
    """Напечатать модели сессии, как их видит журнал харнеса."""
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
