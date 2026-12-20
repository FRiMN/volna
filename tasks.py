from invoke import task

from tasklib.artifacts import run_artifacts
from tasklib.deb import run_deb
from tasklib.models import run_models
from tasklib.release import run_release
from tasklib.security import run_security


@task
def models(c, session=None):
    """Все модели, участвовавшие в решении (lead + субагенты) — из журнала сессии харнеса.

    Формат вывода: по строке `модель / провайдер`, отсортировано. Внешние субагенты
    (codex, claude-code) локальной записи о модели не оставляют — их модель, если
    важна, дописывай вручную.
    """
    run_models(session)


@task
def artifacts(c, tag=None, dry_run=False):
    """Собрать артефакты релиза из подписанного тега и черновик GitHub Release.

    Тег `--tag vX.Y.Z` (можно не передавать — берётся последний релизный тег).
    Собирает детерминированный `volna-X.Y.Z.tar.gz`, `SHA256SUMS` и подпись
    `.sig` ключом подписанного тега; создаёт или обновляет draft GitHub Release
    (для rc — prerelease) с этими файлами. `--dry-run` только собирает и
    подписывает артефакты локально, не обращаясь к `gh`.
    """
    run_artifacts(tag=tag, dry_run=dry_run)


@task
def deb(c, tag=None, output=None):
    """Собрать Debian-исходник (.dsc) из подписанного тега для OBS.

    Тег `--tag vX.Y.Z` или `vX.Y.Z-rc.N` (можно не передавать — берётся
    последний релизный тег). Исходники берутся из тега, `debian/` — из чистого
    рабочего дерева; версия из `debian/changelog` сверяется с тегом. Готовые
    `.dsc`, `orig.tar.gz` и `debian.tar.gz` кладутся в `dist/debian/` (или в
    `--output DIR`).
    """
    run_deb(tag=tag, output=output)


@task
def release(
    c,
    dry_run=False,
    rc=False,
    version=None,
    prepare=False,
    tag=None,
):
    """Подготовить релизный PR, показать черновик или поставить подписанный тег.

    Версия считается git-cliff из conventional-коммитов; `--rc` даёт
    кандидата `vX.Y.Z-rc.N`, без `--rc` — финал. `--prepare` создаёт ветку
    `release/<tag>` с релизным коммитом (CHANGELOG.md, метаданные,
    debian/changelog) и не ставит тег; `--dry-run` только печатает версию и
    changelog; `--tag TAG` после merge релизного PR проверяет main и ставит
    подписанный тег. `--version` задаёт тег явно.
    """
    run_release(
        dry_run=dry_run,
        rc=rc,
        version=version,
        prepare=prepare,
        tag=tag,
    )


@task
def security(c):
    """Проверка OWASP-следа PR и итогового диффа перед релизом (RELEASING.md §13).

    Печатает коммиты с прошлого релизного тега, merged PR без метки
    `security/owasp-passed` и diffstat `git diff <тег>..HEAD`. Без `gh` или
    сети предупреждает и завершается успешно: коммиты и diffstat считаются
    локально, список PR тогда сверяется вручную.
    """
    run_security()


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
