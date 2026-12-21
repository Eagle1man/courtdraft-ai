"""Конвейер проверки обучающих примеров.

Статус ``APPROVED`` выставляется только здесь и только после прохождения
всех валидаторов без ``ERROR``. Ручного одобрения нет: иначе правило
«пример становится обучающим после проверки» теряет смысл.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.distillation.errors import ErrorRegistry, record_from_validation
from app.distillation.factory.base import Severity, ValidationResult, Validator
from app.distillation.schema import ExampleStatus, TrainingExample


class ExampleReport(BaseModel):
    """Отчёт проверки одного примера."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    example_id: str
    status: ExampleStatus
    results: list[ValidationResult]
    blocked_by: list[str] = Field(default_factory=list)


class FactoryPipeline:
    """Последовательно прогоняет пример через валидаторы и выносит вердикт."""

    def __init__(
        self,
        validators: Sequence[Validator],
        error_registry: ErrorRegistry | None = None,
    ) -> None:
        if not validators:
            msg = "нужен хотя бы один валидатор"
            raise ValueError(msg)
        self._validators: tuple[Validator, ...] = tuple(validators)
        self._error_registry = error_registry
        self._process_index = 0

    def process(self, example: TrainingExample) -> ExampleReport:
        """Проверить пример всеми валидаторами и вернуть отчёт.

        Пример не мутируется: он ``frozen``, а итоговый статус живёт в отчёте.
        """
        process_index = self._process_index
        self._process_index += 1

        results = [validator.validate(example) for validator in self._validators]
        blocked_by = [
            result.validator
            for result in results
            if any(issue.severity is Severity.ERROR for issue in result.issues)
        ]

        if blocked_by:
            status = ExampleStatus.REJECTED
        elif any(result.issues for result in results):
            status = ExampleStatus.VALIDATED
        else:
            status = ExampleStatus.APPROVED

        if status is ExampleStatus.REJECTED and self._error_registry is not None:
            combined = ValidationResult(
                validator="pipeline",
                issues=[issue for result in results for issue in result.issues],
            )
            records = record_from_validation(
                error_id=f"{example.example_id}-{process_index}",
                task_type=example.task_type,
                example_id=example.example_id,
                result=combined,
                now=datetime.now(UTC),
            )
            for record in records:
                self._error_registry.record(record)

        return ExampleReport(
            example_id=example.example_id,
            status=status,
            results=results,
            blocked_by=blocked_by,
        )

    def process_many(
        self, examples: Sequence[TrainingExample]
    ) -> list[ExampleReport]:
        """Проверить несколько примеров, сохраняя порядок."""
        return [self.process(example) for example in examples]

    def approve(
        self, example: TrainingExample, report: ExampleReport
    ) -> TrainingExample:
        """Вернуть trainable-копию примера.

        Это единственный легитимный путь получить ``APPROVED``: копия создаётся
        только из одобренного отчёта того же примера.
        """
        if report.status is not ExampleStatus.APPROVED:
            msg = (
                f"нельзя одобрить пример {example.example_id!r}: "
                f"статус отчёта {report.status.value!r}"
            )
            raise ValueError(msg)
        if report.example_id != example.example_id:
            msg = (
                f"отчёт принадлежит примеру {report.example_id!r}, "
                f"а передан {example.example_id!r}"
            )
            raise ValueError(msg)

        return example.model_copy(
            update={
                "status": ExampleStatus.APPROVED,
                "validators_passed": [result.validator for result in report.results],
            }
        )
