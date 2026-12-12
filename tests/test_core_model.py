from volna.core.entry import Entry, Kind
from volna.core.model import Counters, DirModel, Event, ScanState
from volna.core.order import SortKey
from volna.core.scanner import Batch, Phase


def make(
    name: str,
    *,
    kind: Kind = Kind.FILE,
    size: int | None = None,
    mtime: float | None = None,
) -> Entry:
    return Entry(name=name, path=f"/d/{name}", kind=kind, size=size, mtime=mtime)


def test_ingest_then_finish_builds_sorted_listing() -> None:
    model = DirModel(sort_key=SortKey.MTIME, reverse=True)
    generation = model.begin_scan("/d")

    sub = make("sub", kind=Kind.DIR)
    file = make("a.txt")
    model.ingest(Batch(generation, Phase.DIRENT, [sub, file]))
    assert model.counters() == Counters(folders=1, files=1, total_size=0)

    file.size = 5
    file.mtime = 999_999.0
    model.ingest(Batch(generation, Phase.STATS, [file]))
    assert model.counters() == Counters(folders=1, files=1, total_size=5)

    model.finish_scan(generation)

    assert model.state is ScanState.READY
    assert [entry.name for entry in model.entries()] == ["sub", "a.txt"]


def test_stale_generation_is_ignored() -> None:
    model = DirModel()
    first = model.begin_scan("/a")
    second = model.begin_scan("/b")

    assert second == first + 1
    model.ingest(Batch(first, Phase.DIRENT, [make("old.txt")]))

    assert model.entries() == []


def test_events_fire_in_order() -> None:
    model = DirModel()
    seen = []
    model.subscribe(
        Event.SCAN_STATE, lambda state, _gen: seen.append(("state", state.value))
    )
    model.subscribe(Event.ORDER_CHANGED, lambda _gen: seen.append(("order", None)))
    model.subscribe(
        Event.COUNTERS_CHANGED,
        lambda counters, _gen: seen.append(("counters", counters.files)),
    )

    generation = model.begin_scan("/d")
    model.ingest(Batch(generation, Phase.DIRENT, [make("a.txt")]))
    model.finish_scan(generation)

    values = [item[0] for item in seen]
    assert values[0] == "state"
    assert "order" in values
    assert "counters" in values
    assert values[-1] == "state"


def test_all_entries_includes_hidden_rows() -> None:
    model = DirModel(show_hidden=False)
    generation = model.begin_scan("/d")
    model.ingest(
        Batch(
            generation,
            Phase.DIRENT,
            [make("visible.txt"), make(".hidden.txt")],
        )
    )
    model.finish_scan(generation)

    assert [entry.name for entry in model.entries()] == ["visible.txt"]
    assert {entry.name for entry in model.all_entries()} == {
        "visible.txt",
        ".hidden.txt",
    }


def test_scan_reads_real_directory(tmp_path) -> None:
    (tmp_path / "a.txt").write_text("hello")
    (tmp_path / "b.txt").write_text("")
    (tmp_path / "sub").mkdir()
    model = DirModel(sort_key=SortKey.NAME, reverse=False)

    model.scan(str(tmp_path))

    assert model.state is ScanState.READY
    assert [entry.name for entry in model.entries()] == ["sub", "a.txt", "b.txt"]
    assert model.counters() == Counters(folders=1, files=2, total_size=5)


def test_scan_of_missing_path_sets_error(tmp_path) -> None:
    model = DirModel()

    model.scan(str(tmp_path / "missing"))

    assert model.state is ScanState.ERROR
    assert model.entries() == []


def test_remove_paths_updates_the_loaded_listing_in_place() -> None:
    model = DirModel(sort_key=SortKey.NAME, reverse=False)
    generation = model.begin_scan("/d")
    model.ingest(
        Batch(
            generation,
            Phase.DIRENT,
            [make("b.txt"), make("a.txt"), make("c.txt")],
        )
    )
    model.finish_scan(generation)
    events: list[Event] = []
    model.subscribe(
        Event.ORDER_CHANGED, lambda *_args: events.append(Event.ORDER_CHANGED)
    )
    model.subscribe(
        Event.COUNTERS_CHANGED, lambda *_args: events.append(Event.COUNTERS_CHANGED)
    )
    before = model.generation

    removed = model.remove_paths(["/d/a.txt"])

    assert [entry.name for entry in removed] == ["a.txt"]
    assert [entry.name for entry in model.entries()] == ["b.txt", "c.txt"]
    assert model.counters() == Counters(files=2)
    assert model.state is ScanState.READY
    assert model.generation == before
    assert Event.ORDER_CHANGED in events
    assert Event.COUNTERS_CHANGED in events


def test_remove_paths_ignores_an_unknown_path() -> None:
    model = DirModel()
    generation = model.begin_scan("/d")
    model.ingest(Batch(generation, Phase.DIRENT, [make("a.txt")]))
    model.finish_scan(generation)
    events: list[Event] = []
    model.subscribe(
        Event.ORDER_CHANGED, lambda *_args: events.append(Event.ORDER_CHANGED)
    )

    assert model.remove_paths(["/d/missing.txt"]) == ()
    assert [entry.name for entry in model.entries()] == ["a.txt"]
    assert events == []


def test_apply_refresh_updates_removes_and_adds_in_place() -> None:
    model = DirModel(sort_key=SortKey.NAME, reverse=False)
    generation = model.begin_scan("/d")
    model.ingest(
        Batch(
            generation,
            Phase.DIRENT,
            [make("a.txt"), make("b.txt"), make("c.txt")],
        )
    )
    model.finish_scan(generation)
    events: list[Event] = []
    model.subscribe(
        Event.ORDER_CHANGED, lambda *_args: events.append(Event.ORDER_CHANGED)
    )
    model.subscribe(
        Event.COUNTERS_CHANGED,
        lambda *_args: events.append(Event.COUNTERS_CHANGED),
    )
    before = model.generation
    updated = Entry("b.txt", "/d/b.txt", Kind.FILE, size=9, mtime=7.0)
    added = Entry("d.txt", "/d/d.txt", Kind.FILE, size=2, mtime=8.0)

    changed = model.apply_refresh(
        generation,
        removed=("/d/a.txt",),
        updated=(updated, added),
    )

    assert set(changed) == {"/d/a.txt", "/d/b.txt", "/d/d.txt"}
    assert [entry.name for entry in model.entries()] == ["b.txt", "c.txt", "d.txt"]
    assert model.entries()[0].size == 9
    assert model.counters() == Counters(files=3, total_size=11)
    assert model.state is ScanState.READY
    assert model.generation == before
    assert events.count(Event.ORDER_CHANGED) == 1
    assert events.count(Event.COUNTERS_CHANGED) == 1


def test_apply_refresh_ignores_an_unchanged_entry() -> None:
    model = DirModel(sort_key=SortKey.NAME, reverse=False)
    generation = model.begin_scan("/d")
    model.ingest(Batch(generation, Phase.DIRENT, [make("a.txt", size=1, mtime=1.0)]))
    model.finish_scan(generation)
    events: list[Event] = []
    model.subscribe(
        Event.ORDER_CHANGED, lambda *_args: events.append(Event.ORDER_CHANGED)
    )

    changed = model.apply_refresh(
        generation,
        updated=(Entry("a.txt", "/d/a.txt", Kind.FILE, size=1, mtime=1.0),),
    )

    assert changed == ()
    assert events == []


def test_apply_refresh_ignores_a_stale_generation() -> None:
    model = DirModel()
    stale = model.begin_scan("/d")
    model.ingest(Batch(stale, Phase.DIRENT, [make("a.txt")]))
    model.finish_scan(stale)
    current = model.begin_scan("/e")
    model.ingest(Batch(current, Phase.DIRENT, [make("b.txt")]))
    model.finish_scan(current)

    changed = model.apply_refresh(
        stale,
        removed=("/d/a.txt",),
        updated=(Entry("c.txt", "/d/c.txt", Kind.FILE),),
    )

    assert changed == ()
    assert [entry.name for entry in model.entries()] == ["b.txt"]


def test_apply_refresh_requires_a_ready_listing() -> None:
    model = DirModel()
    generation = model.begin_scan("/d")
    model.ingest(Batch(generation, Phase.DIRENT, [make("a.txt")]))

    changed = model.apply_refresh(
        generation,
        updated=(Entry("b.txt", "/d/b.txt", Kind.FILE),),
    )

    assert changed == ()
    assert [entry.name for entry in model.entries()] == ["a.txt"]


def test_apply_refresh_removes_an_unknown_path_without_an_event() -> None:
    model = DirModel()
    generation = model.begin_scan("/d")
    model.ingest(Batch(generation, Phase.DIRENT, [make("a.txt")]))
    model.finish_scan(generation)
    events: list[Event] = []
    model.subscribe(
        Event.ORDER_CHANGED, lambda *_args: events.append(Event.ORDER_CHANGED)
    )

    assert model.apply_refresh(generation, removed=("/d/missing.txt",)) == ()
    assert events == []
