"""The file's type as a listing icon uses it: MIME by name, without reading.

:func:`volna.naming.content_icon` stays the fallback glyph. The desktop MIME
database names the type (``application/pdf``), and the icon theme paints it;
a type it cannot name keeps our neutral glyph
(design/decisions/view/file-type-icons.md).

The guess is name-only (``Gio.content_type_guess(name, None)``): reading file
content would be a syscall per listing entry, and the listing already decides
what deserves a preview from extensions for the same reason
(``thumbnails.media``). A name with no known type — ``.bin``, ``.iso``, a file
without an extension — is therefore *no type*, not a wrong one; only the «все
из темы» mode still asks the theme, through the unknown-type icon chain.

No GTK here: MIME lookups work without a display, so the policy is tested
without one.
"""

from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gio", "2.0")

from gi.repository import Gio  # noqa: E402

# The desktop's answer for "I have no idea": every unknown file would get the
# same generic face, so the caller shows our own glyph instead.
# The MIME type the desktop uses for a directory; its icon chain is how a
# folder icon is found when folders come from the theme.
DIRECTORY_MIME = "inode/directory"

_GENERIC_MIME = frozenset({"application/octet-stream"})

# A theme ships these for types it does not know. They are not a type icon:
# taking one would repaint unknown files with the theme's document glyph and
# lose both our fallback and the difference between the two.
_GENERIC_ICON_STEMS = frozenset(
    {
        "application-octet-stream",
        "application-x-generic",
        "text-x-generic",
    }
)

# Caches are keyed by what decides the answer, not by the file: the MIME
# database is asked once per extension per session (the guess costs ~18 µs,
# which a listing pays per entry otherwise).
_MIME: dict[str, str | None] = {}
_DESCRIPTIONS: dict[str, str] = {}


def mime_for(name: str) -> str | None:
    """The MIME type ``name`` implies, or ``None`` when it implies nothing.

    A ``.tar.gz`` is one type, not a ``.gz``, so the last two suffixes are part
    of the cache key; a name without a suffix is its own key because the
    database also matches literal names (``README``, ``Makefile``). The key is
    scanned with ``rfind`` rather than built with ``PurePath``: a listing calls
    this once per entry, and the path object was 3 µs against ~0.4 µs here.
    """
    key = _cache_key(name)
    if key in _MIME:
        return _MIME[key]

    guessed, _uncertain = Gio.content_type_guess(name, None)
    found = None if guessed in _GENERIC_MIME else guessed
    _MIME[key] = found
    return found


def _cache_key(name: str) -> str:
    lowered = name.lower()
    last = lowered.rfind(".")
    if last <= 0:
        return lowered

    previous = lowered.rfind(".", 0, last)
    return lowered[previous:] if previous > 0 else lowered[last:]


def description(mime: str) -> str:
    """The type's localized name («Документ PDF»), for the accessible label."""
    found = _DESCRIPTIONS.get(mime)
    if found is None:
        found = Gio.content_type_get_description(mime) or mime
        _DESCRIPTIONS[mime] = found

    return found


def icon_names(mime: str) -> tuple[str, ...]:
    """Icon names the desktop suggests for ``mime``, most specific first."""
    icon = Gio.content_type_get_icon(mime)
    if not isinstance(icon, Gio.ThemedIcon):
        return ()

    return tuple(icon.get_names())


def pick_icon(
    mime: str, has_icon: Callable[[str], bool], *, generic: bool = False
) -> str | None:
    """The first suggested icon this theme really has.

    With ``generic=False`` the theme's generic fallbacks are skipped: they say
    "some file", not which type, and taking one would repaint every unknown
    file with the theme's own document glyph. ``generic=True`` is the «все из
    темы» mode, where exactly those fallbacks are wanted.

    ``has_icon`` is injected so the policy is covered without a running theme:
    a widget test proves the real lookup, a unit test proves the order.
    """
    for name in icon_names(mime):
        if not generic and _is_generic(name):
            continue
        if has_icon(name):
            return name

    return None


def _is_generic(name: str) -> bool:
    return name.removesuffix("-symbolic") in _GENERIC_ICON_STEMS
