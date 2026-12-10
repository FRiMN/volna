"""Session reading positions and the folder to reveal on the way up."""

from __future__ import annotations

from pathlib import Path

from volna.scroll_memory import ReadingPosition, ScrollMemory, child_on_path


def test_memory_keeps_positions_per_directory() -> None:
    memory = ScrollMemory()
    home = Path("/home/nik")
    cache = home / ".cache"

    memory.remember(home, ReadingPosition(str(home / "docs"), 12.0))
    memory.remember(cache, ReadingPosition(str(cache / "foo"), None))

    assert memory.position(home) == ReadingPosition(str(home / "docs"), 12.0)
    assert memory.position(cache) == ReadingPosition(str(cache / "foo"), None)
    assert memory.position(home / "other") is None


def test_remembering_none_forgets_the_directory() -> None:
    memory = ScrollMemory()
    home = Path("/home/nik")
    memory.remember(home, ReadingPosition(str(home / "docs"), 0.0))

    memory.remember(home, None)

    assert memory.position(home) is None


def test_child_on_path_is_the_next_component() -> None:
    assert child_on_path(Path("/home"), Path("/home/nik/docs")) == Path("/home/nik")
    assert child_on_path(Path("/home/nik"), Path("/home/nik/docs")) == Path(
        "/home/nik/docs"
    )


def test_child_on_path_rejects_non_ancestors() -> None:
    assert child_on_path(Path("/home/nik"), Path("/home/nik")) is None
    assert child_on_path(Path("/home/nik"), Path("/home/other/docs")) is None
    assert child_on_path(Path("/home/nik"), Path("trash:")) is None
