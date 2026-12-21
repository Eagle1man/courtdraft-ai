"""Сквозная проверка PHASE 1: задача → политика → учитель → ответ.

Каждый модуль по отдельности зелёный ещё не значит, что они стыкуются.
Тест проходит тот же путь, что будет в конвейере, и проверяет, что
не-синтетическая задача не доходит до учителя.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.distillation import (
    DataPolicyViolation,
    Difficulty,
    MockTeacher,
    SourceMode,
    TaskType,
    TeacherDataPolicy,
    TeacherRequest,
    assert_sendable,
    default_registry,
)
from app.distillation.schema import TaskRecord

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _task(source_mode: SourceMode = SourceMode.SYNTHETIC) -> TaskRecord:
    registry = default_registry()
    return registry.build_task(
        TaskType.FACT_EXTRACTION,
        task_id="task-1",
        created_at=NOW,
        input={"text": "01.02.2020 поставлен товар на 150 000 руб."},
        difficulty=Difficulty.EASY,
        source_mode=source_mode,
    )


@pytest.mark.asyncio
async def test_synthetic_task_reaches_mock_teacher() -> None:
    task = _task()
    policy = TeacherDataPolicy()

    assert_sendable(task, policy)

    teacher = MockTeacher(now=lambda: NOW)
    response = await teacher.generate(
        TeacherRequest(
            request_id="req-1",
            task=task,
            instruction="извлеки факты",
            max_tokens=256,
        )
    )

    assert response.provider == "mock"
    assert response.error is None
    parsed = json.loads(response.raw_text)
    assert parsed["task_id"] == "task-1"
    assert parsed["task_type"] == TaskType.FACT_EXTRACTION.value
    assert response.tokens_out > 0


def test_non_synthetic_task_is_blocked_by_policy() -> None:
    task = _task(SourceMode.PUBLIC)
    with pytest.raises(DataPolicyViolation):
        assert_sendable(task, TeacherDataPolicy())


@pytest.mark.asyncio
async def test_mock_teacher_is_deterministic() -> None:
    task = _task()
    teacher = MockTeacher(now=lambda: NOW)
    request = TeacherRequest(request_id="req-1", task=task, instruction="извлеки факты")

    first = await teacher.generate(request)
    second = await teacher.generate(request)

    assert first.raw_text == second.raw_text
    assert first.parsed == second.parsed
