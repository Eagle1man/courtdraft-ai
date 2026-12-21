from __future__ import annotations

from datetime import UTC, datetime

from app.distillation.factory.base import Severity, ValidationResult
from app.distillation.factory.validators import (
    AmountPreservationValidator,
    GroundingValidator,
    SchemaValidator,
)
from app.distillation.schema import SourceMode, TaskType, TrainingExample
from app.fav.schema import TextSpan


def _example(
    *,
    task_type: TaskType = TaskType.FACT_EXTRACTION,
    source_mode: SourceMode = SourceMode.SYNTHETIC,
    input_data: dict[str, object] | None = None,
    output: dict[str, object] | None = None,
    grounding: TextSpan | None = None,
) -> TrainingExample:
    return TrainingExample(
        example_id="ex-1",
        task_id="task-1",
        task_type=task_type,
        source_mode=source_mode,
        input={"text": "текст"} if input_data is None else input_data,
        output={"items": [{"value": 1}]} if output is None else output,
        teacher_provider="mock",
        grounding=grounding,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_schema_validator_accepts_valid_fact_extraction() -> None:
    example = _example(
        task_type=TaskType.FACT_EXTRACTION,
        output={"items": [{"fact": "ok"}]},
    )

    result = SchemaValidator().validate(example)

    assert result.passed is True
    assert result.issues == []


def test_schema_validator_rejects_missing_items() -> None:
    example = _example(
        task_type=TaskType.FACT_EXTRACTION,
        output={"facts": []},
    )

    result = SchemaValidator().validate(example)

    assert result.passed is False
    assert any(
        issue.code == "schema.items_missing" and issue.severity is Severity.ERROR
        for issue in result.issues
    )


def test_schema_validator_rejects_invalid_event_linking_decision() -> None:
    example = _example(
        task_type=TaskType.EVENT_LINKING,
        output={"items": [{"a": 1}], "decision": "LINK_MAYBE"},
    )

    result = SchemaValidator().validate(example)

    assert result.passed is False
    assert any(
        issue.code == "schema.decision_invalid" and issue.severity is Severity.ERROR
        for issue in result.issues
    )


def test_schema_validator_requires_fields_for_case_passport() -> None:
    example = _example(
        task_type=TaskType.CASE_PASSPORT,
        output={"items": []},
    )

    result = SchemaValidator().validate(example)

    assert result.passed is False
    assert any(
        issue.code == "schema.fields_missing" and issue.severity is Severity.ERROR
        for issue in result.issues
    )


def test_grounding_validator_synthetic_without_span_is_warning() -> None:
    example = _example(source_mode=SourceMode.SYNTHETIC, grounding=None)

    result = GroundingValidator().validate(example)

    assert result.passed is True
    assert len(result.issues) == 1
    assert result.issues[0].severity is Severity.WARNING
    assert result.issues[0].code == "grounding.synthetic_missing"


def test_grounding_validator_public_without_span_is_error() -> None:
    example = _example(source_mode=SourceMode.PUBLIC, grounding=None)

    result = GroundingValidator().validate(example)

    assert result.passed is False
    assert any(
        issue.code == "grounding.missing" and issue.severity is Severity.ERROR
        for issue in result.issues
    )


def test_grounding_validator_rejects_quote_mismatch() -> None:
    text = "hello world"
    grounding = TextSpan(start=0, end=5, quote="hello")
    example = _example(
        source_mode=SourceMode.PUBLIC,
        input_data={"text": "xxxxx world"},
        output={"items": [{"ok": True}]},
        grounding=grounding,
    )
    # sanity: grounding сам по себе валиден, но текст в input другой
    assert text[0:5] == "hello"

    result = GroundingValidator().validate(example)

    assert result.passed is False
    assert any(
        issue.code == "grounding.quote_mismatch" and issue.severity is Severity.ERROR
        for issue in result.issues
    )


def test_grounding_validator_accepts_correct_span() -> None:
    grounding = TextSpan(start=0, end=5, quote="hello")
    example = _example(
        source_mode=SourceMode.PUBLIC,
        input_data={"text": "hello world"},
        output={"items": [{"ok": True}]},
        grounding=grounding,
    )

    result = GroundingValidator().validate(example)

    assert result.passed is True
    assert result.issues == []


def test_amount_preservation_validator_passes_when_amount_present() -> None:
    example = _example(
        input_data={"text": "Сумма долга 1 500,00 рублей"},
        output={"items": [{"amount": "1 500,00"}]},
    )

    result = AmountPreservationValidator().validate(example)

    assert result.passed is True
    assert result.issues == []


def test_amount_preservation_validator_rejects_missing_amount() -> None:
    example = _example(
        input_data={"text": "Сумма долга 1 500,00 рублей"},
        output={"items": [{"amount": "другая сумма"}]},
    )

    result = AmountPreservationValidator().validate(example)

    assert result.passed is False
    assert any(
        issue.code == "amounts.missing" and issue.severity is Severity.ERROR
        for issue in result.issues
    )


def test_amount_preservation_validator_normalizes_nbsp_amount() -> None:
    example = _example(
        input_data={"text": "Сумма 1\u00a0500,00 рублей"},
        output={"items": [{"amount": "1500.00"}]},
    )

    result = AmountPreservationValidator().validate(example)

    assert result.passed is True
    assert result.issues == []


def test_all_validators_return_named_validation_result() -> None:
    example = _example()

    validators = [SchemaValidator(), GroundingValidator(), AmountPreservationValidator()]
    results = [validator.validate(example) for validator in validators]

    assert len(results) == 3
    for result in results:
        assert isinstance(result, ValidationResult)
        assert isinstance(result.validator, str)
        assert result.validator.strip() != ""
