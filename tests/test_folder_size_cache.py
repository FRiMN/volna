"""The session cache of measured folder sizes: validity, bound, LRU order."""

from __future__ import annotations

from volna.folder_size import FolderSize
from volna.folder_size_cache import FolderSizeCache


def _result(path: str, size: int = 10) -> FolderSize:
    return FolderSize(path, size, False)


def test_same_path_mtime_and_depth_returns_the_cached_result() -> None:
    cache = FolderSizeCache()

    cache.put(_result("/a"), mtime=5.0, depth=3)

    assert cache.get("/a", mtime=5.0, depth=3) == _result("/a")


def test_changed_directory_mtime_discards_the_cached_result() -> None:
    cache = FolderSizeCache()
    cache.put(_result("/a"), mtime=5.0, depth=3)

    assert cache.get("/a", mtime=6.0, depth=3) is None
    assert len(cache) == 0


def test_another_depth_does_not_reuse_the_cached_result() -> None:
    cache = FolderSizeCache()
    cache.put(_result("/a"), mtime=5.0, depth=3)

    assert cache.get("/a", mtime=5.0, depth=2) is None


def test_the_cache_is_bounded_and_evicts_the_least_recently_used() -> None:
    cache = FolderSizeCache(limit=2)
    cache.put(_result("/a", 1), mtime=1.0)
    cache.put(_result("/b", 2), mtime=1.0)
    assert cache.get("/a", mtime=1.0) is not None

    cache.put(_result("/c", 3), mtime=1.0)

    assert cache.get("/b", mtime=1.0) is None, "the oldest untouched entry stays"
    assert cache.get("/a", mtime=1.0) is not None
    assert cache.get("/c", mtime=1.0) is not None


def test_discard_and_clear_remove_results() -> None:
    cache = FolderSizeCache()
    cache.put(_result("/a"), mtime=1.0)
    cache.put(_result("/b"), mtime=1.0)

    cache.discard("/a")
    assert cache.get("/a", mtime=1.0) is None
    assert cache.get("/b", mtime=1.0) is not None

    cache.clear()
    assert len(cache) == 0
