"""Interface localization with gettext (issue #138).

The source strings are English; ``locale/en`` keeps them and ``locale/ru``
holds the Russian translation. The language is chosen from the process
environment on startup, the same variables GNU gettext uses; an unsupported
or C locale falls back to English so the application is usable without a
matching translation.

The contract lives in ``design/decisions/product/localization.md``.
"""

from __future__ import annotations

import gettext as _gettext
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

from .paths import SettingsPaths
from .smallfile import read_small_text

DOMAIN = "volna"
SUPPORTED_LANGUAGES = ("ru", "en")
SYSTEM_LANGUAGE = "system"
FALLBACK_LANGUAGE = "en"

_C_LOCALES = frozenset({"C", "POSIX"})
_MAX_SETTINGS_BYTES = 1 << 20


def _normalize(tag: str) -> str:
    """``ru_RU.UTF-8``/``ru-RU`` -> ``ru``; encoding and modifiers drop."""
    base = tag.split(".", 1)[0].split("@", 1)[0]
    return base.replace("-", "_").split("_", 1)[0].lower()


def _is_c_locale(locale: str) -> bool:
    return locale in _C_LOCALES or locale.split(".", 1)[0] in _C_LOCALES


def select_language(
    environ: Mapping[str, str],
    preference: str = SYSTEM_LANGUAGE,
) -> str:
    """The supported language code for ``environ``.

    An explicit ``ru``/``en`` preference wins. ``system`` (or anything else)
    follows the process environment: the effective locale comes from
    ``LC_ALL``, ``LC_MESSAGES`` or ``LANG`` (first non-empty); a C/POSIX locale
    keeps the English fallback. Otherwise ``LANGUAGE`` is a colon-separated
    preference list, then the locale itself. The first supported candidate
    wins; nothing supported gives the fallback.
    """
    if preference in SUPPORTED_LANGUAGES:
        return preference

    locale = next(
        (
            environ[name]
            for name in ("LC_ALL", "LC_MESSAGES", "LANG")
            if environ.get(name)
        ),
        "",
    )
    if not locale or _is_c_locale(locale):
        return FALLBACK_LANGUAGE

    preferred = environ.get("LANGUAGE", "")
    candidates = [part for part in preferred.split(":") if part]
    if not candidates:
        candidates = [locale]

    for candidate in candidates:
        code = _normalize(candidate)
        if code in SUPPORTED_LANGUAGES:
            return code

    return FALLBACK_LANGUAGE


def _localedirs() -> list[Path]:
    override = os.environ.get("VOLNA_LOCALEDIR")
    if override:
        return [Path(part) for part in override.split(os.pathsep) if part]

    candidates = [
        # Source checkout: src/volna/i18n.py -> <repo>/locale.
        Path(__file__).resolve().parents[2] / "locale",
        # Wheel install: force-included under the package directory.
        Path(__file__).resolve().parent / "locale",
        Path(sys.prefix) / "share" / "locale",
        Path("/usr/local/share/locale"),
        Path("/usr/share/locale"),
    ]
    return candidates


def _translation_for(language: str) -> _gettext.NullTranslations | None:
    for directory in _localedirs():
        catalog = directory / language / "LC_MESSAGES" / f"{DOMAIN}.mo"
        if catalog.is_file():
            try:
                return _gettext.translation(
                    DOMAIN,
                    localedir=str(directory),
                    languages=[language],
                    fallback=True,
                )
            except (OSError, UnicodeError):
                # A corrupt catalog is a packaging defect; the application
                # still starts and falls back to the source strings or English.
                continue

    return None


_translation: _gettext.NullTranslations = _gettext.NullTranslations()
_language = FALLBACK_LANGUAGE


def setup(
    environ: Mapping[str, str] | None = None,
    *,
    preference: str = SYSTEM_LANGUAGE,
) -> str:
    """Select and load the interface language; returns the chosen code."""
    global _translation, _language

    env = os.environ if environ is None else environ
    chosen = select_language(env, preference)
    candidates = [chosen]
    if chosen != FALLBACK_LANGUAGE:
        candidates.append(FALLBACK_LANGUAGE)
    for language in candidates:
        translation = _translation_for(language)
        if translation is not None:
            _language = language
            _translation = translation
            return _language

    _language = chosen
    _translation = _gettext.NullTranslations()
    return _language


def configure_from_settings(environ: Mapping[str, str] | None = None) -> str:
    """Load the saved language preference before the UI modules are imported.

    The settings file is user data: a missing, unreadable or malformed file
    falls back to the system preference, never to an exception (R-DEGRADE).
    """
    env = os.environ if environ is None else environ
    preference = SYSTEM_LANGUAGE
    paths = SettingsPaths.default(env)
    if paths is not None:
        text, problem = read_small_text(paths.file, _MAX_SETTINGS_BYTES)
        if problem is None and text is not None:
            try:
                raw = json.loads(text)
            except (ValueError, UnicodeDecodeError):
                raw = None
            if isinstance(raw, Mapping):
                value = raw.get("language")
                if isinstance(value, str) and value in (
                    SYSTEM_LANGUAGE,
                    *SUPPORTED_LANGUAGES,
                ):
                    preference = value

    return setup(env, preference=preference)


def language() -> str:
    """The active supported language code (``ru`` or ``en``)."""
    return _language


def _(message: str) -> str:
    """Translate one source string in the active language."""
    return _translation.gettext(message)


def ngettext(singular: str, plural: str, count: int) -> str:
    """Translate a plural message for ``count``."""
    return _translation.ngettext(singular, plural, count)


# The application is a process with one interface language: configure on the
# first import so module-level labels are already in the selected language.
setup()
