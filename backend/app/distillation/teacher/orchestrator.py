"""Оркестратор отправки задач учителю.

Единственная точка, через которую задачи уходят внешнему провайдеру.
Проверяет политику данных до вызова, ограничивает параллелизм, повторяет
временные сбои и учитывает расход токенов.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime

from app.distillation.approval import (
    ApprovalRequiredError,
    ApprovalStore,
    TeacherApproval,
    assert_approved,
    load_or_create_auto,
)
from app.distillation.config import DistillationSettings, TeacherDataPolicy
from app.distillation.policy import DataPolicyViolation, assert_sendable, audit_line
from app.distillation.schema import SourceMode, TeacherRequest, TeacherResponse
from app.distillation.teacher.base import TeacherError, TeacherProvider


class TeacherOrchestrator:
    """Координирует безопасную отправку запросов учителю."""

    def __init__(
        self,
        teacher: TeacherProvider,
        *,
        settings: DistillationSettings,
        policy: TeacherDataPolicy,
        max_retries: int = 2,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        require_approval: bool = True,
        standing_approval: TeacherApproval | None = None,
    ) -> None:
        self._teacher = teacher
        self._settings = settings
        self._policy = policy
        self._max_retries = max_retries
        self._sleep = sleep if sleep is not None else asyncio.sleep
        self._require_approval = require_approval
        #: Постоянное разрешение (например, AUTO-ALL). Подставляется, когда
        #: вызывающий код не передал своё. Это не отключение гейта: запись
        #: всё равно проверяется на режим и лимиты.
        self._standing_approval = standing_approval
        self._spent_tokens = 0
        self._audit: list[str] = []
        self._approval_counts: dict[str, int] = {}

    async def generate(
        self,
        request: TeacherRequest,
        *,
        approval: TeacherApproval | None = None,
        has_approval: bool | None = None,
    ) -> TeacherResponse:
        """Сгенерировать ответ учителя с проверкой политики, ретраями и бюджетом."""
        approval = approval if approval is not None else self._standing_approval
        effective_has_approval = (
            approval is not None if has_approval is None else has_approval
        )
        try:
            assert_sendable(
                request.task, self._policy, has_approval=effective_has_approval
            )
        except DataPolicyViolation:
            self._audit.append(
                audit_line(request.task, self._policy, allowed=False)
            )
            raise

        if self._require_approval:
            self._assert_approval(
                approval,
                source_mode=request.task.source_mode,
                tasks=self._served_by_approval(approval) + 1,
                tokens=self._spent_tokens,
                task_id=request.task.task_id,
            )

        self._audit.append(audit_line(request.task, self._policy, allowed=True))

        if self._is_budget_exceeded():
            return self._error_response(request, "budget_exceeded")

        last_error: str | None = None
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            try:
                response = await self._teacher.generate(request)
            except (TeacherError, Exception) as exc:  # noqa: BLE001 - оркестратор обязан вернуть error
                last_error = str(exc)
                if attempt < self._max_retries:
                    await self._sleep(0.1 * (2**attempt))
                continue

            self._spent_tokens += response.tokens_in + response.tokens_out
            if self._require_approval and approval is not None:
                self._approval_counts[approval.approval_id] = (
                    self._served_by_approval(approval) + 1
                )
            return response

        return self._error_response(request, last_error or "teacher_failed")

    async def generate_batch(
        self,
        requests: Sequence[TeacherRequest],
        *,
        approval: TeacherApproval | None = None,
        has_approval: bool | None = None,
    ) -> list[TeacherResponse]:
        """Сгенерировать ответы с сохранением порядка и лимитом параллелизма."""
        approval = approval if approval is not None else self._standing_approval
        effective_has_approval = (
            approval is not None if has_approval is None else has_approval
        )
        for request in requests:
            try:
                assert_sendable(
                    request.task, self._policy, has_approval=effective_has_approval
                )
            except DataPolicyViolation:
                self._audit.append(
                    audit_line(request.task, self._policy, allowed=False)
                )
                raise

        if self._require_approval:
            served = self._served_by_approval(approval)
            for request in requests:
                self._assert_approval(
                    approval,
                    source_mode=request.task.source_mode,
                    tasks=served + len(requests),
                    tokens=self._spent_tokens,
                    task_id=request.task.task_id,
                )

        semaphore = asyncio.Semaphore(self._settings.max_parallel)
        results: list[TeacherResponse | None] = [None] * len(requests)

        async def _run(index: int, request: TeacherRequest) -> None:
            async with semaphore:
                results[index] = await self.generate(
                    request, approval=approval, has_approval=has_approval
                )

        async with asyncio.TaskGroup() as group:
            for index, request in enumerate(requests):
                group.create_task(_run(index, request))

        # TaskGroup гарантирует завершение всех задач или отмену группы.
        return [response for response in results if response is not None]

    def spent_tokens(self) -> int:
        """Суммарный расход токенов по успешным ответам учителя."""
        return self._spent_tokens

    def audit(self) -> list[str]:
        """Строки аудита по каждому запросу без содержимого задачи."""
        return list(self._audit)

    def _served_by_approval(self, approval: TeacherApproval | None) -> int:
        if approval is None:
            return 0
        return self._approval_counts.get(approval.approval_id, 0)

    def _assert_approval(
        self,
        approval: TeacherApproval | None,
        *,
        source_mode: SourceMode,
        tasks: int,
        tokens: int,
        task_id: str,
    ) -> None:
        try:
            assert_approved(
                approval,
                source_mode=source_mode,
                tasks=tasks,
                tokens=tokens,
            )
        except ApprovalRequiredError:
            approval_id = approval.approval_id if approval is not None else "none"
            self._audit.append(
                f"task_id={task_id} approval_id={approval_id} "
                "allowed=false reason=approval_required"
            )
            raise

    def _is_budget_exceeded(self) -> bool:
        budget = self._settings.budget_tokens
        return budget > 0 and self._spent_tokens >= budget

    def _error_response(self, request: TeacherRequest, error: str) -> TeacherResponse:
        return TeacherResponse(
            request_id=request.request_id,
            provider=self._teacher.name,
            model="",
            raw_text="",
            parsed=None,
            tokens_in=0,
            tokens_out=0,
            latency_ms=0,
            error=error,
            created_at=datetime.now(UTC),
        )


def build_orchestrator(
    teacher: TeacherProvider,
    *,
    settings: DistillationSettings,
    policy: TeacherDataPolicy | None = None,
    store: ApprovalStore | None = None,
    approved_by: str = "Diorlov",
    decision_reference: str = "Авторазрешение владельца на все батчи, 2026-12-01",
    now: datetime | None = None,
    require_approval: bool = True,
) -> TeacherOrchestrator:
    """Собрать оркестратор с постоянным авторазрешением.

    Авторазрешение — запись ``AUTO-ALL`` в журнале, а не отключение гейта:
    при сомнении в журнале видно, что разрешение было, и на что именно.
    """
    moment = now if now is not None else datetime.now(UTC)
    resolved_policy = policy if policy is not None else TeacherDataPolicy()
    approval: TeacherApproval | None = None
    if store is not None:
        approval = load_or_create_auto(
            store,
            approved_by=approved_by,
            decision_reference=decision_reference,
            now=moment,
        )
    return TeacherOrchestrator(
        teacher,
        settings=settings,
        policy=resolved_policy,
        require_approval=require_approval,
        standing_approval=approval,
    )
