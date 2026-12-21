"""Тесты записи ошибок конвейера в ErrorRegistry."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from app.distillation.errors import ErrorRegistry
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


class _ErrorValidator:
    name = "error"

    def __init__(self, code: str = "E001", message: str = "критическая ошибка") -> None:
        self._code = code
        self._message = message

    def validate(self, example: TrainingExample) -> ValidationResult:
        return ValidationResult(
            validator=self.name,
            issues=[
                ValidationIssue(
                    code=self._code,
                    message=self._message,
                    severity=Severity.ERROR,
                )
            ],
        )


class _TwoErrorsValidator:
    name = "two_errors"

    def validate(self, example: TrainingExample) -> ValidationResult:
        return ValidationResult(
            validator=self.name,
            issues=[
                ValidationIssue(
                    code="E001",
                    message="первая ошибка",
                    severity=Severity.ERROR,
                ),
                ValidationIssue(
                    code="E002",
                    message="вторая ошибка",
                    severity=Severity.ERROR,
                ),
            ],
        )


class _WarningValidator:
    name = "warning"

    def validate(self, example: TrainingExample) -> ValidationResult:
        return ValidationResult(
            validator=self.name,
            issues=[
                ValidationIssue(
                    code="W001",
                    message="предупреждение",
                    severity=Severity.WARNING,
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


def _error_count(report_results: list[ValidationResult]) -> int:
    return sum(
        1
        for result in report_results
        for issue in result.issues
        if issue.severity is Severity.ERROR
    )


def test_without_registry_behavior_unchanged() -> None:
    pipeline = FactoryPipeline([_OkValidator(), _ErrorValidator()])
    example = _example()

    report = pipeline.process(example)

    assert report.status is ExampleStatus.REJECTED
    assert report.blocked_by == ["error"]
    assert report.example_id == "ex-1"


def test_rejected_with_registry_writes_records(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    pipeline = FactoryPipeline([_ErrorValidator()], error_registry=registry)

    report = pipeline.process(_example())

    assert report.status is ExampleStatus.REJECTED
    records = registry.all()
    assert len(records) > 0
    assert all(record.example_id == "ex-1" for record in records)


def test_record_count_matches_error_count_in_report(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    pipeline = FactoryPipeline(
        [_TwoErrorsValidator(), _ErrorValidator()],
        error_registry=registry,
    )

    report = pipeline.process(_example())

    assert report.status is ExampleStatus.REJECTED
    records = registry.all()
    assert len(records) == _error_count(report.results)


def test_approved_writes_nothing(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    pipeline = FactoryPipeline([_OkValidator()], error_registry=registry)

    report = pipeline.process(_example())

    assert report.status is ExampleStatus.APPROVED
    assert registry.all() == []


def test_process_many_writes_errors_for_all_rejected(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    pipeline = FactoryPipeline([_ErrorValidator()], error_registry=registry)
    examples = [_example("ex-1"), _example("ex-2"), _example("ex-3")]

    reports = pipeline.process_many(examples)

    assert all(report.status is ExampleStatus.REJECTED for report in reports)
    records = registry.all()
    assert len(records) == 3
    assert {record.example_id for record in records} == {"ex-1", "ex-2", "ex-3"}


def test_error_ids_unique_on_repeated_processing(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    pipeline = FactoryPipeline([_ErrorValidator()], error_registry=registry)
    example = _example("ex-1")

    first = pipeline.process(example)
    second = pipeline.process(example)

    assert first.status is ExampleStatus.REJECTED
    assert second.status is ExampleStatus.REJECTED
    records = registry.all()
    assert len(records) == 2
    error_ids = [record.error_id for record in records]
    assert len(set(error_ids)) == len(error_ids)
