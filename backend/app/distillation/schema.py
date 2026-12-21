"""Контракты CDTP: задача, ответ учителя, обучающий пример.

Границы выбраны так, чтобы платформа не зависела от конкретной LLM:
здесь только данные и их инварианты. Провайдеры, валидаторы и обучение —
отдельные модули.

Особое правило проекта: пример не становится обучающим, пока не прошёл
детерминированные проверки. Статус ``APPROVED`` нельзя выставить вручную
из кода-потребителя — его ставит только конвейер валидации.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum, unique
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.fav.schema import TextSpan

#: Версия контракта задачи. Меняется при изменении смысла полей: иначе
#: старые датасеты станут «другой задачей», а метрики — несравнимыми.
TASK_CONTRACT_VERSION = "cdtp-task-1.0"

Id = Annotated[str, Field(min_length=1, max_length=128)]


class CdtpModel(BaseModel):
    """База: неизменяемость и запрет лишних полей."""

    model_config = ConfigDict(extra="forbid", frozen=True)


@unique
class SourceMode(StrEnum):
    """Откуда взяты данные задачи (раздел 3.4 ТЗ).

    SYNTHETIC — синтетика, по умолчанию.
    PUBLIC — публичные документы с проверенными правами.
    APPROVED_ANONYMIZED — обезличенные данные при разрешённом основании.
    """

    SYNTHETIC = "SYNTHETIC"
    PUBLIC = "PUBLIC"
    APPROVED_ANONYMIZED = "APPROVED_ANONYMIZED"


@unique
class TaskType(StrEnum):
    """Реестр типов задач (раздел 4.2 ТЗ). Расширяется регистрацией."""

    FACT_EXTRACTION = "FACT_EXTRACTION"
    CASE_PASSPORT = "CASE_PASSPORT"
    EVENT_MENTION_EXTRACTION = "EVENT_MENTION_EXTRACTION"
    EVENT_LINKING = "EVENT_LINKING"
    SOURCE_DEPENDENCY = "SOURCE_DEPENDENCY"
    CONTRADICTION_DETECTION = "CONTRADICTION_DETECTION"
    AMOUNT_EXTRACTION = "AMOUNT_EXTRACTION"
    DATE_EXTRACTION = "DATE_EXTRACTION"
    LEGAL_NORM_IDENTIFICATION = "LEGAL_NORM_IDENTIFICATION"
    DOCUMENT_SECTION_GENERATION = "DOCUMENT_SECTION_GENERATION"


@unique
class Difficulty(StrEnum):
    """Уровень сложности задачи (раздел 4.3 ТЗ)."""

    EASY = "EASY"
    MEDIUM = "MEDIUM"
    HARD = "HARD"
    EXPERT = "EXPERT"


@unique
class ExampleStatus(StrEnum):
    """Жизненный цикл примера (раздел 5.3 ТЗ).

    APPROVED — единственный статус, из которого пример попадает в датасет.
    Достигается только прохождением валидаторов, не выставлением вручную.
    """

    CREATED = "CREATED"
    TEACHER_DONE = "TEACHER_DONE"
    VALIDATED = "VALIDATED"
    REJECTED = "REJECTED"
    APPROVED = "APPROVED"
    EXPORTED = "EXPORTED"


class TaskRecord(CdtpModel):
    """Постановка задачи для учителя или студента."""

    task_id: Id
    task_type: TaskType
    source_mode: SourceMode = SourceMode.SYNTHETIC
    difficulty: Difficulty = Difficulty.MEDIUM
    contract_version: str = TASK_CONTRACT_VERSION
    input: dict[str, object] = Field(default_factory=dict)
    expected_output_schema: dict[str, object] = Field(default_factory=dict)
    created_at: datetime
    status: ExampleStatus = ExampleStatus.CREATED

    def is_sendable_to_teacher(self) -> bool:
        """Можно ли отправлять задачу внешнему учителю.

        Синтетика — да. Публичные и обезличенные данные требуют отдельного
        разрешения на уровне политики, поэтому здесь ответ отрицательный:
        решение принимает ``TeacherDataPolicy``, а не тип задачи.
        """
        return self.source_mode is SourceMode.SYNTHETIC


class TeacherRequest(CdtpModel):
    """Запрос к учителю. Промпт и параметры, без привязки к провайдеру."""

    request_id: Id
    task: TaskRecord
    system_prompt: str = ""
    instruction: str = Field(min_length=1)
    max_tokens: int = Field(default=1024, gt=0, le=32768)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)


class TeacherResponse(CdtpModel):
    """Ответ учителя вместе с метаданными расхода.

    ``parsed`` заполняется только если ответ разобран как JSON по схеме.
    Сырой текст хранится всегда: без него нельзя разобрать отказ.
    """

    request_id: Id
    provider: str = Field(min_length=1)
    model: str = ""
    raw_text: str
    parsed: dict[str, object] | None = None
    tokens_in: int = Field(default=0, ge=0)
    tokens_out: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    error: str | None = None
    created_at: datetime

    @model_validator(mode="after")
    def _check_error(self) -> TeacherResponse:
        if self.error is None and not self.raw_text.strip() and self.parsed is None:
            msg = "пустой ответ учителя должен иметь error"
            raise ValueError(msg)
        return self


class TrainingExample(CdtpModel):
    """Проверенный пример для обучения.

    ``grounding`` — точный отрезок исходного текста (FAV TextSpan), а не
    пересказ: без него нельзя доказать, что пример не выдуман.
    """

    example_id: Id
    task_id: Id
    task_type: TaskType
    source_mode: SourceMode
    input: dict[str, object]
    output: dict[str, object]
    teacher_provider: str
    teacher_model: str = ""
    grounding: TextSpan | None = None
    validators_passed: list[str] = Field(default_factory=list)
    status: ExampleStatus = ExampleStatus.CREATED
    created_at: datetime

    def is_trainable(self) -> bool:
        """Годится ли пример в датасет."""
        return (
            self.status is ExampleStatus.APPROVED
            and bool(self.validators_passed)
            and (self.grounding is not None or self.source_mode is SourceMode.SYNTHETIC)
        )
