"""Реестр ошибок эксплуатации: топливо для следующего датасета.

Ошибки, найденные валидацией или человеком, теряются в логах. Реестр
делает их наблюдаемыми: каждая запись — неизменяемый факт, а закрытие
ошибки добавляет новую запись, не переписывая историю.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from enum import StrEnum, unique
from pathlib import Path

from app.distillation.factory.base import Severity, ValidationResult
from app.distillation.schema import CdtpModel, Id, TaskType


@unique
class ErrorKind(StrEnum):
    """Категория ошибки эксплуатации."""

    SCHEMA = "SCHEMA"
    GROUNDING = "GROUNDING"
    AMOUNT = "AMOUNT"
    DUPLICATE = "DUPLICATE"
    POLICY = "POLICY"
    TEACHER = "TEACHER"
    HUMAN_REJECT = "HUMAN_REJECT"


class ErrorRecord(CdtpModel):
    """Неизменяемая запись об ошибке.

    ``resolved`` фиксирует факт закрытия. Саму запись не правят: вместо
    этого добавляют новую запись с тем же ``error_id``.
    """

    error_id: Id
    kind: ErrorKind
    task_type: TaskType | None = None
    example_id: str | None = None
    code: str = ""
    message: str = ""
    created_at: datetime
    resolved: bool = False


ERRORS_FILE = "errors.jsonl"


def _kind_from_code(code: str) -> ErrorKind:
    normalized = code.lower()
    if normalized.startswith("schema"):
        return ErrorKind.SCHEMA
    if normalized.startswith("grounding"):
        return ErrorKind.GROUNDING
    if normalized.startswith("amount"):
        return ErrorKind.AMOUNT
    return ErrorKind.SCHEMA


class ErrorRegistry:
    """Append-only реестр ошибок в JSONL-файле."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._lock = threading.Lock()

    @property
    def _path(self) -> Path:
        return self._root / ERRORS_FILE

    def record(self, record: ErrorRecord) -> None:
        """Добавить запись. Повторный ``error_id`` запрещён."""
        with self._lock:
            if self._has_error_id_unlocked(record.error_id):
                msg = f"Запись с error_id={record.error_id!r} уже существует"
                raise ValueError(msg)
            self._append_unlocked(record)

    def all(self) -> list[ErrorRecord]:
        """Вернуть все записи в порядке добавления."""
        with self._lock:
            return self._read_unlocked()

    def unresolved(self) -> list[ErrorRecord]:
        """Вернуть записи, которые ещё не закрыты.

        Ошибка считается закрытой, если для её ``error_id`` есть запись
        с ``resolved=True``. Исходная запись при этом остаётся в файле.
        """
        with self._lock:
            records = self._read_unlocked()
            resolved_ids = {
                item.error_id for item in records if item.resolved
            }
            return [
                item
                for item in records
                if not item.resolved and item.error_id not in resolved_ids
            ]

    def resolve(self, error_id: str, *, now: datetime, note: str = "") -> ErrorRecord:
        """Закрыть ошибку новой записью, не меняя исходную."""
        with self._lock:
            records = self._read_unlocked()
            original = self._latest_for_id(records, error_id)
            if original is None:
                raise KeyError(error_id)
            resolved_record = ErrorRecord(
                error_id=original.error_id,
                kind=original.kind,
                task_type=original.task_type,
                example_id=original.example_id,
                code=original.code,
                message=note or original.message,
                created_at=now,
                resolved=True,
            )
            self._append_unlocked(resolved_record)
            return resolved_record

    def counts_by_kind(self) -> dict[str, int]:
        """Подсчитать записи по видам ошибок."""
        with self._lock:
            counts: dict[str, int] = {}
            for record in self._read_unlocked():
                key = record.kind.value
                counts[key] = counts.get(key, 0) + 1
            return counts

    def _append_unlocked(self, record: ErrorRecord) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(record.model_dump_json())
            handle.write("\n")

    def _read_unlocked(self) -> list[ErrorRecord]:
        if not self._path.exists():
            return []
        items: list[ErrorRecord] = []
        with self._path.open("r", encoding="utf-8") as handle:
            for line_no, raw in enumerate(handle, start=1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    items.append(ErrorRecord.model_validate(json.loads(line)))
                except (json.JSONDecodeError, ValueError) as exc:
                    msg = (
                        f"{ERRORS_FILE}: повреждённая запись в строке "
                        f"{line_no}: {exc}"
                    )
                    raise ValueError(msg) from exc
        return items

    def _has_error_id_unlocked(self, error_id: str) -> bool:
        return any(item.error_id == error_id for item in self._read_unlocked())

    @staticmethod
    def _latest_for_id(
        records: list[ErrorRecord], error_id: str
    ) -> ErrorRecord | None:
        for record in reversed(records):
            if record.error_id == error_id:
                return record
        return None


def record_from_validation(
    *,
    error_id: str,
    task_type: TaskType,
    example_id: str,
    result: ValidationResult,
    now: datetime,
) -> list[ErrorRecord]:
    """Преобразовать ошибки валидации в записи реестра.

    Создаёт по одной записи на каждый ``ERROR``; ``WARNING`` игнорируются.
    ``error_id`` получает суффикс ``-{i}``, чтобы записи одного результата
    не конфликтовали между собой.
    """
    records: list[ErrorRecord] = []
    error_index = 0
    for issue in result.issues:
        if issue.severity is not Severity.ERROR:
            continue
        records.append(
            ErrorRecord(
                error_id=f"{error_id}-{error_index}",
                kind=_kind_from_code(issue.code),
                task_type=task_type,
                example_id=example_id,
                code=issue.code,
                message=issue.message,
                created_at=now,
            )
        )
        error_index += 1
    return records
