"""Состояние прогона оркестратора.

Это не «свободные агенты», а явные стадии с проверяемыми входами. Порядок
стадий и бюджет зафиксированы кодом: модель не может перейти к финалу,
миновав проверку, или выйти за лимит шагов/токенов.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, TypedDict


class AgentStage(StrEnum):
    PLAN = "plan"
    RETRIEVE = "retrieve"
    ANALYZE = "analyze"
    DRAFT = "draft"
    VERIFY = "verify"
    FIX = "fix"
    FINAL = "final"
    ABSTAIN = "abstain"
    FAILED = "failed"


class AgentRole(StrEnum):
    SUPERVISOR = "supervisor"
    RETRIEVER = "retriever"
    ANALYST = "analyst"
    DRAFTER = "drafter"
    VERIFIER = "verifier"


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    ABSTAINED = "abstained"
    FAILED = "failed"


# Единственный разрешённый маршрут. FIX возвращается в DRAFT, но не чаще
# двух раз: третье замечание заканчивается partial, а не молчаливым PASS.
STAGE_ORDER: tuple[AgentStage, ...] = (
    AgentStage.PLAN,
    AgentStage.RETRIEVE,
    AgentStage.ANALYZE,
    AgentStage.DRAFT,
    AgentStage.VERIFY,
    AgentStage.FINAL,
)


@dataclass(frozen=True)
class AgentBudget:
    max_steps: int = 24
    max_tokens: int = 24_000
    max_fix_rounds: int = 2
    deadline_sec: int = 300

    def exceeded(self, *, steps: int, tokens: int) -> bool:
        """Бюджет исчерпан — дальше только partial с честной причиной."""
        return steps >= self.max_steps or tokens >= self.max_tokens


class RunState(TypedDict, total=False):
    """Состояние графа; ключи optional, чтобы узлы могли обновлять часть."""

    run_id: str
    case_id: str
    actor: str
    profile: str
    stage: AgentStage
    status: RunStatus
    fix_rounds: int
    steps_used: int
    tokens_used: int
    pack: Any
    template: dict[str, Any]
    contract_context: str
    contract_passed: int
    contract_blocked: int
    retrieval_hits: list[dict[str, Any]]
    analysis: str
    draft_text: str
    fix_hints: list[str]
    verification: dict[str, Any]
    verification_status: str
    blocking_issue_types: list[str]
    verifier_verdict: dict[str, Any]
    final_text: str
    error_type: str


def new_run_state(
    *, run_id: str, case_id: str, actor: str = "system", profile: str = "civil"
) -> RunState:
    """Начальное состояние: никаких данных документа до узла retrieve."""
    return {
        "run_id": run_id,
        "case_id": case_id,
        "actor": actor,
        "profile": profile,
        "stage": AgentStage.PLAN,
        "status": RunStatus.RUNNING,
        "fix_rounds": 0,
        "steps_used": 0,
        "tokens_used": 0,
    }
