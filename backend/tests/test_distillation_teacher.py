"""Тесты интерфейса учителя и детерминированной заглушки CDTP."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.distillation.schema import (
    Difficulty,
    SourceMode,
    TaskRecord,
    TaskType,
    TeacherRequest,
)
from app.distillation.teacher.base import TeacherError, TeacherProvider
from app.distillation.teacher.mock import MockTeacher


def _make_task(*, source_mode: SourceMode = SourceMode.SYNTHETIC) -> TaskRecord:
    return TaskRecord(
        task_id="task-001",
        task_type=TaskType.FACT_EXTRACTION,
        source_mode=source_mode,
        difficulty=Difficulty.EASY,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        input={"text": "Истец оплатил 1000 руб."},
    )


def _make_request(
    *,
    instruction: str = "Извлеки факты из текста",
    source_mode: SourceMode = SourceMode.SYNTHETIC,
    system_prompt: str = "Ты учитель.",
) -> TeacherRequest:
    return TeacherRequest(
        request_id="req-001",
        task=_make_task(source_mode=source_mode),
        system_prompt=system_prompt,
        instruction=instruction,
    )


async def test_mock_teacher_health() -> None:
    teacher = MockTeacher()
    assert await teacher.health() is True
    assert isinstance(teacher, TeacherProvider)


async def test_same_request_gives_same_raw_text() -> None:
    teacher = MockTeacher(now=lambda: datetime(2026, 5, 1, tzinfo=UTC))
    request = _make_request()

    first = await teacher.generate(request)
    second = await teacher.generate(request)

    assert first.raw_text == second.raw_text


async def test_parsed_matches_raw_text() -> None:
    teacher = MockTeacher()
    request = _make_request()

    response = await teacher.generate(request)

    assert response.parsed == json.loads(response.raw_text)
    assert isinstance(response.parsed, dict)


async def test_tokens_are_positive() -> None:
    teacher = MockTeacher()
    request = _make_request()

    response = await teacher.generate(request)

    assert response.tokens_in > 0
    assert response.tokens_out > 0


async def test_provider_and_model_from_constructor() -> None:
    teacher = MockTeacher(model="mock-teacher-v2")
    request = _make_request()

    response = await teacher.generate(request)

    assert response.provider == "mock"
    assert response.model == "mock-teacher-v2"


async def test_too_long_instruction_raises() -> None:
    teacher = MockTeacher()
    request = _make_request(instruction="x" * 10_001)

    with pytest.raises(TeacherError):
        await teacher.generate(request)


async def test_now_injection_controls_created_at() -> None:
    fixed = datetime(2026, 6, 15, 12, 30, 0, tzinfo=UTC)
    teacher = MockTeacher(now=lambda: fixed)
    request = _make_request()

    response = await teacher.generate(request)

    assert response.created_at == fixed


async def test_raw_text_is_canonical_sorted_json() -> None:
    teacher = MockTeacher()
    request = _make_request(instruction="Проверь факты")

    response = await teacher.generate(request)

    parsed = json.loads(response.raw_text)
    assert list(parsed.keys()) == sorted(parsed.keys())
    canonical = json.dumps(parsed, sort_keys=True, ensure_ascii=False)
    assert response.raw_text == canonical
    assert parsed["task_id"] == request.task.task_id
    assert parsed["task_type"] == request.task.task_type.value
    assert parsed["echo"] == request.instruction
