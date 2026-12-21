"""M4 шаг 1: состояния и трасса запуска."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.orchestrator.state import (
    STAGE_ORDER,
    AgentBudget,
    AgentRole,
    AgentStage,
    RunStatus,
    new_run_state,
)
from app.orchestrator.trace import (
    BudgetRecord,
    CitationRecord,
    FinalRecord,
    InjectionWarning,
    RunTrace,
    RunTraceWriter,
    StageRecord,
    TokenUsage,
    digest,
    new_run_id,
)

SECRET_TEXT = "Истец просит взыскать 120 000 руб. с ответчика Иванова."


class TestState:
    def test_stage_order_is_fixed(self) -> None:
        assert STAGE_ORDER == (
            AgentStage.PLAN,
            AgentStage.RETRIEVE,
            AgentStage.ANALYZE,
            AgentStage.DRAFT,
            AgentStage.VERIFY,
            AgentStage.FINAL,
        )

    def test_new_state_starts_at_plan(self) -> None:
        state = new_run_state(run_id="agents-1", case_id="case-1")
        assert state["stage"] is AgentStage.PLAN
        assert state["status"] is RunStatus.RUNNING
        assert state["fix_rounds"] == 0
        assert "pack" not in state

    def test_budget_stops_at_limits(self) -> None:
        budget = AgentBudget(max_steps=3, max_tokens=100)
        assert budget.exceeded(steps=1, tokens=50) is False
        assert budget.exceeded(steps=3, tokens=50) is True
        assert budget.exceeded(steps=1, tokens=100) is True


def _record(index: int = 0) -> StageRecord:
    return StageRecord(
        index=index,
        stage=AgentStage.RETRIEVE,
        role=AgentRole.RETRIEVER,
        tokens=TokenUsage(prompt=40, completion=10),
        output_sha256=digest(SECRET_TEXT),
        status="ok",
    )


class TestTrace:
    def test_writer_creates_file(self, tmp_path: Path) -> None:
        run_id = new_run_id()
        writer = RunTraceWriter(
            run_id=run_id, case_id="case-1", runs_dir=tmp_path, budget=AgentBudget()
        )
        assert writer.path == tmp_path / f"{run_id}.json"
        assert writer.path.is_file()
        payload = json.loads(writer.path.read_text(encoding="utf-8"))
        assert payload["schema_version"] == 1
        assert payload["status"] == "running"

    def test_steps_accumulate_budget(self, tmp_path: Path) -> None:
        writer = RunTraceWriter(run_id="agents-1", case_id="c", runs_dir=tmp_path)
        writer.append_step(_record())
        writer.append_step(_record(1))
        assert writer.trace.budget.steps_used == 2
        assert writer.trace.budget.tokens_used == 100

    def test_finalized_trace_has_no_document_text(self, tmp_path: Path) -> None:
        writer = RunTraceWriter(run_id="agents-1", case_id="c", runs_dir=tmp_path)
        writer.append_step(_record())
        writer.add_citation(
            CitationRecord(citation="03_contract.txt, с. 2", status="exact", in_final=True)
        )
        writer.add_injection_warning(
            InjectionWarning(stage=AgentStage.RETRIEVE, kind="сброс инструкций", line=4)
        )
        writer.finalize(
            RunStatus.COMPLETED,
            final=FinalRecord(valid_citations=1, verification_status="PASS"),
            fix_rounds=1,
        )

        raw = writer.path.read_text(encoding="utf-8")
        assert SECRET_TEXT not in raw
        assert "120 000" not in raw
        payload = json.loads(raw)
        assert payload["status"] == "completed"
        assert payload["budget"]["fix_rounds_used"] == 1
        assert payload["final"]["valid_citations"] == 1
        assert len(payload["injection_warnings"]) == 1
        assert all(not path.name.endswith(".tmp") for path in tmp_path.iterdir())

    def test_error_is_closed_in_trace(self, tmp_path: Path) -> None:
        writer = RunTraceWriter(run_id="agents-1", case_id="c", runs_dir=tmp_path)
        writer.set_error(stage=AgentStage.DRAFT, error_type="LLMError")
        writer.finalize(RunStatus.FAILED)

        payload = json.loads(writer.path.read_text(encoding="utf-8"))
        assert payload["status"] == "failed"
        assert payload["errors"][0]["error_type"] == "LLMError"
        assert payload["errors"][0]["message"] == ""

    def test_traversal_run_id_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="run_id"):
            RunTrace(
                run_id="../etc/passwd",
                case_id="c",
                budget=BudgetRecord(max_steps=24, max_tokens=1000, max_fix_rounds=2),
            )

        with pytest.raises(ValueError, match="run_id"):
            RunTraceWriter(run_id="../etc/passwd", case_id="c", runs_dir=tmp_path)
