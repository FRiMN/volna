"""The operations book: order, progress, terminal states and clearing."""

from __future__ import annotations

import pytest

from volna.operations import OperationBook, OperationState


def _book() -> tuple[OperationBook, list[tuple[str, int | None, str | None]]]:
    book = OperationBook()
    events: list[tuple[str, int | None, str | None]] = []
    book.subscribe(
        lambda kind, operation: events.append(
            (
                kind,
                operation.id if operation else None,
                operation.state.value if operation else None,
            )
        )
    )
    return book, events


def test_a_new_operation_waits_in_the_queue() -> None:
    book, _events = _book()

    operation = book.add("trash", "Удаление a.txt", total=1)

    assert operation.state is OperationState.QUEUED
    assert operation.status == "В очереди"
    assert operation.fraction == 0.0
    assert operation.percent_text == "0 %"
    assert not operation.finished
    assert not book.has_finished


def test_progress_counts_work_items_and_clamps() -> None:
    book, _events = _book()
    operation = book.add("trash", "Удаление 3 объектов", total=3)
    book.start(operation.id)

    book.progress(operation.id, 2)
    assert operation.done == 2
    assert operation.fraction == pytest.approx(2 / 3)
    assert operation.percent_text == "67 %"
    assert operation.status == "В работе"

    book.progress(operation.id, 9)
    assert operation.done == 3

    book.progress(operation.id, -1)
    assert operation.done == 0


def test_a_done_operation_reports_the_whole_set() -> None:
    book, _events = _book()
    operation = book.add("trash", "Удаление a.txt", total=1)
    book.start(operation.id)

    book.finish(operation.id, OperationState.DONE, status="В корзину")

    assert operation.finished
    assert operation.fraction == 1.0
    assert operation.percent_text == "100 %"
    assert operation.status == "В корзину"
    assert book.has_finished


def test_a_partial_operation_keeps_the_reached_fraction() -> None:
    book, _events = _book()
    operation = book.add("trash", "Удаление 3 объектов", total=3)
    book.start(operation.id)
    book.progress(operation.id, 2)

    book.finish(
        operation.id,
        OperationState.PARTIAL,
        status="Частично",
        detail="нет прав",
    )

    assert operation.fraction == pytest.approx(2 / 3)
    assert operation.detail == "нет прав"
    assert operation.status == "Частично"


def test_a_failed_operation_has_no_progress() -> None:
    book, _events = _book()
    operation = book.add("trash", "Удаление a.txt", total=1)
    book.start(operation.id)

    book.finish(operation.id, OperationState.FAILED, status="Не удалось", detail="x")

    assert operation.fraction == 0.0
    assert operation.percent_text == "0 %"
    assert operation.finished


def test_clearing_keeps_the_running_operation() -> None:
    book, events = _book()
    done = book.add("trash", "Удаление a.txt", total=1)
    book.start(done.id)
    book.finish(done.id, OperationState.DONE, status="В корзину")
    running = book.add("trash", "Удаление b.txt", total=1)
    book.start(running.id)

    book.clear_finished()

    assert [operation.id for operation in book.operations()] == [running.id]
    assert events[-1] == ("cleared", None, None)
    assert not book.has_finished

    # Clearing again is a no-op, not another notification.
    book.clear_finished()
    assert events[-1] == ("cleared", None, None)


def test_finish_refuses_a_non_terminal_state() -> None:
    book, _events = _book()
    operation = book.add("trash", "Удаление a.txt", total=1)
    book.start(operation.id)

    with pytest.raises(ValueError):
        book.finish(operation.id, OperationState.RUNNING, status="В работе")


def test_unknown_operations_are_ignored() -> None:
    book, events = _book()
    before = len(events)

    book.start(99)
    book.progress(99, 1)
    book.finish(99, OperationState.DONE, status="Готово")

    assert len(events) == before


def test_finish_is_idempotent() -> None:
    book, events = _book()
    operation = book.add("trash", "Удаление a.txt", total=1)
    book.start(operation.id)
    book.finish(operation.id, OperationState.DONE, status="В корзину")
    after_finish = len(events)

    book.finish(operation.id, OperationState.FAILED, status="Не удалось")

    assert operation.state is OperationState.DONE
    assert len(events) == after_finish
