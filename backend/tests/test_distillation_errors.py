from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.distillation.errors import (
    ErrorKind,
    ErrorRecord,
    ErrorRegistry,
    record_from_validation,
)
from app.distillation.factory.base import Severity, ValidationIssue, ValidationResult
from app.distillation.schema import TaskType


def _record(
    error_id: str = "err-1",
    *,
    kind: ErrorKind = ErrorKind.SCHEMA,
    task_type: TaskType | None = TaskType.FACT_EXTRACTION,
    example_id: str | None = "ex-1",
    code: str = "schema.bad",
    message: str = "broken",
    created_at: datetime | None = None,
    resolved: bool = False,
) -> ErrorRecord:
    return ErrorRecord(
        error_id=error_id,
        kind=kind,
        task_type=task_type,
        example_id=example_id,
        code=code,
        message=message,
        created_at=created_at or datetime(2026, 1, 1, tzinfo=UTC),
        resolved=resolved,
    )


def _validation_result(*issues: ValidationIssue) -> ValidationResult:
    return ValidationResult(validator="test-validator", issues=list(issues))


def test_record_and_all(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    record = _record("err-1")

    registry.record(record)

    assert registry.all() == [record]


def test_record_duplicate_error_id_raises(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    registry.record(_record("err-1"))

    with pytest.raises(ValueError, match="error_id"):
        registry.record(_record("err-1", message="another"))


def test_unresolved_returns_only_unresolved(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    registry.record(_record("err-1", kind=ErrorKind.SCHEMA))
    registry.record(_record("err-2", kind=ErrorKind.GROUNDING))

    registry.resolve("err-1", now=datetime(2026, 1, 2, tzinfo=UTC), note="fixed")

    unresolved = registry.unresolved()

    assert [item.error_id for item in unresolved] == ["err-2"]
    assert all(not item.resolved for item in unresolved)


def test_resolve_creates_new_record_and_does_not_change_original(
    tmp_path: Path,
) -> None:
    registry = ErrorRegistry(tmp_path)
    original = _record("err-1", message="original")
    registry.record(original)

    resolved = registry.resolve(
        "err-1",
        now=datetime(2026, 1, 2, tzinfo=UTC),
        note="fixed",
    )

    all_records = registry.all()
    assert len(all_records) == 2
    assert all_records[0] == original
    assert all_records[0].resolved is False
    assert all_records[0].message == "original"
    assert resolved.error_id == "err-1"
    assert resolved.resolved is True
    assert resolved.message == "fixed"
    assert resolved.created_at == datetime(2026, 1, 2, tzinfo=UTC)
    assert all_records[1] == resolved


def test_resolve_missing_raises_key_error(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)

    with pytest.raises(KeyError):
        registry.resolve("missing", now=datetime(2026, 1, 2, tzinfo=UTC))


def test_counts_by_kind(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    registry.record(_record("err-1", kind=ErrorKind.SCHEMA))
    registry.record(_record("err-2", kind=ErrorKind.GROUNDING))
    registry.record(_record("err-3", kind=ErrorKind.SCHEMA))

    counts = registry.counts_by_kind()

    assert counts == {"SCHEMA": 2, "GROUNDING": 1}


def test_record_from_validation_creates_two_error_records() -> None:
    result = _validation_result(
        ValidationIssue(
            code="schema.missing",
            message="missing field",
            severity=Severity.ERROR,
        ),
        ValidationIssue(
            code="grounding.bad_span",
            message="bad span",
            severity=Severity.ERROR,
        ),
    )

    records = record_from_validation(
        error_id="val-1",
        task_type=TaskType.FACT_EXTRACTION,
        example_id="ex-1",
        result=result,
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert len(records) == 2
    assert [record.error_id for record in records] == ["val-1-0", "val-1-1"]
    assert all(record.task_type is TaskType.FACT_EXTRACTION for record in records)
    assert all(record.example_id == "ex-1" for record in records)


def test_record_from_validation_ignores_warning() -> None:
    result = _validation_result(
        ValidationIssue(
            code="schema.missing",
            message="missing field",
            severity=Severity.ERROR,
        ),
        ValidationIssue(
            code="grounding.synthetic_missing",
            message="synthetic without grounding",
            severity=Severity.WARNING,
        ),
    )

    records = record_from_validation(
        error_id="val-1",
        task_type=TaskType.FACT_EXTRACTION,
        example_id="ex-1",
        result=result,
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert len(records) == 1
    assert records[0].code == "schema.missing"


def test_record_from_validation_maps_kind_by_code() -> None:
    result = _validation_result(
        ValidationIssue(code="schema.bad", message="s", severity=Severity.ERROR),
        ValidationIssue(code="grounding.bad", message="g", severity=Severity.ERROR),
        ValidationIssue(code="amount.bad", message="a", severity=Severity.ERROR),
        ValidationIssue(code="unknown.bad", message="u", severity=Severity.ERROR),
    )

    records = record_from_validation(
        error_id="val-1",
        task_type=TaskType.AMOUNT_EXTRACTION,
        example_id="ex-1",
        result=result,
        now=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert [record.kind for record in records] == [
        ErrorKind.SCHEMA,
        ErrorKind.GROUNDING,
        ErrorKind.AMOUNT,
        ErrorKind.SCHEMA,
    ]


def test_records_persist_between_registry_instances(tmp_path: Path) -> None:
    registry = ErrorRegistry(tmp_path)
    registry.record(_record("err-1", kind=ErrorKind.POLICY))
    registry.resolve("err-1", now=datetime(2026, 1, 2, tzinfo=UTC), note="closed")

    reloaded = ErrorRegistry(tmp_path)

    assert len(reloaded.all()) == 2
    assert reloaded.unresolved() == []
    assert reloaded.counts_by_kind() == {"POLICY": 2}
