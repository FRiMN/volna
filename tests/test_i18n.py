"""Interface localization: language selection, catalogs and live UI switching.

The source strings are English; the catalogs live in ``locale/<lang>/LC_MESSAGES``.
The UI tests run a child process with an explicit locale because the language
is chosen once at process startup, like any gettext application (issue #138).
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from volna.i18n import select_language

ROOT = Path(__file__).resolve().parents[1]
LOCALE = ROOT / "locale"
MANIFEST = ROOT / "src" / "volna" / "themes" / "manifest.toml"


def _field(block: str, name: str) -> str | None:
    pattern = rf'^{re.escape(name)} ((?:"(?:[^"\\]|\\.)*"\s*)+)'
    match = re.search(pattern, block, re.M)
    if match is None:
        return None
    return "".join(
        ast.literal_eval(chunk)
        for chunk in re.findall(r'"(?:[^"\\]|\\.)*"', match.group(1))
    )


def _po_entries(language: str) -> list[tuple[str, str | None, list[str]]]:
    text = (LOCALE / language / "LC_MESSAGES" / "volna.po").read_text(encoding="utf-8")
    entries: list[tuple[str, str | None, list[str]]] = []
    for block in text.split("\n\n"):
        msgid = _field(block, "msgid")
        if msgid is None or msgid == "":
            continue
        plural = _field(block, "msgid_plural")
        forms: list[str] = []
        if plural is None:
            form = _field(block, "msgstr")
            assert form is not None, msgid
            forms = [form]
        else:
            index = 0
            while True:
                form = _field(block, f"msgstr[{index}]")
                if form is None:
                    break
                forms.append(form)
                index += 1
        entries.append((msgid, plural, forms))
    return entries


def _has_cyrillic(text: str) -> bool:
    return any("а" <= char.lower() <= "я" or char in "Ёё" for char in text)


def _source_messages() -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    for path in (ROOT / "src" / "volna").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not (
                isinstance(node.func, ast.Name) and node.func.id in ("_", "ngettext")
            ):
                continue
            assert len(node.args) >= 1
            if node.func.id == "_":
                if isinstance(node.args[0], ast.Constant) and isinstance(
                    node.args[0].value, str
                ):
                    found[node.args[0].value] = None
            else:
                if (
                    len(node.args) >= 2
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                    and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str)
                ):
                    found[node.args[0].value] = node.args[1].value

    own_themes = {
        "dark",
        "light",
        "terracotta",
        "terracotta-loft",
        "terracotta-indigo",
    }
    data = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))
    for theme in data["theme"]:
        if theme["id"] in own_themes:
            found[theme["label"]] = None
    return found


def _unwrapped_cyrillic() -> set[str]:
    """Cyrillic strings outside ``_()``/``ngettext`` that are not data."""
    allowed = {
        # The Russian directory name is filesystem data, not a UI string.
        "Загрузки",
    }
    found: set[str] = set()
    for path in (ROOT / "src" / "volna").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        docs: set[int] = set()
        for node in ast.walk(tree):
            if (
                isinstance(
                    node,
                    (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                )
                and node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                docs.add(id(node.body[0].value))
        parents: dict[ast.AST, ast.AST] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and _has_cyrillic(node.value)
                and id(node) not in docs
            ):
                continue
            if node.value in allowed:
                continue
            current: ast.AST = node
            wrapped = False
            while current in parents:
                parent = parents[current]
                if (
                    isinstance(parent, ast.Call)
                    and isinstance(parent.func, ast.Name)
                    and parent.func.id in ("_", "ngettext")
                ):
                    wrapped = True
                    break
                if isinstance(
                    parent,
                    (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                ):
                    break
                current = parent
            if not wrapped:
                found.add(node.value)
    return found


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({"LANGUAGE": "en", "LC_ALL": "ru_RU.UTF-8"}, "en"),
        ({"LC_ALL": "en_US.UTF-8", "LANG": "ru_RU.UTF-8"}, "en"),
        ({"LC_MESSAGES": "en_US.UTF-8", "LANG": "ru_RU.UTF-8"}, "en"),
        ({"LANG": "en_GB.UTF-8"}, "en"),
        ({"LANG": "ru_RU.UTF-8"}, "ru"),
        ({"LANGUAGE": "ru:en", "LC_ALL": "en_US.UTF-8"}, "ru"),
        ({"LC_ALL": "de_DE.UTF-8"}, "en"),
        ({"LC_ALL": "C", "LANGUAGE": "ru"}, "en"),
        ({"LC_ALL": "POSIX", "LANGUAGE": "ru"}, "en"),
        ({"LANGUAGE": "ru"}, "en"),
        ({"LANGUAGE": "fr", "LC_ALL": "ru_RU.UTF-8"}, "en"),
        ({}, "en"),
    ],
)
def test_language_selection(environ: dict[str, str], expected: str) -> None:
    assert select_language(environ) == expected


def test_an_explicit_language_preference_overrides_the_environment() -> None:
    assert select_language({"LC_ALL": "ru_RU.UTF-8"}, "en") == "en"
    assert select_language({"LC_ALL": "en_US.UTF-8"}, "ru") == "ru"
    assert select_language({"LC_ALL": "de_DE.UTF-8"}, "system") == "en"


def test_the_catalogs_cover_the_source_strings() -> None:
    source = _source_messages()
    for language in ("en", "ru"):
        entries = _po_entries(language)
        assert entries
        catalog = {msgid: plural for msgid, plural, _forms in entries}
        for msgid, plural in source.items():
            assert msgid in catalog, (language, msgid)
            assert catalog[msgid] == plural, (language, msgid)


def test_the_english_catalog_is_complete() -> None:
    entries = _po_entries("en")

    for msgid, plural, forms in entries:
        assert forms, msgid
        assert all(form for form in forms), msgid
        for form in forms:
            assert not _has_cyrillic(form), (msgid, form)
        if plural is None:
            assert forms == [msgid], msgid
        else:
            assert forms == [msgid, plural], msgid


def test_the_russian_catalog_keeps_the_current_texts() -> None:
    entries = _po_entries("ru")
    russian = {msgid: forms for msgid, _plural, forms in entries}

    for msgid, plural, forms in entries:
        assert forms, msgid
        assert all(form for form in forms), msgid
        if plural is not None:
            assert len(forms) == 3, msgid

    assert russian["About"] == ["О программе"]
    assert russian["Version %(version)s"] == ["Версия %(version)s"]
    assert russian["File icons"] == ["Иконки файлов"]
    assert russian["Size"] == ["Размер"]
    assert russian["Journal cleared"] == ["Журнал очищен"]
    assert russian["Delete objects?"] == ["Удалить объекты?"]
    assert russian["Open Trash"] == ["Открыть корзину"]
    assert russian["Default"] == ["По умолчанию"]
    assert russian["Dark"] == ["Тёмная"]
    assert russian["Deleting: %(count)d object"] == [
        "Удаление: %(count)d объект",
        "Удаление: %(count)d объекта",
        "Удаление: %(count)d объектов",
    ]
    assert russian["%(count)d folder"] == [
        "%(count)d папок",
        "%(count)d папок",
        "%(count)d папок",
    ]


def test_the_source_has_no_unwrapped_cyrillic_ui_strings() -> None:
    assert _unwrapped_cyrillic() == set()


def test_msgfmt_checks_both_catalogs(tmp_path: Path) -> None:
    if shutil.which("msgfmt") is None:
        pytest.skip("msgfmt is not installed")

    for language in ("ru", "en"):
        source = LOCALE / language / "LC_MESSAGES" / "volna.po"
        compiled = tmp_path / f"{language}.mo"
        result = subprocess.run(
            ["msgfmt", "--check", "-o", str(compiled), str(source)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stderr
        committed = LOCALE / language / "LC_MESSAGES" / "volna.mo"
        assert committed.read_bytes() == compiled.read_bytes(), (
            f"{committed} is out of date with {source}"
        )


def _run_python(
    code: str,
    *,
    language: str,
    locale: str,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(
        {
            "PYTHONPATH": str(ROOT / "src"),
            "LC_ALL": locale,
            "LC_MESSAGES": locale,
            "LANG": locale,
            "LANGUAGE": language,
        }
    )
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )


def test_unsupported_locale_falls_back_to_english() -> None:
    result = _run_python(
        "import volna.i18n as i; print(i.language(), i._('About'))",
        language="de",
        locale="de_DE.UTF-8",
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "en About"


def _write_language_setting(tmp_path: Path, value: object) -> None:
    directory = tmp_path / "volna"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "settings.json").write_text(
        '{"schema_version": 2, "language": ' + json.dumps(value) + "}",
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("stored", "environment", "expected"),
    [
        ("ru", ("en", "en_US.UTF-8"), "ru О программе"),
        ("en", ("ru_RU", "ru_RU.UTF-8"), "en About"),
        ("system", ("ru_RU", "ru_RU.UTF-8"), "ru О программе"),
        ("system", ("en", "en_US.UTF-8"), "en About"),
        ("fr", ("en", "en_US.UTF-8"), "en About"),
    ],
)
def test_the_saved_language_preference_is_applied_before_the_ui(
    tmp_path: Path,
    stored: str,
    environment: tuple[str, str],
    expected: str,
) -> None:
    _write_language_setting(tmp_path, stored)
    language, locale = environment
    result = _run_python(
        "from volna.i18n import configure_from_settings; "
        "configure_from_settings(); "
        "import volna.i18n as i; "
        "print(i.language(), i._('About'))",
        language=language,
        locale=locale,
        extra_env={"XDG_CONFIG_HOME": str(tmp_path)},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


def test_a_broken_settings_file_falls_back_to_the_system_language(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "volna"
    directory.mkdir(parents=True)
    (directory / "settings.json").write_text("{oops", encoding="utf-8")

    result = _run_python(
        "from volna.i18n import configure_from_settings; "
        "configure_from_settings(); "
        "import volna.i18n as i; "
        "print(i.language(), i._('About'))",
        language="en",
        locale="en_US.UTF-8",
        extra_env={"XDG_CONFIG_HOME": str(tmp_path)},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "en About"


def test_main_applies_the_saved_language_before_importing_ui_modules(
    gtk_display, tmp_path: Path
) -> None:
    _write_language_setting(tmp_path, "ru")
    result = _run_python(
        "import volna.main; "
        "from volna.display.panels import LEFT_SECTIONS; "
        "import volna.i18n as i; "
        "print(i.language(), LEFT_SECTIONS['places'])",
        language="en",
        locale="en_US.UTF-8",
        extra_env={"XDG_CONFIG_HOME": str(tmp_path)},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ru Места"


def test_a_corrupt_catalog_does_not_prevent_startup(tmp_path: Path) -> None:
    catalog = tmp_path / "en" / "LC_MESSAGES" / "volna.mo"
    catalog.parent.mkdir(parents=True)
    catalog.write_bytes(b"not a compiled catalog")

    result = _run_python(
        "import volna.i18n as i; print(i._('About'))",
        language="en",
        locale="en_US.UTF-8",
        extra_env={"VOLNA_LOCALEDIR": str(tmp_path)},
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "About"


def test_formatting_and_pluralization_switch_with_language() -> None:
    code = """
from volna.core import Counters
from volna.i18n import ngettext
from volna.views.format import format_counters, format_date, format_size
print(format_size(1536))
print(format_size(0))
print(format_counters(Counters(1, 4, 2500)))
print(format_date(0.0))
print(' | '.join(
    ngettext('%(count)d event', '%(count)d events', count) % {'count': count}
    for count in (1, 3, 5)
))
"""
    english = _run_python(code, language="en", locale="en_US.UTF-8")
    assert english.returncode == 0, english.stderr
    assert english.stdout.splitlines()[:3] == [
        "1.5 KiB",
        "0 B",
        "1 folder · 4 files (2.4 KiB)",
    ]
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", english.stdout.splitlines()[3]
    )
    assert english.stdout.splitlines()[4] == "1 event | 3 events | 5 events"

    russian = _run_python(code, language="ru_RU", locale="ru_RU.UTF-8")
    assert russian.returncode == 0, russian.stderr
    assert russian.stdout.splitlines()[:3] == [
        "1,5 КиБ",
        "0 Б",
        "1 папок · 4 файлов (2,4 КиБ)",
    ]
    assert russian.stdout.splitlines()[4] == "1 событие | 3 события | 5 событий"


def test_builtin_preset_names_follow_the_language_but_keep_stable_ids() -> None:
    code = """
from volna.display.presets import BUILTIN_PRESETS
print("|".join(preset.display_name for preset in BUILTIN_PRESETS))
print("|".join(preset.name for preset in BUILTIN_PRESETS))
print("|".join(preset.id for preset in BUILTIN_PRESETS))
"""
    english = _run_python(code, language="en", locale="en_US.UTF-8")
    assert english.returncode == 0, english.stderr
    assert english.stdout.splitlines() == [
        "Default|Large icons|No grouping",
        "Default|Large icons|No grouping",
        "default|large-icons|no-grouping",
    ]

    russian = _run_python(code, language="ru_RU", locale="ru_RU.UTF-8")
    assert russian.returncode == 0, russian.stderr
    assert russian.stdout.splitlines() == [
        "По умолчанию|Крупные значки|Без группировки",
        "Default|Large icons|No grouping",
        "default|large-icons|no-grouping",
    ]


def test_language_choice_labels_follow_the_interface_language() -> None:
    code = """
from volna.display import INTERFACE_LANGUAGES
print("|".join(choice.label for choice in INTERFACE_LANGUAGES))
print("|".join(choice.hint for choice in INTERFACE_LANGUAGES))
"""
    english = _run_python(code, language="en", locale="en_US.UTF-8")
    assert english.returncode == 0, english.stderr
    assert english.stdout.splitlines() == [
        "System|Russian|English",
        "Follow the language of the system locale.|Russian interface.|English interface.",
    ]

    russian = _run_python(code, language="ru_RU", locale="ru_RU.UTF-8")
    assert russian.returncode == 0, russian.stderr
    assert russian.stdout.splitlines() == [
        "Системный|Русский|English",
        "Следовать языку системной локали.|Русский интерфейс.|Английский интерфейс.",
    ]


_UI_SCRIPT = r"""
import json
import tempfile
from pathlib import Path

from volna.about_window import AboutWindow
from volna.display import MemoryViewSettingsStore
from volna.files.dialog import FileDeleteDialog
from volna.i18n import language
from volna.journal import Journal, MemoryJournalStore
from volna.trash import TRASH_URI
from volna.window import MainWindow, WindowServices, WindowSnapshot


def walk(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from walk(child)
        child = child.get_next_sibling()


def texts_by_class(root, css_class):
    texts = []
    for widget in walk(root):
        if not widget.has_css_class(css_class):
            continue
        if hasattr(widget, "get_text"):
            texts.append(widget.get_text())
        elif hasattr(widget, "get_label"):
            texts.append(widget.get_label())
    return texts


with tempfile.TemporaryDirectory() as temp:
    window = MainWindow(
        snapshot=WindowSnapshot(start_path=Path(temp)),
        services=WindowServices(
            settings_store=MemoryViewSettingsStore(),
            trash_uri=TRASH_URI,
        ),
    )
    menu = texts_by_class(window, "volna-menu-label")
    bottom = [
        window._bottom.tab_buttons[key].get_label()
        for key in ("ops", "journal", "selection")
    ]
    panel = window._left.title_label.get_text()

    about = AboutWindow(window)
    about_title = texts_by_class(about.widget, "volna-about-title")[0]
    about_close = texts_by_class(about.widget, "volna-about-close")[0]

    dialog = FileDeleteDialog(window)
    dialog.open_set(count=2, on_confirm=lambda: None)
    dialog_texts = []
    for widget in walk(dialog.widget):
        if hasattr(widget, "get_text") and widget.get_text():
            dialog_texts.append(widget.get_text())
        elif hasattr(widget, "get_label") and widget.get_label():
            dialog_texts.append(widget.get_label())

    journal = Journal(MemoryJournalStore())
    journal.clear()
    message = journal.events()[-1].message
    result = {
        "language": language(),
        "menu": menu,
        "bottom": bottom,
        "panel": panel,
        "about_title": about_title,
        "about_close": about_close,
        "dialog": dialog_texts,
        "message": message,
    }
    print(json.dumps(result, ensure_ascii=False))
    window._on_close_request()
    window.destroy()
"""


@pytest.mark.parametrize(
    ("language", "locale", "expected"),
    [
        (
            "ru_RU",
            "ru_RU.UTF-8",
            {
                "language": "ru",
                "menu_about": "О программе",
                "menu_tab": "Новая вкладка",
                "bottom": ["Операции", "Журнал", "Выделение"],
                "panel": "Места",
                "about_title": "О программе",
                "about_close": "Закрыть",
                "dialog_title": "Удалить объекты?",
                "dialog_text": "Будет удалено объектов: 2.",
                "message": "Журнал очищен",
            },
        ),
        (
            "en",
            "en_US.UTF-8",
            {
                "language": "en",
                "menu_about": "About",
                "menu_tab": "New tab",
                "bottom": ["Operations", "Journal", "Selection"],
                "panel": "Places",
                "about_title": "About",
                "about_close": "Close",
                "dialog_title": "Delete objects?",
                "dialog_text": "Objects to delete: 2.",
                "message": "Journal cleared",
            },
        ),
    ],
)
def test_language_switch_changes_menu_dialog_panels_and_messages(
    gtk_display,
    language: str,
    locale: str,
    expected: dict[str, object],
) -> None:
    import json

    result = _run_python(_UI_SCRIPT, language=language, locale=locale)

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["language"] == expected["language"]
    assert expected["menu_about"] in data["menu"]
    assert expected["menu_tab"] in data["menu"]
    assert data["bottom"] == expected["bottom"]
    assert data["panel"] == expected["panel"]
    assert data["about_title"] == expected["about_title"]
    assert data["about_close"] == expected["about_close"]
    assert expected["dialog_title"] in data["dialog"]
    assert any(expected["dialog_text"] in text for text in data["dialog"])
    assert data["message"] == expected["message"]
