"""Exchange formats of the system clipboard and foreign drags.

The codecs are pure string work; the test does not need a display.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from volna.files import uri_list


def test_uri_list_encodes_and_round_trips_special_names(tmp_path: Path) -> None:
    names = ("a b.txt", "quote #1", "line\nbreak", "файл.txt")
    paths = tuple(tmp_path / name for name in names)

    text = uri_list.encode_uri_list(paths)

    assert text.endswith("\r\n")
    assert "a%20b.txt" in text
    assert "%23" in text
    assert "%0A" in text
    parsed = uri_list.parse_uri_list(text)
    assert parsed.error is None
    assert parsed.paths == paths
    assert parsed.ignored == 0


def test_uri_list_ignores_comments_and_blank_lines() -> None:
    parsed = uri_list.parse_uri_list(
        "# a comment\r\n\r\nfile:///tmp/a\r\n  # another\r\nfile:///tmp/b"
    )

    assert parsed.paths == (Path("/tmp/a"), Path("/tmp/b"))
    assert parsed.ignored == 0


def test_uri_list_accepts_only_local_file_uris() -> None:
    parsed = uri_list.parse_uri_list(
        "\n".join(
            [
                "file:///tmp/ok",
                "file://localhost/tmp/localhost",
                "http://example.com/a",
                "trash:///",
                "file://remotehost/tmp/a",
                "file:///tmp/a?query",
                "file:///tmp/a#fragment",
                "file:///",
                "file://",
                "file:relative",
                "not a uri",
            ]
        )
    )

    assert parsed.paths == (Path("/tmp/ok"), Path("/tmp/localhost"))
    assert parsed.ignored == 9


def test_uri_list_normalizes_and_deduplicates_paths() -> None:
    parsed = uri_list.parse_uri_list(
        "file:///tmp/../etc/passwd\nfile:///etc/passwd\nfile:///etc/./passwd"
    )

    assert parsed.paths == (Path("/etc/passwd"),)
    assert parsed.ignored == 2


def test_uri_list_rejects_invalid_utf8_and_too_large_input() -> None:
    invalid = uri_list.parse_uri_list(b"file:///tmp/\xff")
    assert invalid.paths == ()
    assert invalid.error is not None

    large = uri_list.parse_uri_list(
        ("file:///tmp/" + "a" * uri_list.MAX_TEXT_BYTES).encode()
    )
    assert large.paths == ()
    assert large.error is not None


def test_gnome_copied_files_round_trips_copy_and_cut(tmp_path: Path) -> None:
    paths = (tmp_path / "a", tmp_path / "b")

    for cut in (False, True):
        text = uri_list.encode_gnome_copied_files(paths, cut=cut)
        assert text.splitlines()[0] == ("cut" if cut else "copy")
        parsed = uri_list.parse_gnome_copied_files(text)
        assert parsed is not None
        assert parsed.cut is cut
        assert parsed.paths == paths

    assert uri_list.parse_gnome_copied_files("move\nfile:///tmp/a") is None
    assert uri_list.parse_gnome_copied_files("") is None


def test_kde_cut_marker_reads_the_first_character() -> None:
    assert uri_list.read_kde_cut("1") is True
    assert uri_list.read_kde_cut("0") is False
    assert uri_list.read_kde_cut(b"1\x00") is True
    assert uri_list.read_kde_cut("") is None
    assert uri_list.read_kde_cut("2") is None


def test_text_paths_and_names_have_one_entry_per_line(tmp_path: Path) -> None:
    paths = (tmp_path / "a", tmp_path / "b c")

    assert uri_list.text_paths(paths) == f"{paths[0]}\n{paths[1]}"
    assert uri_list.text_paths(paths[:1]) == str(paths[0])
    assert uri_list.text_names(("a.txt", "b.txt")) == "a.txt\nb.txt"
    assert uri_list.text_names(("a.txt",)) == "a.txt"


@pytest.mark.parametrize("cut", [False, True])
def test_kde_marker_round_trip(cut: bool) -> None:
    assert uri_list.encode_kde_cut(cut) == ("1" if cut else "0")
