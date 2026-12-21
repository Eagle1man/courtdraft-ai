"""Авторазрешение: запись, а не отключение гейта.

Владелец разрешил все батчи заранее. Проверяем, что это оформлено как
запись в журнале (видно, кто и на что разрешил), что она покрывает все
режимы, и что она НЕ открывает реальные материалы дела.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.distillation.approval import (
    AUTO_APPROVAL_ID,
    ApprovalStore,
    auto_approval,
    load_or_create_auto,
)
from app.distillation.config import DistillationSettings, TeacherDataPolicy
from app.distillation.policy import DataPolicyViolation, assert_sendable
from app.distillation.schema import (
    SourceMode,
    TaskRecord,
    TaskType,
    TeacherRequest,
    TeacherResponse,
)
from app.distillation.teacher.orchestrator import build_orchestrator

NOW = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)


class _EchoTeacher:
    name = "echo"

    async def health(self) -> bool:
        return True

    async def generate(self, request: TeacherRequest) -> TeacherResponse:
        return TeacherResponse(
            request_id=request.request_id,
            provider="echo",
            model="echo-1",
            raw_text='{"ok": true}',
            parsed={"ok": True},
            tokens_in=1,
            tokens_out=1,
            latency_ms=0,
            created_at=NOW,
        )


def _task(source_mode: SourceMode = SourceMode.SYNTHETIC) -> TaskRecord:
    return TaskRecord(
        task_id="task-1",
        task_type=TaskType.FACT_EXTRACTION,
        source_mode=source_mode,
        input={"text": "текст"},
        created_at=NOW,
    )


def test_auto_approval_covers_every_mode_and_no_limits() -> None:
    approval = auto_approval(
        approved_by="Diorlov", decision_reference="авторазрешение", now=NOW
    )
    assert approval.approval_id == AUTO_APPROVAL_ID
    assert set(approval.source_modes) == set(SourceMode)
    assert approval.max_tokens == 0
    assert approval.covers(SourceMode.APPROVED_ANONYMIZED, tasks=10**6, tokens=10**9)


def test_auto_approval_is_written_once(tmp_path: Path) -> None:
    store = ApprovalStore(tmp_path)
    first = load_or_create_auto(
        store, approved_by="Diorlov", decision_reference="авторазрешение", now=NOW
    )
    second = load_or_create_auto(
        store, approved_by="Diorlov", decision_reference="авторазрешение", now=NOW
    )
    assert first == second
    assert len(store.all()) == 1
    assert store.find(AUTO_APPROVAL_ID) == first


def test_auto_approval_does_not_open_real_case_data() -> None:
    """Разрешение покрывает режимы, но не отменяет запрет на реальные данные."""
    approval = auto_approval(
        approved_by="Diorlov", decision_reference="авторазрешение", now=NOW
    )
    policy = TeacherDataPolicy(allow_real_case_data=True)
    with pytest.raises(DataPolicyViolation):
        assert_sendable(
            _task(SourceMode.PUBLIC), policy, has_approval=approval.covers(
                SourceMode.PUBLIC, tasks=1, tokens=1
            )
        )


@pytest.mark.asyncio
async def test_orchestrator_uses_standing_approval(tmp_path: Path) -> None:
    store = ApprovalStore(tmp_path)
    orchestrator = build_orchestrator(
        _EchoTeacher(),
        settings=DistillationSettings(),
        store=store,
        now=NOW,
    )
    response = await orchestrator.generate(
        TeacherRequest(request_id="req-1", task=_task(), instruction="извлеки")
    )
    assert response.error is None
    assert store.find(AUTO_APPROVAL_ID) is not None


@pytest.mark.asyncio
async def test_orchestrator_without_standing_approval_still_blocks() -> None:
    """Если журнал не подключён, гейт не должен молча пропускать."""
    orchestrator = build_orchestrator(
        _EchoTeacher(),
        settings=DistillationSettings(),
        store=None,
        now=NOW,
    )
    with pytest.raises(Exception, match="разрешени"):
        await orchestrator.generate(
            TeacherRequest(request_id="req-2", task=_task(), instruction="извлеки")
        )
