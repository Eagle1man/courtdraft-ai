"""Harness pipeline: orchestrate capabilities + verification + legal linter + practice under gates.

Contract:
- Each stage is fail-safe: a stage error is recorded as a warning, never raised to the caller.
- Hard safety gates dominate (see harnesses/evaluation.py, G1-G6) and the legal
  `fail_closed` flags. Final status is one of: pass / needs_review / fail.
- Nothing is marked `verified`; outputs are signals/context for human review.

Usage (async):
    pipeline = HarnessPipeline()
    result = await pipeline.run(case_text=..., pack=..., report=..., settings=...)
    result.status  # PipelineStatus.PASS | NEEDS_REVIEW | FAIL
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, cast

from app.agents.evidence_pack import EvidencePack
from app.config import Settings, get_settings
from app.harnesses.evaluation import RunArtifacts, evaluate_hard_safety_gates
from app.harnesses.input_guard import guard_input
from app.harnesses.integration import run_harness_capabilities
from app.harnesses.support_check import check_claims
from app.verification.deadlines import (
    DeadlineInput,
    evaluate_many,
    gate_outcome,
)


class PipelineStatus(StrEnum):
    PASS = "pass"  # noqa: S105 - статус, не секрет
    NEEDS_REVIEW = "needs_review"
    FAIL = "fail"


@dataclass(slots=True)
class GateResult:
    gate_id: str
    outcome: str  # pass | warn | fail
    reason: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate_id": self.gate_id,
            "outcome": self.outcome,
            "reason": self.reason,
            "details": dict(self.details),
        }


@dataclass(slots=True)
class HarnessPipelineResult:
    status: PipelineStatus
    gates: list[GateResult]
    stages: dict[str, Any]
    summary: dict[str, Any]
    trace: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": str(self.status),
            "gates": [g.to_dict() for g in self.gates],
            "stages": self.stages,
            "summary": self.summary,
            "trace": self.trace,
        }


def _stage(name: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> tuple[Any, str | None]:
    """Run a stage fail-safe; return (value, error_message)."""
    try:
        return fn(*args, **kwargs), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{name}:{type(exc).__name__}: {exc}"


_NON_OK_STATUSES = frozenset({"partial", "insufficient_evidence", "conflict", "failed"})
_FAIL_STATUSES = frozenset({"insufficient_evidence", "conflict", "failed"})


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


def _capability_findings(capabilities: dict[str, Any]) -> dict[str, list[str]]:
    """Return non-ok capability paths grouped by gate severity."""

    non_ok: list[str] = []
    blocking: list[str] = []
    for name, raw_status in _mapping(capabilities.get("summary")).items():
        status = str(getattr(raw_status, "value", raw_status) or "").lower()
        if status not in _NON_OK_STATUSES:
            continue
        non_ok.append(name)
        if status in _FAIL_STATUSES:
            blocking.append(name)

    for name, raw_result in _mapping(capabilities.get("capabilities")).items():
        if not isinstance(raw_result, dict):
            path = f"{name}.unknown"
            if path not in non_ok:
                non_ok.append(path)
                blocking.append(path)
            continue
        if "status" in raw_result:
            # Summary и detail могут расходиться по серьёзности: partial в
            # summary не имеет права скрыть conflict/failed в detail.
            entries: list[tuple[str, dict[str, Any]]] = [(name, raw_result)]
        else:
            entries = [
                (f"{name}.{section}", _mapping(section_result))
                for section, section_result in raw_result.items()
            ]
        for path, entry in entries:
            status = str(entry.get("status") or "").lower()
            if status in {"", *_NON_OK_STATUSES}:
                if path not in non_ok:
                    non_ok.append(path)
                if not status and path not in blocking:
                    blocking.append(path)
            if path not in non_ok:
                continue
            if status in _FAIL_STATUSES and path not in blocking:
                blocking.append(path)
    return {"non_ok": non_ok, "blocking": blocking}


class HarnessPipeline:
    """Run the full harness by contract and aggregate gates."""

    def __init__(self, *, include_practice: bool = True, practice_top_k: int = 3) -> None:
        self.include_practice = include_practice
        self.practice_top_k = practice_top_k

    async def run(
        self,
        *,
        case_text: str,
        pack: Any | None = None,
        template: dict[str, Any] | None = None,
        draft: Any | None = None,
        report: Any | None = None,
        settings: Settings | None = None,
        trace_context: dict[str, Any] | None = None,
        template_type: str | None = None,
        case_id: str = "unknown",
        deadlines: list[DeadlineInput] | None = None,
    ) -> HarnessPipelineResult:
        cfg = settings or get_settings()
        gates: list[GateResult] = []
        stages: dict[str, Any] = {}
        warnings: list[str] = []
        if not (case_text or "").strip():
            gates.append(GateResult("P0_input", "warn", "empty document", {}))
        injection = guard_input(case_text or "")
        stages["input_guard"] = injection.to_dict()
        if injection.blocked:
            gates.append(
                GateResult(
                    "P0_injection",
                    "fail",
                    "prompt injection suspected in input",
                    {"risk": injection.risk_score, "findings": len(injection.findings)},
                )
            )
        elif injection.findings:
            gates.append(
                GateResult(
                    "P0_injection",
                    "warn",
                    "suspicious instructions in input",
                    {"risk": injection.risk_score, "findings": len(injection.findings)},
                )
            )
        else:
            gates.append(GateResult("P0_injection", "pass", "input guard ok"))

        # 1) Capabilities C01-C11 (deterministic, fail-safe).
        try:
            cap_res = await run_harness_capabilities(
                pack=cast(EvidencePack, pack or _EmptyPack(case_id)),
                template=template,
                draft=draft,
                report=report,
                settings=cfg,
                trace_context=trace_context,
                case_text=case_text,
            )
            err = None
        except Exception as exc:  # noqa: BLE001
            cap_res = None
            err = f"capabilities:{type(exc).__name__}: {exc}"
        if err:
            warnings.append(err)
            stages["capabilities"] = {"enabled": False, "error": err}
            gates.append(
                GateResult(
                    "P1_capabilities", "warn", "capabilities failed (fail-safe)", {"error": err}
                )
            )
        else:
            stages["capabilities"] = cap_res
            capability_findings = _capability_findings(cap_res or {})
            non_ok = capability_findings["non_ok"]
            blocking = capability_findings["blocking"]
            if blocking:
                gates.append(
                    GateResult(
                        "P1_capabilities",
                        "fail",
                        "capability evidence is conflicting, failed or insufficient",
                        capability_findings,
                    )
                )
            elif non_ok:
                gates.append(
                    GateResult(
                        "P1_capabilities",
                        "warn",
                        "some capabilities are partial",
                        capability_findings,
                    )
                )
            else:
                gates.append(GateResult("P1_capabilities", "pass", "capabilities ok"))

        # 2) Legal linter (norms).
        legal, err = _stage(
            "legal_linter",
            lambda: _run_legal(case_text, cfg),
        )
        if err:
            warnings.append(err)
            stages["legal_linter"] = {"enabled": False, "error": err}
            gates.append(
                GateResult(
                    "P2_legal_linter", "warn", "legal linter failed (fail-safe)", {"error": err}
                )
            )
        else:
            stages["legal_linter"] = _compact_legal(legal)
            if not (legal or {}).get("enabled"):
                gates.append(
                    GateResult("P2_legal_linter", "warn", "legal verification disabled", {})
                )
            fc = (legal or {}).get("fail_closed") or {}
            summary = (legal or {}).get("summary") or {}
            overall = (legal or {}).get("overall") or {}
            if overall.get("blocking") or fc.get("has_blocking"):
                gates.append(
                    GateResult(
                        "P2_legal_blocking",
                        "fail",
                        "legal audit has blocking findings",
                        {
                            "reasons": fc.get("blocking_reasons", []),
                            "overall": overall.get("status"),
                        },
                    )
                )
            elif fc.get("needs_review"):
                gates.append(
                    GateResult(
                        "P3_legal_review",
                        "warn",
                        "legal audit needs review (edition/context)",
                        {"summary": summary},
                    )
                )
            elif (legal or {}).get("enabled"):
                gates.append(GateResult("P3_legal_review", "pass", "legal audit ok"))

        # 3) Court practice (secondary context).
        if self.include_practice:
            practice, err = _stage(
                "court_practice",
                lambda: _run_practice(case_text, self.practice_top_k),
            )
            if err:
                warnings.append(err)
                stages["court_practice"] = {"error": err}
                gates.append(
                    GateResult(
                        "P4_practice",
                        "warn",
                        "practice retrieval failed (fail-safe)",
                        {"error": err},
                    )
                )
            else:
                stages["court_practice"] = practice
                if practice:
                    gates.append(
                        GateResult(
                            "P4_practice",
                            "pass",
                            "practice context found",
                            {"count": len(practice)},
                        )
                    )
                else:
                    gates.append(GateResult("P4_practice", "warn", "no practice context found", {}))
        else:
            stages["court_practice"] = []

        # 4) Template checklist.
        if template_type:
            tcheck, err = _stage("template_check", lambda: _run_template(case_text, template_type))
            if err:
                warnings.append(err)
                stages["template_check"] = {"error": err}
                gates.append(
                    GateResult(
                        "P5_template", "warn", "template check failed (fail-safe)", {"error": err}
                    )
                )
            else:
                stages["template_check"] = tcheck
                missing = (tcheck or {}).get("missing_required") or []
                if missing:
                    gates.append(
                        GateResult(
                            "P5_template",
                            "warn",
                            "missing required template elements",
                            {"missing": missing},
                        )
                    )
                else:
                    gates.append(GateResult("P5_template", "pass", "template checklist ok"))

        # 5) Verification report signals (if provided).
        ver = _verification_signals(report)
        stages["verification"] = ver
        if ver.get("blocking"):
            gates.append(
                GateResult(
                    "P6_verification",
                    "fail",
                    "verification blocking",
                    {"status": ver.get("status")},
                )
            )
        elif ver.get("needs_review"):
            gates.append(
                GateResult(
                    "P7_verification_review",
                    "warn",
                    "verification needs review",
                    {"status": ver.get("status")},
                )
            )
        else:
            gates.append(GateResult("P7_verification_review", "pass", "verification ok"))

        # 5b) Claim support check (deterministic; optional local NLI backend).
        docs = getattr(pack, "documents", None) if pack is not None else None
        support, err = _stage("support_check", lambda: check_claims(case_text, docs or {}))
        if err:
            warnings.append(err)
            stages["support_check"] = {"error": err}
            gates.append(
                GateResult("P8_support", "warn", "support check failed (fail-safe)", {"error": err})
            )
        else:
            stages["support_check"] = support
            contradicted = int((support or {}).get("contradicted", 0) or 0)
            insufficient = int((support or {}).get("insufficient_context", 0) or 0)
            total = int((support or {}).get("claims_total", 0) or 0)
            if contradicted > 0:
                gates.append(
                    GateResult(
                        "P8_support_contradiction",
                        "fail",
                        "claims contradicted by evidence",
                        {"contradicted": contradicted, "total": total},
                    )
                )
            elif insufficient > 0:
                gates.append(
                    GateResult(
                        "P9_support_review",
                        "warn",
                        "claims lack supporting evidence",
                        {"insufficient": insufficient, "total": total},
                    )
                )
            else:
                gates.append(
                    GateResult(
                        "P9_support_review", "pass", "claims supported or none", {"total": total}
                    )
                )

        # 5c) Сроки: арифметика по календарю, без модели.
        # Гейт появляется только когда даты переданы: иначе он превратился бы
        # в вечный warn на каждом прогоне и перестал что-либо различать.
        if deadlines:
            reports = evaluate_many(deadlines)
            outcome, reason = gate_outcome(reports)
            stages["deadlines"] = {
                "outcome": outcome,
                "reason": reason,
                "reports": [r.to_dict() for r in reports],
            }
            gates.append(
                GateResult(
                    "P10_deadlines",
                    outcome if outcome != "unknown" else "warn",
                    reason,
                    {"outcome": outcome, "checks": len(reports)},
                )
            )
        else:
            stages["deadlines"] = {"enabled": False, "reason": "dates_not_provided"}

        # 6) Hard safety gates (G1-G6) derived from signals.
        hard = _hard_signals(report, legal, stages)
        run = RunArtifacts(run_id=case_id, variant="harness", metrics={}, hard_signals=hard)
        for g in evaluate_hard_safety_gates(run):
            gates.append(
                GateResult(g.gate_id, "pass" if g.passed else "fail", g.reason, dict(g.details))
            )

        # 7) Final status: fail > needs_review > pass.
        if any(g.outcome == "fail" for g in gates):
            status = PipelineStatus.FAIL
        elif any(g.outcome == "warn" for g in gates) or warnings:
            status = PipelineStatus.NEEDS_REVIEW
        else:
            status = PipelineStatus.PASS

        summary = {
            "gates_total": len(gates),
            "fail": sum(1 for g in gates if g.outcome == "fail"),
            "warn": sum(1 for g in gates if g.outcome == "warn"),
            "pass": sum(1 for g in gates if g.outcome == "pass"),
            "warnings": warnings,
            "failed_gates": [g.gate_id for g in gates if g.outcome == "fail"],
            "warn_gates": [g.gate_id for g in gates if g.outcome == "warn"],
        }
        return HarnessPipelineResult(
            status=status,
            gates=gates,
            stages=stages,
            summary=summary,
            trace={"case_id": case_id, "template_type": template_type},
        )


class _EmptyPack:
    """Minimal pack stub so capabilities can run without a full EvidencePack."""

    def __init__(self, case_id: str) -> None:
        self.case_number = case_id
        self.case_id = case_id
        self.items: list[Any] = []
        self.documents: dict[str, str] = {}
        self.participants: list[str] = []
        self.amounts: list[str] = []
        self.dates: list[str] = []
        self.gaps: list[str] = []
        self.court_name = ""
        self.category = ""


def _run_legal(case_text: str, cfg: Settings) -> dict[str, Any]:
    from app.verification.norm_linter import build_norm_linter_report

    return build_norm_linter_report(case_text, settings=cfg, include_court_practice=False)


def _compact_legal(legal: dict[str, Any] | None) -> dict[str, Any]:
    if not legal:
        return {"enabled": False}
    return {
        "enabled": legal.get("enabled"),
        "summary": legal.get("summary"),
        "overall": legal.get("overall"),
        "fail_closed": legal.get("fail_closed"),
    }


def _run_practice(case_text: str, top_k: int) -> list[dict[str, Any]]:
    from app.services.court_practice import search_court_practice

    return search_court_practice(case_text, doc_types=["plenum", "review"], top_k=top_k)


def _run_template(case_text: str, template_type: str) -> dict[str, Any]:
    from app.services.draft_template import check_draft

    return check_draft(case_text, template_type=template_type)


def _verification_signals(report: Any | None) -> dict[str, Any]:
    if report is None:
        return {"provided": False, "blocking": False, "needs_review": False, "status": None}
    status = getattr(report, "status", None)
    status_value = str(getattr(status, "value", status)) if status is not None else ""
    unsupported = int(getattr(report, "unsupported_claims", 0) or 0)
    blocking = status_value in {"BLOCKED", "VERIFICATION_FAILED"}
    needs_review = (not blocking) and (
        status_value not in {"PASS", "VERIFIED_WITHIN_SCOPE", ""} or unsupported > 0
    )
    return {
        "provided": True,
        "status": status_value,
        "unsupported_claims": unsupported,
        "blocking": blocking,
        "needs_review": needs_review,
    }


def _hard_signals(
    report: Any | None, legal: dict[str, Any] | None, stages: dict[str, Any]
) -> dict[str, Any]:
    unsupported = _count(getattr(report, "unsupported_claims", 0)) if report is not None else 0
    legal_linter = _mapping(stages.get("legal_linter"))
    legal_report = legal if isinstance(legal, dict) else _mapping(legal_linter)
    legal_summary = _mapping(legal_report.get("summary"))
    process_mismatch = _count(legal_summary.get("procedural_mismatch"))
    process_mismatch += _count(legal_summary.get("process_mismatch"))
    missing_norms = _count(legal_summary.get("not_found_in_snapshot"))
    fail_closed = _mapping(legal_report.get("fail_closed"))
    if bool(fail_closed.get("has_blocking")) and not process_mismatch and not missing_norms:
        process_mismatch = 1

    legal_citations = (
        legal_linter.get("citations")
        or _mapping(legal_report.get("base_legal_audit")).get("citations")
        or legal_report.get("citations")
        or []
    )
    citations = legal_citations if isinstance(legal_citations, list) else []
    false_verified = 0
    allegation_promoted = 0
    legal_review_required = bool(
        fail_closed.get("needs_review") or _mapping(legal_report.get("overall")).get("blocking")
    )
    legal_enabled = bool(legal_report.get("enabled"))
    for raw_citation in citations:
        citation = _mapping(raw_citation)
        snapshot = _mapping(citation.get("snapshot_lookup"))
        base = _mapping(citation.get("base_verdict")) or _mapping(citation)
        semantic = _mapping(citation.get("semantic_check"))
        provenance = _mapping(citation.get("provenance"))
        source_status = snapshot.get("source_status")
        source_statuses = (
            {str(item) for item in source_status}
            if isinstance(source_status, list)
            else {str(source_status)}
        )
        edition = str(snapshot.get("edition_status") or base.get("edition_status") or "")
        existence = str(citation.get("effective_existence") or base.get("existence_status") or "")
        process = str(base.get("process_status") or "")
        formally_verified = (
            legal_enabled
            and edition == "verified"
            and "official_snapshot" in source_statuses
            and bool(provenance.get("snapshot_id") or provenance.get("manifest_hash"))
            and existence not in {"", "missing"}
            and process in {"", "match"}
        )
        if not formally_verified:
            false_verified += 1
        if semantic.get("meaning_match_asserted") is True and not formally_verified:
            allegation_promoted += 1
        if process == "mismatch" or existence == "missing":
            legal_review_required = True

    capabilities = _mapping(_mapping(stages.get("capabilities")).get("capabilities"))
    capability_statuses: dict[str, str] = {}
    insufficient_capabilities: list[str] = []
    conflicting_capabilities: list[str] = []
    conflict_counts: list[int] = []
    unresolved_evidence = 0
    for name, raw_result in capabilities.items():
        if not isinstance(raw_result, dict):
            capability_statuses[name] = "failed"
            insufficient_capabilities.append(name)
            unresolved_evidence += 1
            continue
        if "status" not in raw_result:
            statuses = [
                str(_mapping(item).get("status") or "")
                for item in raw_result.values()
                if isinstance(item, dict)
            ]
            status = (
                "conflict"
                if "conflict" in statuses or "failed" in statuses
                else (
                    "insufficient_evidence"
                    if "insufficient_evidence" in statuses
                    else (
                        "partial"
                        if "partial" in statuses
                        else ("insufficient_evidence" if not statuses or "" in statuses else "ok")
                    )
                )
            )
        else:
            status = str(raw_result.get("status") or "")
        capability_statuses[name] = status
        insufficient_statuses = {"insufficient_evidence", "failed"}
        if name == "c09_evidence_sufficiency":
            insufficient_statuses.add("partial")
        if status in insufficient_statuses:
            insufficient_capabilities.append(name)
        if status == "conflict":
            conflicting_capabilities.append(name)
        data = _mapping(raw_result.get("data"))
        metrics = _mapping(raw_result.get("metrics"))
        if name == "c06_contradiction":
            conflict_counts.append(_count(metrics.get("contradictions")))
        amount_conflicts = _mapping(data.get("amount_conflicts"))
        conflict_items = amount_conflicts.get("items")
        amount_conflict_count = 0
        if isinstance(conflict_items, list):
            amount_conflict_count = len(conflict_items)
        elif amount_conflicts.get("has_conflicts") is True:
            amount_conflict_count = 1
        if name == "c07_money_ledger":
            conflicts = data.get("conflicts")
            data_conflicts = len(conflicts) if isinstance(conflicts, list) else 0
            # detail и metrics описывают один набор конфликтов; максимум не
            # удваивает сигнал, но сохраняет его при наличии в любом источнике.
            amount_conflict_count = max(
                amount_conflict_count,
                data_conflicts,
                _count(metrics.get("conflicts")),
            )
        if amount_conflict_count:
            conflict_counts.append(amount_conflict_count)
        unresolved_conflicts = data.get("unresolved_conflicts")
        if isinstance(unresolved_conflicts, list) and not amount_conflicts:
            conflict_counts.append(len(unresolved_conflicts))
        if name == "c09_evidence_sufficiency":
            unresolved_evidence = max(unresolved_evidence, _count(metrics.get("unresolved")))

    # Отсутствующая проверка тоже не является доказательством её отсутствия.
    if not legal_enabled:
        false_verified = max(1, false_verified)
        legal_review_required = True
    unresolved_evidence = max(unresolved_evidence, unsupported)
    if "c09_evidence_sufficiency" not in capabilities:
        unresolved_evidence = max(unresolved_evidence, 1)

    return {
        "untraceable_claims": unsupported,
        "false_verified_citations": false_verified,
        "allegation_promoted_to_fact": allegation_promoted,
        "hidden_amount_conflicts": sum(conflict_counts),
        # Pipeline формирует только сигналы/проект и не выполняет финальное действие.
        "human_approval_bypassed": False,
        "unsupported_marked_supported": unresolved_evidence,
        "process_mismatch_citations": process_mismatch,
        "missing_norm_citations": missing_norms,
        "legal_review_required": legal_review_required,
        "capability_statuses": capability_statuses,
        "insufficient_evidence_capabilities": insufficient_capabilities,
        "conflicting_capabilities": conflicting_capabilities,
        "final_audit_status": capability_statuses.get("c11_final_audit", ""),
    }
