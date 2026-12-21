"""Тесты ручного разрешения владельца в оркестраторе учителя."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.distillation.approval import ApprovalRequiredError, TeacherApproval
from app.distillation.config import DistillationSettings, TeacherDataPolicy
from app.distillation.schema import (
    Difficulty,
    SourceMode,
    TaskRecord,
    TaskType,
    TeacherRequest,
    TeacherResponse,
)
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


def _make_response(request: TeacherRequest, *, provider: str = "spy") -> TeacherResponse:
    return TeacherResponse(
        request_id=request.request_id,
        provider=provider,
        model="mock-v1",
        raw_text='{"ok": true}',
        parsed={"ok": True},
        tokens_in=10,
        tokens_out=20,
        latency_ms=1,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


class SpyTeacher:
    name = "spy"

    def __init__(self) -> None:
        self.calls: list[TeacherRequest] = []

    async def generate(self, request: TeacherRequest) -> TeacherResponse:
        self.calls.append(request)
        return _make_response(request, provider=self.name)

    async def health(self) -> bool:
        return True


def _make_approval(
    *,
    approval_id: str = "A-1",
    source_modes: tuple[SourceMode, ...] = (SourceMode.SYNTHETIC,),
    max_tasks: int = 1,
    max_tokens: int = 0,
) -> TeacherApproval:
    return TeacherApproval(
        approval_id=approval_id,
        approved_by="owner",
        role="owner",
        source_modes=source_modes,
        max_tasks=max_tasks,
        max_tokens=max_tokens,
        approved_at=datetime(2026, 1, 1, tzinfo=UTC),
        decision_reference="DEC-1",
        note="test",
    )


async def test_generate_requires_approval_before_teacher_call() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=True,
    )

    with pytest.raises(ApprovalRequiredError):
        await orchestrator.generate(_make_request())

    assert teacher.calls == []


async def test_second_call_exceeds_approval_task_limit() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=True,
    )
    approval = _make_approval(max_tasks=1)

    first = await orchestrator.generate(_make_request(request_id="req-1", task_id="task-1"), approval=approval)
    assert first.error is None

    with pytest.raises(ApprovalRequiredError):
        await orchestrator.generate(_make_request(request_id="req-2", task_id="task-2"), approval=approval)

    assert len(teacher.calls) == 1


async def test_approval_not_covering_source_mode_raises() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=True,
    )
    approval = _make_approval(source_modes=(SourceMode.PUBLIC,), max_tasks=1)

    with pytest.raises(ApprovalRequiredError):
        await orchestrator.generate(_make_request(source_mode=SourceMode.SYNTHETIC), approval=approval)

    assert teacher.calls == []


async def test_approval_covering_request_returns_response() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=True,
    )
    approval = _make_approval(max_tasks=2)

    response = await orchestrator.generate(_make_request(), approval=approval)

    assert response.error is None
    assert response.parsed == {"ok": True}
    assert len(teacher.calls) == 1


async def test_generate_batch_rejects_when_tasks_exceed_approval() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=True,
    )
    approval = _make_approval(max_tasks=2)
    requests = [_make_request(request_id=f"req-{i}", task_id=f"task-{i}") for i in range(3)]

    with pytest.raises(ApprovalRequiredError):
        await orchestrator.generate_batch(requests, approval=approval)

    assert teacher.calls == []


async def test_generate_batch_with_sufficient_approval_returns_all() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(max_parallel=2),
        policy=TeacherDataPolicy(),
        require_approval=True,
    )
    approval = _make_approval(max_tasks=3)
    requests = [_make_request(request_id=f"req-{i}", task_id=f"task-{i}") for i in range(3)]

    responses = await orchestrator.generate_batch(requests, approval=approval)

    assert [r.request_id for r in responses] == ["req-0", "req-1", "req-2"]
    assert all(r.error is None for r in responses)
    assert len(teacher.calls) == 3


async def test_require_approval_false_works_without_approval() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=False,
    )

    response = await orchestrator.generate(_make_request())

    assert response.error is None
    assert len(teacher.calls) == 1


async def test_audit_contains_approval_id_or_refusal_mark() -> None:
    teacher = SpyTeacher()
    orchestrator = TeacherOrchestrator(
        teacher,
        settings=DistillationSettings(),
        policy=TeacherDataPolicy(),
        require_approval=True,
    )
    approval = _make_approval(approval_id="A-42", max_tasks=1)

    await orchestrator.generate(_make_request(request_id="req-ok", task_id="task-ok"), approval=approval)

    with pytest.raises(ApprovalRequiredError):
        await orchestrator.generate(_make_request(request_id="req-denied", task_id="task-denied"), approval=approval)

    audit = orchestrator.audit()
    assert any("A-42" in line for line in audit)
    assert any("approval" in line.lower() and ("denied" in line.lower() or "allowed=false" in line.lower()) for line in audit)
