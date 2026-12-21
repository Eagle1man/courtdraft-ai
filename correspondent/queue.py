"""Очередь заданий контура Б (раздел 4, приложение B).

Состояния: ``queued → running → done | failed``, плюс ``expired`` для заданий,
у которых истёк ``expires_at``. Просроченное задание не исполняется никогда:
оно либо истекает до выдачи, либо помечается при ``expire``.

Внимание к имени файла: ``queue.py`` в плоской раскладке затеняет стандартный
модуль ``queue``, когда каталог попадает в ``sys.path``. Любой сторонний код с
``import queue`` (например, ``concurrent.futures``, который тянут плагины pytest)
получил бы этот модуль и упал. Поэтому отсутствующие имена прозрачно берутся из
стандартного модуля — см. ``__getattr__`` в конце файла.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sysconfig
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

import db as database
from models import TaskV2

TASK_STATES = ("queued", "running", "done", "failed", "expired")


class QueueError(RuntimeError):
    """Базовая ошибка очереди."""


class DuplicateTask(QueueError):
    """Задание с таким task_id уже есть в очереди."""


class InvalidTransition(QueueError):
    """Недопустимый переход состояния (например, complete для queued)."""


class UnknownTask(QueueError):
    """Задания с таким task_id нет."""


class QueueItem(BaseModel):
    """Выданное в работу задание."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    package_id: str | None = None
    task: TaskV2
    attempts: int = Field(ge=1)
    expires_at: datetime


def _log_event(
    connection: sqlite3.Connection,
    kind: str,
    detail: dict[str, object],
    *,
    now: datetime,
) -> None:
    """Журнал событий: идентификаторы и статусы, без содержимого заданий."""
    connection.execute(
        "INSERT INTO events (run_id, ts, kind, detail_json) VALUES (?, ?, ?, ?)",
        (None, database.to_iso(now), kind, json.dumps(detail, ensure_ascii=False, sort_keys=True)),
    )


def enqueue(db_path: str | Path, task: TaskV2, *, now: datetime | None = None) -> str:
    """Поставить задание в очередь. Повторный enqueue того же task_id — ошибка."""
    moment = (now or database.utc_now()).astimezone(UTC)
    payload = json.dumps(task.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    with database.connect(db_path) as connection:
        try:
            connection.execute(
                "INSERT INTO task_queue "
                "(task_id, package_id, payload_json, state, attempts, created_at, expires_at) "
                "VALUES (?, ?, ?, 'queued', 0, ?, ?)",
                (
                    task.task_id,
                    task.package_id,
                    payload,
                    database.to_iso(task.created_at),
                    database.to_iso(task.expires_at),
                ),
            )
        except sqlite3.IntegrityError as error:
            raise DuplicateTask(f"задание {task.task_id} уже в очереди") from error
        _log_event(connection, "task_enqueued", {"task_id": task.task_id}, now=moment)
    return task.task_id


def expire(db_path: str | Path, *, now: datetime | None = None) -> list[str]:
    """Пометить истёкшие задания. Возвращает их task_id (раздел 18)."""
    moment = (now or database.utc_now()).astimezone(UTC)
    moment_iso = database.to_iso(moment)
    with database.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT task_id FROM task_queue "
            "WHERE state IN ('queued', 'running') AND expires_at <= ? "
            "ORDER BY expires_at, rowid",
            (moment_iso,),
        ).fetchall()
        expired = [str(row["task_id"]) for row in rows]
        for task_id in expired:
            connection.execute(
                "UPDATE task_queue SET state = 'expired', finished_at = ? "
                "WHERE task_id = ? AND state IN ('queued', 'running')",
                (moment_iso, task_id),
            )
            _log_event(connection, "task_expired", {"task_id": task_id}, now=moment)
    return expired


def pick(
    db_path: str | Path,
    *,
    limit: int = 20,
    now: datetime | None = None,
) -> list[QueueItem]:
    """Взять до ``limit`` заданий в работу, соблюдая срок и порядок постановки.

    Битая полезная нагрузка не роняет прогон: задание помечается ``failed``,
    причина — в журнале событий.
    """
    moment = (now or database.utc_now()).astimezone(UTC)
    moment_iso = database.to_iso(moment)
    if limit <= 0:
        raise ValueError("limit должен быть положительным")
    expire(db_path, now=moment)

    taken: list[QueueItem] = []
    with database.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT task_id, package_id, payload_json, attempts, expires_at FROM task_queue "
            "WHERE state = 'queued' AND expires_at > ? "
            "ORDER BY created_at, rowid LIMIT ?",
            (moment_iso, limit),
        ).fetchall()
        for row in rows:
            task_id = str(row["task_id"])
            cursor = connection.execute(
                "UPDATE task_queue SET state = 'running', attempts = attempts + 1 "
                "WHERE task_id = ? AND state = 'queued'",
                (task_id,),
            )
            if cursor.rowcount != 1:
                continue
            try:
                task = TaskV2.model_validate_json(str(row["payload_json"]))
            except ValidationError as error:
                connection.execute(
                    "UPDATE task_queue SET state = 'failed', finished_at = ? WHERE task_id = ?",
                    (moment_iso, task_id),
                )
                _log_event(
                    connection,
                    "task_invalid_payload",
                    {"task_id": task_id, "errors": error.error_count()},
                    now=moment,
                )
                continue
            taken.append(
                QueueItem(
                    task_id=task_id,
                    package_id=(
                        str(row["package_id"]) if row["package_id"] is not None else None
                    ),
                    task=task,
                    attempts=int(row["attempts"]) + 1,
                    expires_at=database.from_iso(str(row["expires_at"])),
                )
            )
    return taken


def complete(db_path: str | Path, task_id: str, *, now: datetime | None = None) -> None:
    """Завершить задание: running → done."""
    moment = (now or database.utc_now()).astimezone(UTC)
    with database.connect(db_path) as connection:
        cursor = connection.execute(
            "UPDATE task_queue SET state = 'done', finished_at = ? "
            "WHERE task_id = ? AND state = 'running'",
            (database.to_iso(moment), task_id),
        )
        if cursor.rowcount == 0:
            _raise_transition(connection, task_id, "complete")
        _log_event(connection, "task_done", {"task_id": task_id}, now=moment)


def fail(
    db_path: str | Path,
    task_id: str,
    reason: str,
    *,
    now: datetime | None = None,
) -> None:
    """Пометить задание неудачным. Причина хранится в журнале, не в тексте задания."""
    moment = (now or database.utc_now()).astimezone(UTC)
    with database.connect(db_path) as connection:
        cursor = connection.execute(
            "UPDATE task_queue SET state = 'failed', finished_at = ? "
            "WHERE task_id = ? AND state IN ('queued', 'running')",
            (database.to_iso(moment), task_id),
        )
        if cursor.rowcount == 0:
            _raise_transition(connection, task_id, "fail")
        _log_event(connection, "task_failed", {"task_id": task_id, "reason": reason}, now=moment)


def state_of(db_path: str | Path, task_id: str) -> str | None:
    """Состояние задания либо ``None``, если задания нет."""
    with database.connect(db_path) as connection:
        row = connection.execute(
            "SELECT state FROM task_queue WHERE task_id = ?", (task_id,)
        ).fetchone()
    return str(row["state"]) if row is not None else None


def _raise_transition(connection: sqlite3.Connection, task_id: str, action: str) -> None:
    row = connection.execute(
        "SELECT state FROM task_queue WHERE task_id = ?", (task_id,)
    ).fetchone()
    if row is None:
        raise UnknownTask(f"задания {task_id} нет в очереди")
    raise InvalidTransition(f"нельзя выполнить {action} для задания в состоянии {row['state']}")


# --- Совместимость с stdlib queue -------------------------------------------

_STDLIB_QUEUE: ModuleType | None = None


def _stdlib_queue_module() -> ModuleType:
    """Загрузить стандартный ``queue`` по пути, минуя ``sys.path`` с затенением."""
    global _STDLIB_QUEUE
    if _STDLIB_QUEUE is None:
        path = Path(sysconfig.get_paths()["stdlib"]) / "queue.py"
        spec = importlib.util.spec_from_file_location("_stdlib_queue_shadowed", path)
        if spec is None or spec.loader is None:
            raise ImportError(f"стандартный модуль queue не найден: {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _STDLIB_QUEUE = module
    return _STDLIB_QUEUE


def __getattr__(name: str) -> object:
    """Отдать отсутствующее имя из стандартного модуля ``queue``.

    Нужно только из-за плоской раскладки: файл обязан называться ``queue.py``
    по спецификации, а значит затеняет stdlib для сторонних импортов.
    """
    return cast(object, getattr(_stdlib_queue_module(), name))
