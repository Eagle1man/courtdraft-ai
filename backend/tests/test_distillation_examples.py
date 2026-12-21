"""Тесты преобразования ответов учителя в обучающие примеры."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.distillation.factory.examples import (
    ExampleBuildError,
    example_from_response,
    examples_from_batch,
)
from app.distillation.schema import (
    Difficulty,
    ExampleStatus,
    SourceMode,
    TaskRecord,
    TaskType,
    TeacherRequest,
    TeacherResponse,
)
from app.fav.schema import TextSpan


def _now() -> datetime:
    return datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)


def _make_task(
    *,
    task_type: TaskType = TaskType.FACT_EXTRACTION,
    source_mode: SourceMode = SourceMode.SYNTHETIC,
    task_input: dict[str, object] | None = None,
) -> TaskRecord:
    return TaskRecord(
        task_id="task-001",
        task_type=task_type,
        source_mode=source_mode,
        difficulty=Difficulty.EASY,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        input={"text": "Истец оплатил 1000 руб."} if task_input is None else task_input,
    )


def _make_request(task: TaskRecord | None = None) -> TeacherRequest:
    return TeacherRequest(
        request_id="req-001",
        task=task or _make_task(),
        system_prompt="Ты учитель.",
        instruction="Извлеки факты из текста",
    )


def _make_response(
    *,
    parsed: dict[str, object] | None = None,
    error: str | None = None,
    raw_text: str | None = None,
    provider: str = "mock",
    model: str = "mock-v1",
) -> TeacherResponse:
    if parsed is None and raw_text is None:
        raw_text = '{"items": []}'
    if raw_text is None:
        raw_text = "{}"
    return TeacherResponse(
        request_id="req-001",
        provider=provider,
        model=model,
        raw_text=raw_text,
        parsed=parsed,
        error=error,
        created_at=datetime(2026, 1, 2, tzinfo=UTC),
    )


def test_correct_pair_builds_teacher_done_example() -> None:
    request = _make_request()
    response = _make_response(parsed={"items": [{"fact": "оплата"}]})

    example = example_from_response(
        request,
        response,
        example_id="ex-001",
        now=_now(),
    )

    assert example.status is ExampleStatus.TEACHER_DONE
    assert example.example_id == "ex-001"
    assert example.validators_passed == []


def test_response_error_raises_build_error() -> None:
    request = _make_request()
    response = _make_response(error="таймаут провайдера", raw_text="", parsed=None)

    with pytest.raises(ExampleBuildError, match="таймаут провайдера"):
        example_from_response(request, response, example_id="ex-001", now=_now())


def test_parsed_none_raises_build_error() -> None:
    request = _make_request()
    response = _make_response(parsed=None, raw_text="не json")

    with pytest.raises(ExampleBuildError, match="ответ не разобран как JSON"):
        example_from_response(request, response, example_id="ex-001", now=_now())


def test_empty_example_id_raises_value_error() -> None:
    request = _make_request()
    response = _make_response(parsed={"items": []})

    with pytest.raises(ValueError, match="example_id"):
        example_from_response(request, response, example_id="", now=_now())


def test_grounding_is_preserved() -> None:
    request = _make_request()
    response = _make_response(parsed={"items": []})
    grounding = TextSpan(start=0, end=5, quote="Истец")

    example = example_from_response(
        request,
        response,
        example_id="ex-001",
        grounding=grounding,
        now=_now(),
    )

    assert example.grounding == grounding


def test_source_mode_and_task_type_are_transferred() -> None:
    task = _make_task(
        task_type=TaskType.AMOUNT_EXTRACTION,
        source_mode=SourceMode.PUBLIC,
    )
    request = _make_request(task)
    response = _make_response(parsed={"items": []})

    example = example_from_response(request, response, example_id="ex-001", now=_now())

    assert example.task_type is TaskType.AMOUNT_EXTRACTION
    assert example.source_mode is SourceMode.PUBLIC
    assert example.task_id == task.task_id


def test_batch_two_good_one_bad() -> None:
    good_task_1 = _make_task(task_input={"text": "a"})
    good_task_2 = _make_task(task_input={"text": "b"})
    bad_task = _make_task(task_input={"text": "c"})
    requests = [_make_request(good_task_1), _make_request(bad_task), _make_request(good_task_2)]
    responses = [
        _make_response(parsed={"ok": 1}),
        _make_response(parsed=None, raw_text="сломано"),
        _make_response(parsed={"ok": 2}),
    ]

    examples, errors = examples_from_batch(
        requests,
        responses,
        id_prefix="batch",
        now=_now(),
    )

    assert len(examples) == 2
    assert len(errors) == 1
    assert errors[0].startswith("1: ")
    assert "ответ не разобран как JSON" in errors[0]


def test_batch_different_lengths_raises_value_error() -> None:
    requests = [_make_request()]
    responses = [_make_response(parsed={}), _make_response(parsed={})]

    with pytest.raises(ValueError, match="длины"):
        examples_from_batch(requests, responses, id_prefix="batch", now=_now())


def test_batch_ids_are_formatted_with_prefix() -> None:
    requests = [_make_request(), _make_request()]
    responses = [_make_response(parsed={"a": 1}), _make_response(parsed={"b": 2})]

    examples, errors = examples_from_batch(
        requests,
        responses,
        id_prefix="cdtp",
        now=_now(),
    )

    assert errors == []
    assert [example.example_id for example in examples] == ["cdtp-0000", "cdtp-0001"]


def test_input_and_output_match_sources() -> None:
    task_input = {"text": "Суд взыскал 5000 руб.", "meta": {"page": 1}}
    parsed_output = {"items": [{"amount": 5000, "currency": "RUB"}]}
    request = _make_request(_make_task(task_input=task_input))
    response = _make_response(parsed=parsed_output, provider="openai", model="gpt-teacher")

    example = example_from_response(request, response, example_id="ex-001", now=_now())

    assert example.input == task_input
    assert example.output == parsed_output
    assert example.teacher_provider == "openai"
    assert example.teacher_model == "gpt-teacher"
    assert example.created_at == _now()
