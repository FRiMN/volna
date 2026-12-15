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


def test_an_operation_without_work_items_shows_no_percentage() -> None:
    book, _events = _book()
    operation = book.add("drive", "Подключение: usb", total=0)
    book.start(operation.id)

    assert operation.fraction == 0.0
    assert operation.percent_text == "—"

    book.finish(operation.id, OperationState.DONE, status="Подключено")

    assert operation.fraction == 1.0
    assert operation.percent_text == "100 %"


def test_a_running_operation_can_change_its_status_phrase() -> None:
    book, events = _book()
    operation = book.add("drive", "Подключение: usb", total=0)
    book.start(operation.id)

    book.status(operation.id, "Ожидание ответа")

    assert operation.status == "Ожидание ответа"
    assert events[-1] == ("changed", operation.id, "running")


def test_status_ignores_a_queued_or_finished_operation() -> None:
    book, events = _book()
    queued = book.add("drive", "Подключение: usb", total=0)
    book.status(queued.id, "Ожидание ответа")
    assert queued.status == "В очереди"

    book.start(queued.id)
    book.finish(queued.id, OperationState.CANCELLED, status="Отменено")
    changed = len(events)

    book.status(queued.id, "Монтирование…")

    assert queued.status == "Отменено"
    assert len(events) == changed


def test_a_cancelled_operation_is_terminal() -> None:
    book, _events = _book()
    operation = book.add("drive", "Подключение: usb", total=0, cancel=lambda: None)
    book.start(operation.id)

    book.finish(operation.id, OperationState.CANCELLED, status="Отменено")

    assert operation.finished
    assert operation.state is OperationState.CANCELLED
    assert operation.status == "Отменено"
    assert book.has_finished


def test_the_stop_hook_is_kept_on_the_operation() -> None:
    book, _events = _book()
    stopped: list[bool] = []

    operation = book.add(
        "drive", "Подключение: usb", total=0, cancel=lambda: stopped.append(True)
    )

    assert operation.cancel is not None
    operation.cancel()
    assert stopped == [True]


def test_a_new_operation_goes_first() -> None:
    book, _events = _book()
    older = book.add("trash", "Удаление a.txt", total=1)
    newer = book.add("trash", "Удаление b.txt", total=1)

    assert [operation.id for operation in book.operations()] == [newer.id, older.id]


def test_progress_and_finish_keep_the_order() -> None:
    book, _events = _book()
    older = book.add("trash", "Удаление a.txt", total=1)
    newer = book.add("trash", "Удаление b.txt", total=1)

    book.start(older.id)
    book.progress(older.id, 1)
    book.finish(older.id, OperationState.DONE, status="В корзину")

    assert [operation.id for operation in book.operations()] == [newer.id, older.id]


def test_clearing_keeps_the_order_of_the_rest() -> None:
    book, _events = _book()
    first = book.add("trash", "Удаление a.txt", total=1)
    done = book.add("trash", "Удаление b.txt", total=1)
    book.start(done.id)
    book.finish(done.id, OperationState.DONE, status="В корзину")
    last = book.add("trash", "Удаление c.txt", total=1)
    book.start(first.id)

    book.clear_finished()

    assert [operation.id for operation in book.operations()] == [last.id, first.id]
