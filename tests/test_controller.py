import queue

from volna.controller import DirectoryController
from volna.core import DirModel, ScanState


def test_controller_feeds_model(tmp_path) -> None:
    (tmp_path / "a.txt").write_text("hello")
    (tmp_path / "sub").mkdir()
    model = DirModel()
    pending = queue.Queue()
    controller = DirectoryController(
        model, dispatch=lambda fn, *args: pending.put((fn, args))
    )

    controller.open(str(tmp_path))
    controller.join(5.0)
    _drain(pending)

    assert model.state is ScanState.READY
    assert {entry.name for entry in model.entries()} == {"a.txt", "sub"}
    controller.close()


def test_controller_reports_scan_error(tmp_path) -> None:
    model = DirModel()
    pending = queue.Queue()
    controller = DirectoryController(
        model, dispatch=lambda fn, *args: pending.put((fn, args))
    )

    controller.open(str(tmp_path / "missing"))
    controller.join(5.0)
    _drain(pending)

    assert model.state is ScanState.ERROR
    controller.close()


def _drain(pending: queue.Queue) -> None:
    while not pending.empty():
        callback, args = pending.get_nowait()
        callback(*args)


def test_refresh_reads_the_named_paths_without_a_scan(tmp_path) -> None:
    (tmp_path / "a.txt").write_text("a")
    model = DirModel()
    pending = queue.Queue()
    controller = DirectoryController(
        model, dispatch=lambda fn, *args: pending.put((fn, args))
    )
    controller.open(str(tmp_path))
    controller.join(5.0)
    _drain(pending)
    generation = model.generation
    created = tmp_path / "b.txt"
    created.write_text("b")
    (tmp_path / "a.txt").unlink()
    results = []
    errors = []

    started = controller.request_refresh(
        generation,
        paths=[str(created), str(tmp_path / "a.txt")],
        on_result=results.append,
        on_error=errors.append,
    )
    assert started
    controller.join(5.0)
    _drain(pending)

    assert errors == []
    assert [entry.name for entry in results[0].updated] == ["b.txt"]
    assert results[0].removed == (str(tmp_path / "a.txt"),)
    assert model.state is ScanState.READY
    assert model.generation == generation


def test_reconcile_finds_added_and_removed_children(tmp_path) -> None:
    (tmp_path / "a.txt").write_text("a")
    model = DirModel()
    pending = queue.Queue()
    controller = DirectoryController(
        model, dispatch=lambda fn, *args: pending.put((fn, args))
    )
    controller.open(str(tmp_path))
    controller.join(5.0)
    _drain(pending)
    (tmp_path / "b.txt").write_text("b")
    (tmp_path / "a.txt").unlink()
    results = []

    assert controller.request_refresh(
        model.generation,
        reconcile=True,
        on_result=results.append,
        on_error=lambda exc: (_ for _ in ()).throw(exc),
    )
    controller.join(5.0)
    _drain(pending)

    assert [entry.name for entry in results[0].updated] == ["b.txt"]
    assert results[0].removed == (str(tmp_path / "a.txt"),)


def test_reconcile_with_full_stat_updates_changed_metadata(tmp_path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("a")
    model = DirModel()
    pending = queue.Queue()
    controller = DirectoryController(
        model, dispatch=lambda fn, *args: pending.put((fn, args))
    )
    controller.open(str(tmp_path))
    controller.join(5.0)
    _drain(pending)
    target.write_text("a much longer file")
    results = []

    assert controller.request_refresh(
        model.generation,
        reconcile=True,
        full=True,
        on_result=results.append,
        on_error=lambda exc: (_ for _ in ()).throw(exc),
    )
    controller.join(5.0)
    _drain(pending)

    assert [entry.path for entry in results[0].updated] == [str(target)]
    assert results[0].updated[0].size == len("a much longer file")


def test_a_failed_reconcile_reports_the_error_and_keeps_the_model(tmp_path) -> None:
    model = DirModel()
    pending = queue.Queue()
    controller = DirectoryController(
        model, dispatch=lambda fn, *args: pending.put((fn, args))
    )
    controller.open(str(tmp_path))
    controller.join(5.0)
    _drain(pending)
    entries = model.all_entries()
    errors = []
    tmp_path.rmdir()

    assert controller.request_refresh(
        model.generation,
        reconcile=True,
        on_result=lambda result: None,
        on_error=errors.append,
    )
    controller.join(5.0)
    _drain(pending)

    assert len(errors) == 1
    assert model.state is ScanState.READY
    assert model.all_entries() == entries


def test_the_trash_refresh_is_a_full_enumeration(monkeypatch) -> None:
    from volna.core.entry import Entry, Kind
    from volna.core.scanner import Batch, Phase

    class FakeTrashScanner:
        def __init__(self, *, uri: str) -> None:
            del uri

        def scan(self, path, generation, emit) -> None:
            del path, generation
            entries = [
                Entry("a.txt", "trash:///a.txt", Kind.FILE, size=1, mtime=1.0),
                Entry("b.txt", "trash:///b.txt", Kind.FILE, size=2, mtime=2.0),
            ]
            emit(Batch(0, Phase.DIRENT, entries))
            emit(Batch(0, Phase.STATS, entries))

    monkeypatch.setattr("volna.controller.TrashScanner", FakeTrashScanner)
    model = DirModel()
    generation = model.begin_scan("trash:")
    old = Entry("a.txt", "trash:///a.txt", Kind.FILE, size=1, mtime=1.0)
    model.ingest(Batch(generation, Phase.DIRENT, [old]))
    model.ingest(Batch(generation, Phase.STATS, [old]))
    model.finish_scan(generation)
    pending = queue.Queue()
    controller = DirectoryController(
        model, dispatch=lambda fn, *args: pending.put((fn, args))
    )
    results = []

    assert controller.request_refresh(
        model.generation,
        reconcile=True,
        on_result=results.append,
        on_error=lambda exc: (_ for _ in ()).throw(exc),
    )
    controller.join(5.0)
    _drain(pending)

    assert [entry.name for entry in results[0].updated] == ["b.txt"]
    assert results[0].removed == ()
