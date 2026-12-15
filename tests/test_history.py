"""Per-tab navigation history: back/forward bounds, truncation and ``up``."""

from pathlib import Path

from volna.history import NavigationHistory, RecentVisit, recent_visits


def test_initial_state_is_the_start_directory_only() -> None:
    history = NavigationHistory(Path("/home/nik"))

    assert history.current == Path("/home/nik")
    assert not history.can_back
    assert not history.can_forward
    assert history.can_up
    assert history.back() is None
    assert history.forward() is None


def test_visit_appends_and_makes_the_path_current() -> None:
    history = NavigationHistory(Path("/a"))

    assert history.visit(Path("/b")) == Path("/b")
    assert history.current == Path("/b")
    assert history.can_back
    assert not history.can_forward


def test_visit_after_back_truncates_the_forward_branch() -> None:
    history = NavigationHistory(Path("/a"))
    history.visit(Path("/b"))
    history.visit(Path("/c"))
    assert history.back() == Path("/b")

    assert history.visit(Path("/d")) == Path("/d")
    assert history.current == Path("/d")
    assert not history.can_forward
    assert history.back() == Path("/b")


def test_visiting_current_path_keeps_the_forward_branch() -> None:
    history = NavigationHistory(Path("/a"))
    history.visit(Path("/b"))
    history.back()

    assert history.visit(Path("/a")) == Path("/a")
    assert history.can_forward
    assert history.forward() == Path("/b")


def test_visiting_current_path_adds_no_duplicate_entry() -> None:
    history = NavigationHistory(Path("/a"))
    history.visit(Path("/b"))
    history.back()
    history.visit(Path("/a"))
    history.visit(Path("/a"))

    assert history.forward() == Path("/b")
    assert history.back() == Path("/a")
    assert not history.can_back


def test_back_and_forward_walk_the_recorded_paths() -> None:
    history = NavigationHistory(Path("/a"))
    history.visit(Path("/b"))
    history.visit(Path("/c"))

    assert history.back() == Path("/b")
    assert history.back() == Path("/a")
    assert not history.can_back
    assert history.back() is None

    assert history.forward() == Path("/b")
    assert history.forward() == Path("/c")
    assert not history.can_forward
    assert history.forward() is None


def test_up_records_parent_so_back_returns_to_the_child() -> None:
    child = Path("/home/nik/volna")
    history = NavigationHistory(child)

    assert history.up() == Path("/home/nik")
    assert history.current == Path("/home/nik")
    assert history.back() == child
    assert history.forward() == Path("/home/nik")


def test_up_at_filesystem_root_is_unavailable() -> None:
    history = NavigationHistory(Path("/"))

    assert not history.can_up
    assert history.up() is None
    assert history.current == Path("/")
    assert not history.can_back
    assert not history.can_forward


def test_up_from_one_level_below_root_reaches_root() -> None:
    history = NavigationHistory(Path("/etc"))

    assert history.can_up
    assert history.up() == Path("/")
    assert not history.can_up


def test_entries_and_index_track_visits_and_back() -> None:
    history = NavigationHistory(Path("/a"))
    history.visit(Path("/b"))
    history.visit(Path("/c"))

    assert history.entries == (Path("/a"), Path("/b"), Path("/c"))
    assert history.index == 2

    history.back()
    assert history.index == 1
    assert history.entries == (Path("/a"), Path("/b"), Path("/c"))


def test_jump_moves_the_cursor_and_keeps_the_forward_branch() -> None:
    history = NavigationHistory(Path("/a"))
    history.visit(Path("/b"))
    history.visit(Path("/c"))

    assert history.jump(0) == Path("/a")
    assert history.current == Path("/a")
    assert history.can_forward
    assert history.jump(2) == Path("/c")
    assert not history.can_forward


def test_jump_to_the_current_directory_changes_nothing() -> None:
    history = NavigationHistory(Path("/a"))
    history.visit(Path("/b"))

    assert history.jump(1) is None
    assert history.current == Path("/b")
    assert history.index == 1


def test_jump_out_of_range_returns_none() -> None:
    history = NavigationHistory(Path("/a"))

    assert history.jump(-1) is None
    assert history.jump(1) is None
    assert history.current == Path("/a")


def test_recent_visits_are_newest_first() -> None:
    entries = (Path("/a"), Path("/b"), Path("/c"))

    assert recent_visits(entries) == (
        RecentVisit(Path("/c"), 2),
        RecentVisit(Path("/b"), 1),
        RecentVisit(Path("/a"), 0),
    )


def test_revisit_raises_the_directory_instead_of_duplicating_it() -> None:
    entries = (Path("/a"), Path("/b"), Path("/c"), Path("/a"))

    assert recent_visits(entries) == (
        RecentVisit(Path("/a"), 3),
        RecentVisit(Path("/c"), 2),
        RecentVisit(Path("/b"), 1),
    )


def test_recent_visits_keep_the_latest_index_of_a_revisited_directory() -> None:
    entries = (Path("/a"), Path("/b"), Path("/a"), Path("/b"), Path("/a"))

    assert recent_visits(entries)[0] == RecentVisit(Path("/a"), 4)


def test_recent_visits_of_an_empty_history() -> None:
    assert recent_visits(()) == ()


def test_a_renamed_directory_keeps_the_trail_and_moves_the_paths() -> None:
    history = NavigationHistory(Path("/work"))
    history.visit(Path("/work/photos/2026"))
    history.visit(Path("/work/photos/2026/june"))
    history.back()

    assert history.rewrite_prefix(Path("/work/photos"), Path("/work/pictures"))

    assert history.entries == (
        Path("/work"),
        Path("/work/pictures/2026"),
        Path("/work/pictures/2026/june"),
    )
    assert history.current == Path("/work/pictures/2026")
    # The forward branch is the user's trail too: it must survive the rename.
    assert history.can_forward
    assert history.forward() == Path("/work/pictures/2026/june")


def test_a_prefix_rename_touches_only_paths_inside_the_directory() -> None:
    history = NavigationHistory(Path("/work"))
    history.visit(Path("/workshop"))
    history.visit(Path("/work/photos"))

    assert history.rewrite_prefix(Path("/work/photos"), Path("/work/new"))

    assert history.entries == (
        Path("/work"),
        Path("/workshop"),
        Path("/work/new"),
    )


def test_rewriting_a_prefix_that_is_not_visited_changes_nothing() -> None:
    history = NavigationHistory(Path("/a"))

    assert not history.rewrite_prefix(Path("/elsewhere"), Path("/other"))
    assert history.entries == (Path("/a"),)
