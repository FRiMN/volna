"""Moving a path with the directory that contained it.

Both forms are used by the rename feature: a listing path is text (the views
and the selection keep ``str`` paths), a tab, a history entry and a bookmark
are ``Path``. The rule is one: the directory itself and everything below it.
"""

from __future__ import annotations

from pathlib import Path

from volna.rebasing import rebase_path, rebase_text


def test_the_directory_itself_moves() -> None:
    assert rebase_path(Path("/a/b"), Path("/a/b"), Path("/a/c")) == Path("/a/c")
    assert rebase_text("/a/b", "/a/b", "/a/c") == "/a/c"


def test_a_descendant_keeps_its_relative_place() -> None:
    assert rebase_path(Path("/a/b/c/d"), Path("/a/b"), Path("/x/y")) == Path("/x/y/c/d")
    assert rebase_text("/a/b/c/d", "/a/b", "/x/y") == "/x/y/c/d"


def test_a_common_prefix_that_is_not_the_directory_is_not_matched() -> None:
    assert rebase_path(Path("/a/bc"), Path("/a/b"), Path("/x")) is None
    assert rebase_text("/a/bc", "/a/b", "/x") is None


def test_a_sibling_is_elsewhere() -> None:
    assert rebase_path(Path("/a/c"), Path("/a/b"), Path("/x")) is None
    assert rebase_text("/a/c", "/a/b", "/x") is None


def test_the_root_moves_every_absolute_path() -> None:
    assert rebase_path(Path("/a"), Path("/"), Path("/x")) == Path("/x/a")
    assert rebase_text("/a", "/", "/x") == "/x/a"


def test_moving_to_the_root_does_not_double_the_separator() -> None:
    assert rebase_path(Path("/a/b"), Path("/a"), Path("/")) == Path("/b")
    assert rebase_text("/a/b", "/a", "/") == "/b"
