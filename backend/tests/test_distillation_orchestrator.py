"""Тесты оркестратора отправки задач учителю."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime

import pytest

from app.distillation.config import DistillationSettings, TeacherDataPolicy
from app.distillation.policy import DataPolicyViolation
from app.distillation.schema import (
    Difficulty,
    SourceMode,
    TaskRecord,
    TaskType,
    TeacherRequest,
    TeacherResponse,
)
from app.distillation.teacher.base import TeacherError
from app.distillation.teacher.orchestrator import TeacherOrchestrator


def _make_task(
    *,
    task_id: str = "task-001",
    source_mode: SourceMode = SourceMode.SYNTHETIC,
) -> TaskRecord:
    return TaskRecord(
        task_id=task_id,
        task_type=TaskType.FACT_EXTRACTION,
        source_mode=source_mode,
        difficulty=Difficulty.EASY,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        input={"text": "Истец оплатил 1000 руб."},
    )


def _make_request(
    *,
    request_id: str = "req-001",
    task_id: str = "task-001",
    source_mode: SourceMode = SourceMode.SYNTHETIC,
) -> TeacherRequest:
    return TeacherRequest(
        request_id=request_id,
        task=_make_task(task_id=task_id, source_mode=source_mode),
        instruction="Извлеки факты из текста",
    )


def _make_response(
    request: TeacherRequest,
    *,
    tokens_in: int = 10,
    tokens_out: int = 20,
    provider: str = "mock",
) -> TeacherResponse:
    return TeacherResponse(
        request_id=request.request_id,
        provider=provider,
        model="mock-v1",
        raw_text='{"ok": true}',
        parsed={"ok": True},
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        latency_ms=1,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


class SpyTeacher:
    name = "spy"

    def __init__(
        self,
        *,
        response_factory: Callable[[TeacherRequest], TeacherResponse] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.calls: list[TeacherRequest] = []
        self._response_factory = response_factory
        self._error = error

    async def generate(self, request: TeacherRequest) -> TeacherResponse:
        self.calls.append(request)
        if self._error is not None:
            raise self._error
        if self._response_factory is not None:
            return self._response_factory(request)
        return _make_response(request, provider=self.name)

    async def health(self) -> bool:
        return True


class ConcurrencyTeacher:
    name = "concurrent"

    def __init__(self) -> None:
        self.active = 0
        self.max_active = 0

    async def generate(self, request: TeacherRequest) -> TeacherResponse:
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(0.01)
            return _make_response(request, provider=self.name)
        finally:
            self.active -= 1

    async def health(self) -> bool:
        return True


async def test_successful_call_returns_teacher_response() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=False,
    )
    request = _make_request()

    response = await orchestrator.generate(request)

    assert response.error is None
    assert response.request_id == request.request_id
    assert response.parsed == {"ok": True}
    assert len(teacher.calls) == 1


async def test_non_synthetic_task_raises_before_teacher_call() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=False,
    )
    request = _make_request(source_mode=SourceMode.PUBLIC)

    with pytest.raises(DataPolicyViolation):
        await orchestrator.generate(request)

    assert teacher.calls == []


async def test_teacher_error_retries_and_returns_error_response() -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    teacher = SpyTeacher(error=TeacherError("временный сбой"))
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=False,
        max_retries=2,
        sleep=fake_sleep,
    )

    response = await orchestrator.generate(_make_request())

    assert response.error is not None
    assert "временный сбой" in response.error
    assert response.request_id == "req-001"


async def test_teacher_call_count_is_one_plus_max_retries() -> None:
    async def fake_sleep(_: float) -> None:
        return None

    teacher = SpyTeacher(error=TeacherError("сбой"))
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=False,
        max_retries=3,
        sleep=fake_sleep,
    )

    await orchestrator.generate(_make_request())

    assert len(teacher.calls) == 4


async def test_sleep_called_with_increasing_delay() -> None:
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    teacher = SpyTeacher(error=RuntimeError("boom"))
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=False,
        max_retries=3,
        sleep=fake_sleep,
    )

    await orchestrator.generate(_make_request())

    assert sleeps == [0.1, 0.2, 0.4]


async def test_generate_batch_preserves_order() -> None:
    async def factory(request: TeacherRequest) -> TeacherResponse:
        # Разная задержка, чтобы завершение шло не по порядку.
        delay = 0.03 - (int(request.request_id.rsplit("-", 1)[1]) * 0.01)
        await asyncio.sleep(max(delay, 0))
        return _make_response(request, tokens_in=1, tokens_out=1)

    # Для проверки порядка используем учителя с задержкой по id.
    class OrderedTeacher:
        name = "ordered"

        async def generate(self, request: TeacherRequest) -> TeacherResponse:
            delay = 0.03 - (int(request.request_id.rsplit("-", 1)[1]) * 0.01)
            await asyncio.sleep(max(delay, 0))
            return _make_response(request, tokens_in=1, tokens_out=1, provider=self.name)

        async def health(self) -> bool:
            return True

    orchestrator = TeacherOrchestrator(
        OrderedTeacher(),
        settings=DistillationSettings(max_parallel=3),
        policy=TeacherDataPolicy(),
        require_approval=False,
    )
    requests = [_make_request(request_id=f"req-{i}", task_id=f"task-{i}") for i in range(3)]

    responses = await orchestrator.generate_batch(requests)

    assert [r.request_id for r in responses] == ["req-0", "req-1", "req-2"]


async def test_generate_batch_respects_max_parallel() -> None:
    teacher = ConcurrencyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(max_parallel=2),
        policy=TeacherDataPolicy(),
        require_approval=False,
    )
    requests = [_make_request(request_id=f"req-{i}", task_id=f"task-{i}") for i in range(5)]

    responses = await orchestrator.generate_batch(requests)

    assert len(responses) == 5
    assert teacher.max_active <= 2
    assert teacher.max_active >= 1


async def test_budget_exceeded_returns_error_without_teacher_call() -> None:
    teacher = SpyTeacher(response_factory=lambda r: _make_response(r, tokens_in=1, tokens_out=0))
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(budget_tokens=1),
        policy=TeacherDataPolicy(),
        require_approval=False,
    )

    first = await orchestrator.generate(_make_request(request_id="req-1", task_id="task-1"))
    second = await orchestrator.generate(_make_request(request_id="req-2", task_id="task-2"))

    assert first.error is None
    assert second.error == "budget_exceeded"
    assert len(teacher.calls) == 1


async def test_spent_tokens_sums_input_and_output() -> None:
    responses = {
        "req-1": (11, 22),
        "req-2": (3, 4),
    }

    def factory(request: TeacherRequest) -> TeacherResponse:
        tokens_in, tokens_out = responses[request.request_id]
        return _make_response(request, tokens_in=tokens_in, tokens_out=tokens_out)

    teacher = SpyTeacher(response_factory=factory)
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=False,
    )

    await orchestrator.generate(_make_request(request_id="req-1", task_id="task-1"))
    await orchestrator.generate(_make_request(request_id="req-2", task_id="task-2"))

    assert orchestrator.spent_tokens() == 40


async def test_audit_contains_allowed_and_denied_entries() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=False,
    )

    await orchestrator.generate(_make_request(request_id="req-ok", task_id="task-ok"))

    with pytest.raises(DataPolicyViolation):
        await orchestrator.generate(
            _make_request(
                request_id="req-denied",
                task_id="task-denied",
                source_mode=SourceMode.PUBLIC,
            )
        )

    audit = orchestrator.audit()
    assert any("task_id=task-ok" in line and "allowed=true" in line for line in audit)
    assert any("task_id=task-denied" in line and "allowed=false" in line for line in audit)

