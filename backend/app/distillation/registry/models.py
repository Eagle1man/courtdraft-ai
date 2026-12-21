"""Реестр моделей дистилляции.

Хранит цепочку решений по моделям: STAGING -> ACCEPTED/REJECTED -> ROLLED_BACK.
Каждый переход фиксируется отдельной записью в events.jsonl, исходная запись
модели в models.jsonl не переписывается.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from enum import StrEnum, unique
from pathlib import Path

from app.distillation.schema import CdtpModel, Id


@unique
class ModelStatus(StrEnum):
    """Статус модели в жизненном цикле дистилляции."""

    STAGING = "STAGING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    ROLLED_BACK = "ROLLED_BACK"


class ModelRecord(CdtpModel):
    """Зарегистрированная модель. Исходная запись неизменна после register."""

    model_id: Id
    base_model: str
    adapter_path: str
    dataset_id: str
    dataset_version: str
    training_config_hash: str
    evaluation_id: str | None = None
    status: ModelStatus = ModelStatus.STAGING
    created_at: datetime
    note: str = ""


class ModelEvent(CdtpModel):
    """Событие перехода статуса модели."""

    event_id: str
    model_id: str
    from_status: ModelStatus
    to_status: ModelStatus
    actor: str
    reason: str
    created_at: datetime


ALLOWED_MODEL_TRANSITIONS: dict[ModelStatus, frozenset[ModelStatus]] = {
    ModelStatus.STAGING: frozenset({ModelStatus.ACCEPTED, ModelStatus.REJECTED}),
    ModelStatus.ACCEPTED: frozenset({ModelStatus.ROLLED_BACK}),
    ModelStatus.REJECTED: frozenset(),
    ModelStatus.ROLLED_BACK: frozenset(),
}


def can_transition(old: ModelStatus, new: ModelStatus) -> bool:
    """Проверяет, допустим ли переход между статусами модели."""
    return new in ALLOWED_MODEL_TRANSITIONS[old]


MODELS_FILE = "models.jsonl"
EVENTS_FILE = "events.jsonl"


class ModelRegistry:
    """Append-only реестр моделей и событий переходов."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._lock = threading.Lock()

    @property
    def _models_path(self) -> Path:
        return self._root / MODELS_FILE

    @property
    def _events_path(self) -> Path:
        return self._root / EVENTS_FILE

    def register(self, record: ModelRecord) -> None:
        """Регистрирует модель. Повторная регистрация model_id запрещена."""
        with self._lock:
            if self._find_raw_unlocked(record.model_id) is not None:
                msg = f"Модель с model_id={record.model_id} уже зарегистрирована"
                raise ValueError(msg)
            self._root.mkdir(parents=True, exist_ok=True)
            with self._models_path.open("a", encoding="utf-8") as handle:
                handle.write(record.model_dump_json())
                handle.write("\n")

    def get(self, model_id: str) -> ModelRecord:
        """Возвращает модель с актуальным статусом. Нет записи -> KeyError."""
        with self._lock:
            record = self._find_raw_unlocked(model_id)
            if record is None:
                raise KeyError(model_id)
            return self._with_current_status_unlocked(record)

    def list_by_status(self, status: ModelStatus) -> list[ModelRecord]:
        """Возвращает модели с указанным актуальным статусом."""
        with self._lock:
            result: list[ModelRecord] = []
            for record in self._read_models_unlocked():
                current = self._with_current_status_unlocked(record)
                if current.status == status:
                    result.append(current)
            return result

    def transition(
        self,
        model_id: str,
        *,
        to_status: ModelStatus,
        actor: str,
        reason: str,
        now: datetime,
    ) -> ModelEvent:
        """Выполняет допустимый переход статуса и пишет событие в events.jsonl."""
        with self._lock:
            record = self._find_raw_unlocked(model_id)
            if record is None:
                raise KeyError(model_id)
            current = self._with_current_status_unlocked(record)
            if not can_transition(current.status, to_status):
                msg = (
                    f"Недопустимый переход {current.status.value} -> {to_status.value} "
                    f"для model_id={model_id}"
                )
                raise ValueError(msg)
            event = ModelEvent(
                event_id=f"evt-{model_id}-{len(self._events_for_unlocked(model_id)) + 1}",
                model_id=model_id,
                from_status=current.status,
                to_status=to_status,
                actor=actor,
                reason=reason,
                created_at=now,
            )
            self._root.mkdir(parents=True, exist_ok=True)
            with self._events_path.open("a", encoding="utf-8") as handle:
                handle.write(event.model_dump_json())
                handle.write("\n")
            return event

    def events(self, model_id: str) -> list[ModelEvent]:
        """Возвращает события модели в порядке добавления."""
        with self._lock:
            return self._events_for_unlocked(model_id)

    def production_model(self) -> ModelRecord | None:
        """Возвращает единственную ACCEPTED-модель.

        Если ACCEPTED-моделей несколько — ValueError (неоднозначность).
        Если нет — None.
        """
        accepted = self.list_by_status(ModelStatus.ACCEPTED)
        if len(accepted) > 1:
            ids = ", ".join(item.model_id for item in accepted)
            msg = f"Неоднозначность production-модели: несколько ACCEPTED ({ids})"
            raise ValueError(msg)
        if not accepted:
            return None
        return accepted[0]

    def rollback(
        self,
        model_id: str,
        *,
        actor: str,
        reason: str,
        now: datetime,
    ) -> ModelEvent:
        """Откатывает модель: переход в ROLLED_BACK."""
        return self.transition(
            model_id,
            to_status=ModelStatus.ROLLED_BACK,
            actor=actor,
            reason=reason,
            now=now,
        )

    def _read_models_unlocked(self) -> list[ModelRecord]:
        if not self._models_path.exists():
            return []
        items: list[ModelRecord] = []
        with self._models_path.open("r", encoding="utf-8") as handle:
            for line_no, raw in enumerate(handle, start=1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    items.append(ModelRecord.model_validate(json.loads(line)))
                except (json.JSONDecodeError, ValueError) as exc:
                    msg = f"{MODELS_FILE}: некорректная запись в строке {line_no}: {exc}"
                    raise ValueError(msg) from exc
        return items

    def _read_events_unlocked(self) -> list[ModelEvent]:
        if not self._events_path.exists():
            return []
        items: list[ModelEvent] = []
        with self._events_path.open("r", encoding="utf-8") as handle:
            for line_no, raw in enumerate(handle, start=1):
                line = raw.strip()
                if not line:
                    continue
                try:
                    items.append(ModelEvent.model_validate(json.loads(line)))
                except (json.JSONDecodeError, ValueError) as exc:
                    msg = f"{EVENTS_FILE}: некорректная запись в строке {line_no}: {exc}"
                    raise ValueError(msg) from exc
        return items

    def _find_raw_unlocked(self, model_id: str) -> ModelRecord | None:
        for record in self._read_models_unlocked():
            if record.model_id == model_id:
                return record
        return None

    def _events_for_unlocked(self, model_id: str) -> list[ModelEvent]:
        return [event for event in self._read_events_unlocked() if event.model_id == model_id]

    def _with_current_status_unlocked(self, record: ModelRecord) -> ModelRecord:
        status = record.status
        for event in self._events_for_unlocked(record.model_id):
            status = event.to_status
        if status == record.status:
            return record
        return record.model_copy(update={"status": status})
