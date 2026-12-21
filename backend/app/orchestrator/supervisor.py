"""Supervisor: бюджет, маршрут и запись трассы.

Supervisor — единственный, кто проверяет лимиты и пишет шаги. Узлы не
не могут «тихо» продолжить после превышения бюджета: они получают отказ
до вызова модели, и прогон завершается `partial` с причиной.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from .state import AgentBudget, AgentRole, AgentStage, RunStatus
from .trace import RunTraceWriter, StageRecord, TokenUsage, ToolCall


class Supervisor:
    def __init__(self, *, budget: AgentBudget, trace: RunTraceWriter) -> None:
        self._budget = budget
        self._trace = trace

    def check(self, state: dict[str, Any], stage: AgentStage) -> str:
        """Вернуть причину отказа или пустую строку, если шаг разрешён."""
        if state.get("steps_used", 0) >= self._budget.max_steps:
            return "max_steps"
        if state.get("tokens_used", 0) >= self._budget.max_tokens:
            return "max_tokens"
        if stage is AgentStage.FIX and state.get("fix_rounds", 0) >= self._budget.max_fix_rounds:
            return "max_fix_rounds"
        return ""

    @property
    def budget(self) -> AgentBudget:
        return self._budget

    def record(
        self,
        state: dict[str, Any],
        *,
        stage: AgentStage,
        role: AgentRole,
        started: float,
        model: str = "",
        provider: str = "",
        is_mock: bool = False,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        tools: Sequence[ToolCall] = (),
        citations: Sequence[str] = (),
        output: str = "",
        status: str = "ok",
    ) -> None:
        """Записать один шаг; текст в трассу не попадает — только хеш."""
        from .trace import digest

        self._trace.append_step(
            StageRecord(
                index=int(state.get("steps_used", 0)),
                stage=stage,
                role=role,
                finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
                latency_ms=int((time.monotonic() - started) * 1000),
                model=model,
                provider=provider,
                is_mock=is_mock,
                tokens=TokenUsage(prompt=prompt_tokens, completion=completion_tokens),
                tools=tuple(tools),
                citations=tuple(citations),
                output_sha256=digest(output) if output else "",
                status=status,
            )
        )

    def fail(self, stage: AgentStage, error_type: str) -> None:
        self._trace.set_error(stage=stage, error_type=error_type)

    def finish(
        self,
        status: RunStatus,
        *,
        final: Any = None,
        fix_rounds: int = 0,
    ) -> None:
        self._trace.finalize(status, final=final, fix_rounds=fix_rounds)
