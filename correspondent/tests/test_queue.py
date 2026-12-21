"""Очередь заданий: состояния, сроки, порядок, отказ при битой нагрузке."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import db as database
from db import connect
from models import TaskV2
from queue import (
    DuplicateTask,
    InvalidTransition,
    UnknownTask,
    complete,
    enqueue,
    expire,
    fail,
    pick,
    state_of,
)
from tests.helpers import make_task

NOW = datetime(2026, 12, 10, 5, tzinfo=UTC)


def _task(task_id: str, *, created: datetime, lifetime_days: int = 7) -> TaskV2:
    return make_task(
        task_id=task_id,
        created_at=created,
        expires_at=created + timedelta(days=lifetime_days),
    )


def test_enqueue_and_pick_transitions_to_running(db_path: Path) -> None:
    task = _task("nt_aaaaaaaa_20261210", created=datetime(2026, 12, 10, 3, tzinfo=UTC))
    assert enqueue(db_path, task, now=NOW) == task.task_id
    assert state_of(db_path, task.task_id) == "queued"

    picked = pick(db_path, now=NOW)

    assert [item.task_id for item in picked] == [task.task_id]
    assert picked[0].attempts == 1
    assert picked[0].task.focus == task.focus
    assert state_of(db_path, task.task_id) == "running"


def test_duplicate_enqueue_is_rejected(db_path: Path) -> None:
    task = _task("nt_aaaaaaaa_20261210", created=datetime(2026, 12, 10, 3, tzinfo=UTC))
    enqueue(db_path, task, now=NOW)
    with pytest.raises(DuplicateTask):
        enqueue(db_path, task, now=NOW)


def test_expired_task_is_not_picked(db_path: Path) -> None:
    task = _task(
        "nt_bbbbbbbb_20261210",
        created=datetime(2026, 12, 1, 3, tzinfo=UTC),
        lifetime_days=2,
    )
    enqueue(db_path, task, now=NOW)

    assert pick(db_path, now=NOW) == []
    assert state_of(db_path, task.task_id) == "expired"
    assert expire(db_path, now=NOW) == []


def test_expire_returns_ids_and_is_idempotent(db_path: Path) -> None:
    first = _task(
        "nt_cccccccc_20261210",
        created=datetime(2026, 12, 1, 3, tzinfo=UTC),
        lifetime_days=2,
    )
    second = _task("nt_dddddddd_20261210", created=datetime(2026, 12, 9, 3, tzinfo=UTC))
    enqueue(db_path, first, now=NOW)
    enqueue(db_path, second, now=NOW)

    assert expire(db_path, now=NOW) == [first.task_id]
    assert expire(db_path, now=NOW) == []
    assert state_of(db_path, first.task_id) == "expired"
    assert state_of(db_path, second.task_id) == "queued"


def test_pick_follows_enqueue_order(db_path: Path) -> None:
    older = _task("nt_eeeeeeee_20261210", created=datetime(2026, 12, 9, 3, tzinfo=UTC))
    newer = _task("nt_ffffffff_20261210", created=datetime(2026, 12, 10, 3, tzinfo=UTC))
    enqueue(db_path, newer, now=NOW)
    enqueue(db_path, older, now=NOW)

    picked = pick(db_path, now=NOW)

    assert [item.task_id for item in picked] == [older.task_id, newer.task_id]


def test_complete_requires_running_state(db_path: Path) -> None:
    task = _task("nt_11111111_20261210", created=datetime(2026, 12, 10, 3, tzinfo=UTC))
    enqueue(db_path, task, now=NOW)
    with pytest.raises(InvalidTransition):
        complete(db_path, task.task_id, now=NOW)

    pick(db_path, now=NOW)
    complete(db_path, task.task_id, now=NOW)

    assert state_of(db_path, task.task_id) == "done"
    with pytest.raises(InvalidTransition):
        complete(db_path, task.task_id, now=NOW)


def test_fail_records_reason_in_events(db_path: Path) -> None:
    task = _task("nt_22222222_20261210", created=datetime(2026, 12, 10, 3, tzinfo=UTC))
    enqueue(db_path, task, now=NOW)
    pick(db_path, now=NOW)
    fail(db_path, task.task_id, "источник недоступен", now=NOW)

    assert state_of(db_path, task.task_id) == "failed"
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT detail_json FROM events WHERE kind = 'task_failed' AND run_id IS NULL"
        ).fetchone()
    assert row is not None
    assert "источник недоступен" in str(row["detail_json"])


def test_unknown_task_is_reported(db_path: Path) -> None:
    with pytest.raises(UnknownTask):
        complete(db_path, "nt_33333333_20261210", now=NOW)


def test_invalid_payload_marks_task_failed(db_path: Path) -> None:
    created = database.to_iso(datetime(2026, 12, 10, 3, tzinfo=UTC))
    expires = database.to_iso(datetime(2026, 12, 17, 3, tzinfo=UTC))
    broken_id = "nt_44444444_20261210"
    with connect(db_path) as connection:
        connection.execute(
            "INSERT INTO task_queue "
            "(task_id, package_id, payload_json, state, attempts, created_at, expires_at) "
            "VALUES (?, ?, ?, 'queued', 0, ?, ?)",
            (broken_id, "pkg_week_2026-W50", '{"task_id": "broken"}', created, expires),
        )

    assert pick(db_path, now=NOW) == []
    assert state_of(db_path, broken_id) == "failed"


def test_pick_rejects_non_positive_limit(db_path: Path) -> None:
    with pytest.raises(ValueError):
        pick(db_path, limit=0, now=NOW)


def test_stdlib_queue_api_stays_available() -> None:
    """Плоская раскладка затеняет stdlib `queue`: сторонний код не должен падать."""
    import queue as queue_module

    factory = getattr(queue_module, "SimpleQueue")  # noqa: B009 - имя приходит из stdlib
    simple = factory()
    simple.put("задание")
    assert simple.get() == "задание"
