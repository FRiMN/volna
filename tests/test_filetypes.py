"""File type by name: the MIME type behind a listing icon's face.

The guesses come from shared-mime-info through Gio. The assertions use globs
every desktop database defines, so they do not pin a distributor's file.
"""

from __future__ import annotations

import pytest

from volna import filetypes


def test_a_known_suffix_names_the_type() -> None:
    assert filetypes.mime_for("report.pdf") == "application/pdf"
    assert filetypes.mime_for("photo.png") == "image/png"


def test_a_compound_suffix_is_one_type() -> None:
    """``.tar.gz`` is a compressed tar, not a bare gzip stream."""
    assert filetypes.mime_for("bundle.tar.gz") == "application/x-compressed-tar"


def test_a_plain_gzip_does_not_share_the_tars_answer() -> None:
    """The key holds the last two suffixes, so ``.tar.gz`` and ``.gz`` differ.

    A key made of the last suffix alone would answer one of them with the
    other's type for the rest of the session.
    """
    assert filetypes.mime_for("bundle.tar.gz") == "application/x-compressed-tar"
    assert filetypes.mime_for("stream.gz") == "application/gzip"


def test_a_name_without_a_type_stays_unknown() -> None:
    """The file is never read, so an opaque name carries no type."""
    assert filetypes.mime_for("program.bin") is None
    assert filetypes.mime_for("no-extension") is None


def test_a_literal_name_is_guessed_too() -> None:
    assert filetypes.mime_for("README") == "text/x-readme"


def test_the_database_is_asked_once_per_name_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def guess(name: str, data: bytes | None) -> tuple[str, bool]:
        calls.append(name)
        return "application/pdf", False

    monkeypatch.setattr(filetypes.Gio, "content_type_guess", guess)

    # A private suffix, so a cached entry from another test cannot answer.
    assert filetypes.mime_for("first.volna-cache") == "application/pdf"
    assert filetypes.mime_for("second.volna-cache") == "application/pdf"

    assert calls == ["first.volna-cache"]


def test_the_description_is_the_localized_type_name() -> None:
    assert "PDF" in filetypes.description("application/pdf")


def test_a_directory_has_its_own_icon_chain() -> None:
    """The folder face comes from the same MIME database, not a special case."""
    names = filetypes.icon_names(filetypes.DIRECTORY_MIME)

    assert "inode-directory" in names
    assert "folder" in names


def test_the_first_available_folder_icon_is_taken() -> None:
    available = {"folder"}

    picked = filetypes.pick_icon(
        filetypes.DIRECTORY_MIME, lambda name: name in available
    )

    assert picked == "folder"


def test_a_specific_icon_wins_over_the_generic_fallback() -> None:
    available = {"application-pdf", "x-office-document", "text-x-generic"}

    picked = filetypes.pick_icon("application/pdf", lambda name: name in available)

    assert picked == "application-pdf"


def test_the_next_specific_name_is_used_when_the_first_is_missing() -> None:
    """A theme may know the family of the type without knowing the type."""
    available = {"x-office-document"}

    picked = filetypes.pick_icon("application/pdf", lambda name: name in available)

    assert picked == "x-office-document"


def test_a_generic_only_answer_gives_no_icon() -> None:
    """Keeping our glyph is the point: a theme's generic face is not a type.

    ``text/plain`` suggests ``text-plain`` first and ``text-x-generic`` after
    it; a theme with only the generic one must not repaint every text file.
    """
    available = {"text-x-generic", "text-x-generic-symbolic"}

    assert filetypes.pick_icon("text/plain", lambda name: name in available) is None


def test_the_generic_face_is_taken_when_the_mode_allows_it() -> None:
    """«Все иконки из системной темы» is exactly the generic fallback mode."""
    available = {"text-x-generic", "text-x-generic-symbolic"}

    picked = filetypes.pick_icon(
        "text/plain", lambda name: name in available, generic=True
    )

    assert picked == "text-x-generic"


def test_the_unknown_type_chain_is_generic() -> None:
    available = {"application-octet-stream", "application-x-generic"}

    picked = filetypes.pick_icon(
        "application/octet-stream", lambda name: name in available, generic=True
    )

    assert picked == "application-octet-stream"


def test_a_symbolic_type_icon_is_acceptable() -> None:
    """A monochrome variant is still a type icon and follows the app's colour."""
    available = {"application-pdf-symbolic"}

    picked = filetypes.pick_icon("application/pdf", lambda name: name in available)

    assert picked == "application-pdf-symbolic"


def test_an_unknown_type_never_takes_the_themes_generic_face() -> None:
    available = {"application-x-generic", "application-x-generic-symbolic"}

    assert (
        filetypes.pick_icon(
            "application/x-volna-nothing", lambda name: name in available
        )
        is None
    )
