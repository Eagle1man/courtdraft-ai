"""Тесты конвейера проверки Data Factory."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.distillation.factory.base import (
    Severity,
    ValidationIssue,
    ValidationResult,
)
from app.distillation.factory.pipeline import FactoryPipeline
from app.distillation.schema import ExampleStatus, SourceMode, TaskType, TrainingExample


class _OkValidator:
    name = "ok"

    def validate(self, example: TrainingExample) -> ValidationResult:
        return ValidationResult(validator=self.name)


class _WarningValidator:
    name = "warning"

    def validate(self, example: TrainingExample) -> ValidationResult:
        return ValidationResult(
            validator=self.name,
            issues=[
                ValidationIssue(
                    code="W001",
                    message="подозрительное поле",
                    severity=Severity.WARNING,
                    field="output",
                )
            ],
        )


class _ErrorValidator:
    name = "error"

    def validate(self, example: TrainingExample) -> ValidationResult:
        return ValidationResult(
            validator=self.name,
            issues=[
                ValidationIssue(
                    code="E001",
                    message="критическая ошибка",
                    severity=Severity.ERROR,
                )
            ],
        )


def _example(example_id: str = "ex-1") -> TrainingExample:
    return TrainingExample(
        example_id=example_id,
        task_id="task-1",
        task_type=TaskType.FACT_EXTRACTION,
        source_mode=SourceMode.SYNTHETIC,
        input={"text": "истец просит взыскать долг"},
        output={"items": []},
        teacher_provider="mock",
        teacher_model="mock-v1",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_all_validators_pass_returns_approved() -> None:
    pipeline = FactoryPipeline([_OkValidator(), _OkValidator()])

    report = pipeline.process(_example())

    assert report.status is ExampleStatus.APPROVED
    assert report.blocked_by == []
    assert all(result.passed for result in report.results)


def test_error_blocks_example_and_reports_validator() -> None:
    pipeline = FactoryPipeline([_OkValidator(), _ErrorValidator()])

    report = pipeline.process(_example())

    assert report.status is ExampleStatus.REJECTED
    assert report.blocked_by == ["error"]


def test_only_warnings_returns_validated() -> None:
    pipeline = FactoryPipeline([_OkValidator(), _WarningValidator()])

    report = pipeline.process(_example())

    assert report.status is ExampleStatus.VALIDATED
    assert report.blocked_by == []
    assert any(result.issues for result in report.results)


def test_empty_validators_raise_value_error() -> None:
    with pytest.raises(ValueError, match="хотя бы один валидатор"):
        FactoryPipeline([])


def test_process_many_preserves_order_and_count() -> None:
    pipeline = FactoryPipeline([_OkValidator()])
    examples = [_example("ex-1"), _example("ex-2"), _example("ex-3")]

    reports = pipeline.process_many(examples)

    assert len(reports) == len(examples)
    assert [report.example_id for report in reports] == ["ex-1", "ex-2", "ex-3"]


def test_approve_on_approved_returns_approved_copy() -> None:
    pipeline = FactoryPipeline([_OkValidator()])
    example = _example()

    report = pipeline.process(example)
    approved = pipeline.approve(example, report)

    assert approved.status is ExampleStatus.APPROVED
    assert approved.validators_passed == ["ok"]


def test_approve_on_rejected_raises_value_error() -> None:
    pipeline = FactoryPipeline([_ErrorValidator()])
    example = _example()
    report = pipeline.process(example)

    with pytest.raises(ValueError, match="нельзя одобрить"):
        pipeline.approve(example, report)


def test_approve_with_foreign_example_id_raises_value_error() -> None:
    pipeline = FactoryPipeline([_OkValidator()])
    example = _example("ex-1")
    report = pipeline.process(example)
    other = _example("ex-2")

    with pytest.raises(ValueError, match="отчёт принадлежит примеру"):
        pipeline.approve(other, report)


def test_original_example_is_not_mutated() -> None:
    pipeline = FactoryPipeline([_OkValidator()])
    example = _example()

    report = pipeline.process(example)
    approved = pipeline.approve(example, report)

    assert example.status is ExampleStatus.CREATED
    assert example.validators_passed == []
    assert approved is not example


def test_approve_makes_example_trainable() -> None:
    pipeline = FactoryPipeline([_OkValidator()])
    example = _example()
    report = pipeline.process(example)

    approved = pipeline.approve(example, report)

    assert approved.is_trainable() is True
    assert example.is_trainable() is False
