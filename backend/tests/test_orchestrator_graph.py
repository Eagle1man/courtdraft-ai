"""M4 шаг 3: граф, fix-цикл, бюджет и STOP от Answer Contract."""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from typing import Any

from app.agents.draft_agent import DraftResult
from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.answer_contract.validation import preflight
from app.orchestrator.graph import OrchestratorDeps, OrchestratorService
from app.orchestrator.state import AgentBudget
from app.orchestrator.tools import CorpusHit
from app.orchestrator.trace import RunTraceWriter
from app.verification.engine import (
    Issue,
    IssueType,
    Severity,
    VerificationReport,
    VerificationStatus,
)

CASE_ID = uuid.UUID("12345678-1234-5678-1234-567812345678")
TEXT = "Истец просит взыскать 120 000 руб. по договору."


def _pack(*, grounded: bool = True) -> EvidencePack:
    item_text = TEXT if grounded else "Истец просит взыскать 999 000 руб."
    return EvidencePack(
        case_number="2-1/2026",
        court_name="Районный суд",
        documents={"claim.txt": TEXT},
        items=[
            EvidenceItem(
                category="claims",
                text=item_text,
                source_document="claim.txt",
                source_type="claim",
                page=1,
            )
        ],
        filing_date=date(2025, 3, 1),
    )


def _deps(
    tmp_path: Path,
    *,
    budget: AgentBudget | None = None,
    grounded: bool = True,
    issues: list[list[Issue]] | None = None,
    fail_pack: bool = False,
    empty_pack: bool = False,
) -> tuple[OrchestratorDeps, dict[str, int]]:
    effective_budget = budget or AgentBudget()
    trace = RunTraceWriter(
        run_id="agents-test", case_id=str(CASE_ID), runs_dir=tmp_path,
        budget=effective_budget,
    )
    calls = {"draft": 0, "verify": 0, "retrieve": 0}
    scenarios = issues or [[]]

    async def pack_fn(case_id: uuid.UUID) -> EvidencePack:
        if fail_pack:
            raise RuntimeError("секретное содержимое дела")
        if empty_pack:
            return EvidencePack(case_number="2-1/2026", court_name="Районный суд")
        return _pack(grounded=grounded)

    def template_fn() -> dict[str, Any]:
        return {"sections": []}

    async def retrieve_fn(query: str, filters: Any) -> list[CorpusHit]:
        calls["retrieve"] += 1
        return [
            CorpusHit(
                chunk_id="ГК РФ:art309:000",
                document_id="ГК РФ",
                filename="Статья 309. Общие положения",
                text="Обязательства должны исполняться.",
            )
        ]

    async def draft_fn(
        pack: EvidencePack,
        template: dict[str, Any],
        fix_hints: list[str],
        analysis: str,
    ) -> DraftResult:
        calls["draft"] += 1
        return DraftResult(case_number=pack.case_number, text_override="Проект решения")

    def verify_fn(draft: DraftResult, pack: EvidencePack) -> VerificationReport:
        index = min(calls["verify"], len(scenarios) - 1)
        calls["verify"] += 1
        status = (
            VerificationStatus.PASS if not scenarios[index]
            else VerificationStatus.REVIEW_REQUIRED
        )
        return VerificationReport(issues=list(scenarios[index]), status=status)

    deps = OrchestratorDeps(
        pack_fn=pack_fn,
        template_fn=template_fn,
        preflight_fn=lambda pack: preflight(pack, case_id=str(CASE_ID)),
        retrieve_fn=retrieve_fn,
        draft_fn=draft_fn,
        verify_fn=verify_fn,
        trace=trace,
        budget=effective_budget,
    )
    return deps, calls


def _critical() -> Issue:
    return Issue(
        type=IssueType.UNSUPPORTED_CLAIM,
        severity=Severity.CRITICAL,
        text="сумма не подтверждена материалом",
        reason="нет цитаты",
        section="motivating",
    )


class TestGraph:
    async def test_happy_path(self, tmp_path: Path) -> None:
        deps, calls = _deps(tmp_path)
        result = await OrchestratorService(deps).run(case_id=CASE_ID)
        assert result["stage"] == "final"
        assert result["status"] == "completed"
        assert calls["retrieve"] == 1 and calls["draft"] == 1
        assert deps.trace.trace.status.value == "completed"
        assert len(deps.trace.trace.stages) >= 5
        assert deps.trace.trace.final is not None
        assert deps.trace.trace.final.valid_citations >= 1

    async def test_missing_grounding_does_not_stop_draft(self, tmp_path: Path) -> None:
        """Нет grounded-суммы/даты — это пробел раздела, а не STOP всего проекта."""
        deps, calls = _deps(tmp_path, grounded=False)
        result = await OrchestratorService(deps).run(case_id=CASE_ID)
        assert result["status"] == "completed"
        assert calls["draft"] == 1
        assert calls["retrieve"] == 1
        assert deps.trace.trace.status.value == "completed"

    async def test_empty_case_stops_before_draft(self, tmp_path: Path) -> None:
        """Полностью пустое дело блокирует генерацию с конкретной причиной."""
        deps, calls = _deps(tmp_path, empty_pack=True)
        result = await OrchestratorService(deps).run(case_id=CASE_ID)
        assert result["stage"] == "abstain"
        assert result["status"] == "abstained"
        assert calls["draft"] == 0
        assert calls["retrieve"] == 0
        assert deps.trace.trace.status.value == "abstained"
        assert deps.trace.trace.errors[0].error_type == "DraftGenerationBlocked"

    async def test_fix_loop_runs_once(self, tmp_path: Path) -> None:
        deps, calls = _deps(tmp_path, issues=[[_critical()], []])
        result = await OrchestratorService(deps).run(case_id=CASE_ID)
        assert result["status"] == "completed"
        assert result["fix_rounds"] == 1
        assert calls["draft"] == 2
        assert deps.trace.trace.budget.fix_rounds_used == 1

    async def test_fix_cap_ends_partial(self, tmp_path: Path) -> None:
        deps, calls = _deps(tmp_path, issues=[[_critical()]])
        result = await OrchestratorService(deps).run(case_id=CASE_ID)
        assert result["status"] == "partial"
        assert result["fix_rounds"] == 2
        assert calls["draft"] == 3
        assert deps.trace.trace.final is not None
        assert deps.trace.trace.final.verification_status == "REVIEW_REQUIRED"
        assert "CRITICAL:UNSUPPORTED_CLAIM" in (
            deps.trace.trace.final.blocking_issue_types
        )

    async def test_non_fixable_issue_skips_retry(self, tmp_path: Path) -> None:
        issue = Issue(
            type=IssueType.CLAIM_AMOUNT_UNPARSED,
            severity=Severity.HIGH,
            text="сумма не раскрыта в материалах",
            reason="нет паспорта требования",
        )
        deps, calls = _deps(tmp_path, issues=[[issue]])
        result = await OrchestratorService(deps).run(case_id=CASE_ID)
        assert result["status"] == "partial"
        assert result["fix_rounds"] == 0
        assert calls["draft"] == 1
        assert "HIGH:CLAIM_AMOUNT_UNPARSED" in (
            deps.trace.trace.final.blocking_issue_types
            if deps.trace.trace.final else ()
        )

    async def test_step_budget_stops_before_draft(self, tmp_path: Path) -> None:
        budget = AgentBudget(max_steps=2, max_tokens=1000, max_fix_rounds=2)
        deps, calls = _deps(tmp_path, budget=budget)
        result = await OrchestratorService(deps).run(case_id=CASE_ID)
        assert result["status"] == "partial"
        assert result["error_type"] == "budget_max_steps"
        assert calls["draft"] == 0
        assert deps.trace.trace.status.value == "partial"

    async def test_exception_closes_trace(self, tmp_path: Path) -> None:
        deps, calls = _deps(tmp_path, fail_pack=True)
        result = await OrchestratorService(deps).run(case_id=CASE_ID)
        assert result["status"] == "failed"
        assert result["error_type"] == "RuntimeError"
        assert deps.trace.trace.status.value == "failed"
        assert calls["draft"] == 0
