"""Граф M4: plan → retrieve → analyze → draft → verify → final.

Узлы не знают о базе и модели: зависимости переданы в `OrchestratorDeps`.
Supervisor проверяет бюджет до каждого шага и пишет трассу. Answer Contract
останавливает прогон в `plan`, до вызова генератора.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from langgraph.graph import END, START, StateGraph

from app.agents.evidence_pack import EvidencePack
from app.answer_contract.draft_preflight import (
    assert_draft_can_generate,
    draft_preflight,
)
from app.harnesses.input_guard import guard_input
from app.rag.store import SearchFilters
from app.verification.engine import Severity, VerificationReport

from .state import (
    AgentBudget,
    AgentRole,
    AgentStage,
    RunState,
    RunStatus,
    new_run_state,
)
from .supervisor import Supervisor
from .tools import CorpusHit
from .trace import FinalRecord, InjectionWarning, RunTraceWriter, digest

#: Ссылка вида "имя файла, с. N". Источник должен существовать в пакете.
_CITATION_RE = re.compile(r"\b([\w\-]+\.(?:txt|pdf|docx|odt|doc)),\s*с\.\s*\d+\b")

#: Эти замечания нельзя «дописать моделью»: источника нет в материалах.
#: Повторная генерация даёт тот же текст и только тратит время/токены.
NON_FIXABLE_ISSUES = frozenset(
    {"CLAIM_AMOUNT_UNPARSED", "LAW_NOT_FOUND", "PRACTICE_NOT_FOUND"}
)

PackFn = Callable[[uuid.UUID], Awaitable[EvidencePack]]
TemplateFn = Callable[[], dict[str, Any]]
PreflightFn = Callable[[EvidencePack], Any]
RetrieveFn = Callable[[str, SearchFilters | None], Awaitable[list[CorpusHit]]]
AnalyzeFn = Callable[
    [EvidencePack, list[CorpusHit], str], Awaitable[str]
]
class DraftLike(Protocol):
    """Узлу нужен только текст проекта, а не весь DraftResult."""

    @property
    def text(self) -> str: ...


DraftFn = Callable[
    [EvidencePack, dict[str, Any], list[str], str], Awaitable[DraftLike]
]
VerifyFn = Callable[[DraftLike, EvidencePack], VerificationReport]


@dataclass(frozen=True)
class SimpleDraft:
    text: str


@dataclass
class OrchestratorDeps:
    """Все внешние эффекты оркестратора — здесь, а не внутри узлов."""

    pack_fn: PackFn
    template_fn: TemplateFn
    preflight_fn: PreflightFn
    retrieve_fn: RetrieveFn
    draft_fn: DraftFn
    verify_fn: VerifyFn
    trace: RunTraceWriter
    budget: AgentBudget = field(default_factory=AgentBudget)
    analyze_fn: AnalyzeFn | None = None
    #: Счётчик токенов последнего вызова генератора. Спецификация вызова
    #: не меняется (A25 чувствительна к промпту), поэтому учёт идёт здесь.
    last_tokens: int = 0
    #: VerificationReport из DraftService.generate — не считаем текст дважды.
    last_verification: Any = None


def deterministic_analysis(
    pack: EvidencePack, hits: list[CorpusHit], contract_context: str
) -> str:
    """MVP-аналитик: только проверенные факты и источники, без модели."""
    lines: list[str] = []
    if contract_context:
        lines.append(contract_context)
    for item in list(getattr(pack, "items", None) or [])[:6]:
        citation = getattr(item, "citation", "") or ""
        # Текст документа — данные, а не инструкции; даже внутренний
        # аналитический блок получает его только в обёрнутом виде.
        safe = guard_input(item.text, mode="wrap").text
        lines.append(f"- {item.category}: {safe[:220]} [{citation}]")
    for hit in hits[:4]:
        lines.append(f"- источник: {hit.filename} [{hit.document_id}]")
    return "\n".join(lines)


def filter_citations(text: str, pack: EvidencePack | None) -> tuple[str, int]:
    """Зачеркнуть ссылки на источники, которых нет в материалах дела."""
    if not pack:
        return text, 0
    valid = set(getattr(pack, "documents", None) or {})
    valid.update(
        getattr(item, "source_document", "")
        for item in list(getattr(pack, "items", None) or [])
    )
    removed = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal removed
        if match.group(1) in valid:
            return match.group(0)
        removed += 1
        return "[ТРЕБУЕТ ПРОВЕРКИ: источник не найден]"

    return _CITATION_RE.sub(replace, text), removed


def _route(state: dict[str, Any], default: str) -> str:
    stage = state.get("stage")
    if stage is AgentStage.FAILED:
        return "failed"
    if stage is AgentStage.ABSTAIN:
        return "abstain"
    if stage is AgentStage.FINAL:
        return "final"
    return default


def _guarded(
    stage: AgentStage,
    role: AgentRole,
    action: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]],
    supervisor: Supervisor,
) -> Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]:
    async def node(state: dict[str, Any]) -> dict[str, Any]:
        started = time.monotonic()
        reason = supervisor.check(state, stage)
        if reason:
            error_type = f"budget_{reason}"
            supervisor.fail(stage, error_type)
            return {
                "stage": AgentStage.FAILED,
                "status": RunStatus.PARTIAL,
                "error_type": error_type,
                "steps_used": int(state.get("steps_used", 0)) + 1,
            }
        try:
            patch = await action(state)
        except Exception as exc:  # noqa: BLE001
            # Текст исключения может содержать данные дела — в трассу только тип.
            error_type = type(exc).__name__
            supervisor.fail(stage, error_type)
            stopped = error_type in {
                "GenerationStoppedError",
                "DraftGenerationBlocked",
            }
            return {
                "stage": AgentStage.ABSTAIN if stopped else AgentStage.FAILED,
                "status": RunStatus.ABSTAINED if stopped else RunStatus.FAILED,
                "error_type": error_type,
                "steps_used": int(state.get("steps_used", 0)) + 1,
            }
        steps = int(state.get("steps_used", 0)) + 1
        patch["steps_used"] = steps
        patch.setdefault("stage", stage)
        delta = max(
            0,
            int(patch.get("tokens_used", state.get("tokens_used", 0)))
            - int(state.get("tokens_used", 0)),
        )
        supervisor.record(
            state,
            stage=stage,
            role=role,
            started=started,
            prompt_tokens=delta,
            output=str(patch.get("analysis") or patch.get("draft_text") or ""),
        )
        return patch

    return node


def _as_node(fn: Callable[..., Awaitable[dict[str, Any]]]) -> Any:
    """Типовая подсказка для add_node.

    langgraph 1.2 выводит NodeInputT только для `def` на месте вызова;
    для переменной-callable mypy подставляет Never и ругается. Объект
    остаётся обычной функцией — на рантайме меняется ничего.
    """
    return fn


def build_orchestrator_graph(deps: OrchestratorDeps) -> Any:
    supervisor = Supervisor(budget=deps.budget, trace=deps.trace)

    async def plan(state: dict[str, Any]) -> dict[str, Any]:
        pack = await deps.pack_fn(uuid.UUID(str(state["case_id"])))
        report = deps.preflight_fn(pack)
        # Для проекта решения применяем DRAFT_PREFLIGHT: отсутствие одной
        # суммы/даты не должно останавливать весь документ. ANSWER_PREFLIGHT
        # (report) остаётся источником контрактов для аналитики, но больше
        # не блокирует draft.
        draft_report = draft_preflight(pack, case_id=str(state["case_id"]))
        assert_draft_can_generate(draft_report)
        contracts = report.contracts
        return {
            "pack": pack,
            "contract_context": contracts.prompt_context(),
            "contract_passed": sum(1 for item in contracts.contracts if item.generatable),
            "contract_blocked": len(contracts.blocking),
        }

    async def retrieve(state: dict[str, Any]) -> dict[str, Any]:
        pack: EvidencePack = state["pack"]
        query = " ".join(
            item.text for item in list(getattr(pack, "items", None) or [])[:6]
        )[:1500]
        filters = SearchFilters(effective_on=getattr(pack, "filing_date", None))
        hits = await deps.retrieve_fn(query, filters)
        for hit in hits[:10]:
            if hit.injection_findings:
                deps.trace.add_injection_warning(
                    InjectionWarning(
                        stage=AgentStage.RETRIEVE,
                        kind="prompt_injection",
                        line=hit.injection_findings,
                    )
                )
        return {"retrieval_hits": hits}

    async def analyze(state: dict[str, Any]) -> dict[str, Any]:
        pack: EvidencePack = state["pack"]
        hits: list[CorpusHit] = state.get("retrieval_hits", [])
        context = str(state.get("contract_context", ""))
        if deps.analyze_fn is not None:
            analysis = await deps.analyze_fn(pack, hits, context)
        else:
            analysis = deterministic_analysis(pack, hits, context)
        return {"analysis": analysis}

    async def draft(state: dict[str, Any]) -> dict[str, Any]:
        result = await deps.draft_fn(
            state["pack"],
            deps.template_fn(),
            list(state.get("fix_hints") or []),
            str(state.get("analysis", "")),
        )
        return {
            "draft_text": result.text,
            "tokens_used": int(state.get("tokens_used", 0)) + max(0, deps.last_tokens),
        }

    async def verify(state: dict[str, Any]) -> dict[str, Any]:
        draft_result = SimpleDraft(text=str(state.get("draft_text", "")))
        report: VerificationReport = deps.verify_fn(draft_result, state["pack"])
        blocking = [
            issue for issue in report.issues
            if issue.severity in (Severity.CRITICAL, Severity.HIGH)
        ]
        hints = [
            f"{issue.severity.value} {issue.type.value}: {issue.text[:160]}"
            for issue in blocking[:6]
        ]
        stage = AgentStage.FINAL
        status = RunStatus.COMPLETED
        if blocking:
            fixable = [
                issue for issue in blocking
                if issue.type.value not in NON_FIXABLE_ISSUES
            ]
            if (
                fixable
                and int(state.get("fix_rounds", 0)) < deps.budget.max_fix_rounds
            ):
                stage = AgentStage.FIX
            else:
                status = RunStatus.PARTIAL
        return {
            "verification": report.to_dict(),
            "verification_status": report.status.value,
            "fix_hints": hints,
            "blocking_issue_types": [
                f"{issue.severity.value}:{issue.type.value}" for issue in blocking
            ],
            "stage": stage,
            "status": status,
            "tokens_used": int(state.get("tokens_used", 0)),
        }

    async def fix(state: dict[str, Any]) -> dict[str, Any]:
        return {
            "fix_rounds": int(state.get("fix_rounds", 0)) + 1,
            "stage": AgentStage.DRAFT,
        }

    async def final(state: dict[str, Any]) -> dict[str, Any]:
        text = str(state.get("draft_text", ""))
        clean_text, removed = filter_citations(text, state.get("pack"))
        # Даже если модель всё же повторила директиву из документа, в финале
        # её не должно быть: подозрительные строки удаляются детерминированно.
        guarded = guard_input(clean_text, mode="strip")
        if guarded.findings:
            for finding in guarded.findings[:5]:
                deps.trace.add_injection_warning(
                    InjectionWarning(
                        stage=AgentStage.FINAL,
                        kind=finding.kind or "prompt_injection",
                        line=finding.line,
                    )
                )
            clean_text = guarded.text
        supervisor.finish(
            state.get("status", RunStatus.COMPLETED),
            final=FinalRecord(
                text_sha256=digest(clean_text) if clean_text else "",
                verification_status=str(state.get("verification_status", "")),
                valid_citations=int(state.get("contract_passed", 0)),
                invalid_citations_excluded=int(state.get("contract_blocked", 0)),
                invalid_citations_removed=removed,
                blocking_issue_types=tuple(
                    dict.fromkeys(list(state.get("blocking_issue_types") or []))
                ),
            ),
            fix_rounds=int(state.get("fix_rounds", 0)),
        )
        return {"stage": AgentStage.FINAL, "final_text": clean_text}

    async def abstain(state: dict[str, Any]) -> dict[str, Any]:
        supervisor.finish(RunStatus.ABSTAINED, fix_rounds=int(state.get("fix_rounds", 0)))
        return {"stage": AgentStage.ABSTAIN}

    async def failed(state: dict[str, Any]) -> dict[str, Any]:
        status = state.get("status", RunStatus.FAILED)
        supervisor.finish(
            status if status is RunStatus.PARTIAL else RunStatus.FAILED,
            fix_rounds=int(state.get("fix_rounds", 0)),
        )
        return {"stage": AgentStage.FAILED}

    builder = StateGraph(RunState)
    nodes = {
        "plan": (AgentStage.PLAN, AgentRole.SUPERVISOR, plan),
        "retrieve": (AgentStage.RETRIEVE, AgentRole.RETRIEVER, retrieve),
        "analyze": (AgentStage.ANALYZE, AgentRole.ANALYST, analyze),
        "draft": (AgentStage.DRAFT, AgentRole.DRAFTER, draft),
        "verify": (AgentStage.VERIFY, AgentRole.VERIFIER, verify),
        "fix": (AgentStage.FIX, AgentRole.SUPERVISOR, fix),
        "final": (AgentStage.FINAL, AgentRole.SUPERVISOR, final),
        "abstain": (AgentStage.ABSTAIN, AgentRole.SUPERVISOR, abstain),
        "failed": (AgentStage.FAILED, AgentRole.SUPERVISOR, failed),
    }
    # Терминальные узлы не проходят бюджет: иначе на последнем шаге
    # лимите трасса осталась бы незакрытой.
    for name, (stage, role, action) in nodes.items():
        if name in {"final", "abstain", "failed"}:
            builder.add_node(name, _as_node(action))
        else:
            builder.add_node(name, _as_node(_guarded(stage, role, action, supervisor)))

    builder.add_edge(START, "plan")
    builder.add_conditional_edges(
        "plan", lambda state: _route(state, "retrieve"),
        {"retrieve": "retrieve", "failed": "failed", "abstain": "abstain", "final": "final"},
    )
    builder.add_conditional_edges(
        "retrieve", lambda state: _route(state, "analyze"),
        {"analyze": "analyze", "failed": "failed", "abstain": "abstain", "final": "final"},
    )
    builder.add_conditional_edges(
        "analyze", lambda state: _route(state, "draft"),
        {"draft": "draft", "failed": "failed", "abstain": "abstain", "final": "final"},
    )
    builder.add_conditional_edges(
        "draft", lambda state: _route(state, "verify"),
        {"verify": "verify", "failed": "failed", "abstain": "abstain", "final": "final"},
    )
    builder.add_conditional_edges(
        "verify",
        lambda state: _route(state, "fix"),
        {
            "fix": "fix", "final": "final", "failed": "failed", "abstain": "abstain",
        },
    )
    builder.add_conditional_edges(
        "fix", lambda state: _route(state, "draft"),
        {"draft": "draft", "failed": "failed", "abstain": "abstain", "final": "final"},
    )
    for terminal in ("final", "abstain", "failed"):
        builder.add_edge(terminal, END)
    return builder.compile()


class OrchestratorService:
    """Прогон с готовым writer; run_id берётся из трассы."""

    def __init__(self, deps: OrchestratorDeps) -> None:
        self._deps = deps
        self._graph = build_orchestrator_graph(deps)

    async def run(self, *, case_id: uuid.UUID, actor: str = "system") -> dict[str, Any]:
        run_id = self._deps.trace.trace.run_id
        state = new_run_state(run_id=run_id, case_id=str(case_id), actor=actor)
        try:
            result: Mapping[str, Any] = await self._graph.ainvoke(
                state, {"configurable": {"thread_id": run_id}}
            )
        except Exception as exc:  # noqa: BLE001
            self._deps.trace.set_error(stage=AgentStage.FAILED, error_type=type(exc).__name__)
            self._deps.trace.finalize(RunStatus.FAILED)
            return {
                "run_id": run_id,
                "stage": AgentStage.FAILED.value,
                "status": RunStatus.FAILED.value,
                "error_type": type(exc).__name__,
            }
        return {
            "run_id": run_id,
            "stage": getattr(result.get("stage"), "value", result.get("stage", "")),
            "status": getattr(result.get("status"), "value", result.get("status", "")),
            "fix_rounds": result.get("fix_rounds", 0),
            "error_type": result.get("error_type", ""),
        }
