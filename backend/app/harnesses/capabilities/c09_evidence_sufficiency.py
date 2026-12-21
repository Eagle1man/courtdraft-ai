"""C09: evidence sufficiency / missing-data analysis wrapper (fail-safe)."""

from __future__ import annotations

from typing import Any

from app.harnesses.capabilities.common import require_case_id, result
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    ValidationResult,
)

_CAPABILITY_ID = "c09_evidence_sufficiency"
_CAPABILITY_VERSION = "0.1.0"


class C09EvidenceSufficiencyCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Evidence sufficiency and missing-data analysis",
            description=(
                "Builds a coverage view over available trace evidence/facts/amounts. "
                "Gaps are reported explicitly; missing data is never filled by assumptions."
            ),
            deterministic_primitives=["coverage_matrix", "gap_detection"],
            requires_model=False,
            state_fields=["coverage_matrix", "unresolved_questions"],
            evidence_required=False,
        )

    def validate_input(self, payload: CapabilityInput) -> ValidationResult:
        return require_case_id(payload)

    async def execute(
        self,
        payload: CapabilityInput,
        state: Any,
        model: Any,
        tools: Any,
    ) -> CapabilityResult:
        raw_trace = payload.payload.get("trace_context")
        trace: dict[str, Any] = raw_trace if isinstance(raw_trace, dict) else {}
        pack = payload.payload.get("pack")
        spans = list(trace.get("evidence_spans") or [])
        facts = list(trace.get("facts") or [])
        amounts = list((trace.get("amount_ledger") or {}).get("items") or [])
        gaps = list(getattr(pack, "gaps", None) or [])

        coverage = [
            {
                "element": "evidence_spans",
                "count": len(spans),
                "status": "present" if spans else "missing",
            },
            {
                "element": "facts",
                "count": len(facts),
                "status": "present" if facts else "missing",
            },
            {
                "element": "amount_items",
                "count": len(amounts),
                "status": "present" if amounts else "missing",
            },
        ]
        unresolved = []
        if not spans:
            unresolved.append(
                {"question": "no_traceable_evidence_spans", "status": "insufficient_evidence"}
            )
        if not facts:
            unresolved.append(
                {"question": "no_traceable_facts", "status": "insufficient_evidence"}
            )
        ac = trace.get("amount_conflicts") or {}
        if ac.get("has_conflicts"):
            unresolved.append({"question": "amount_conflicts_present", "status": "conflict"})
        for g in gaps[:20]:
            unresolved.append({"question": "pack_gap", "detail": str(g), "status": "missing"})

        warnings = []
        if ac.get("has_conflicts"):
            warnings.append("amount conflicts detected; sufficiency limited")
        if not trace:
            status = CapabilityStatus.INSUFFICIENT_EVIDENCE
        elif unresolved:
            status = (
                CapabilityStatus.PARTIAL
                if spans or facts
                else CapabilityStatus.INSUFFICIENT_EVIDENCE
            )
        else:
            status = CapabilityStatus.OK

        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={
                "coverage_matrix": coverage,
                "unresolved_questions": unresolved,
                "pack_gaps": gaps[:50],
            },
            warnings=warnings,
            uncertainties=[] if trace else ["trace_context not provided"],
            state_updates={"coverage_matrix": coverage, "unresolved_questions": unresolved},
            metrics={
                "spans": len(spans),
                "facts": len(facts),
                "amounts": len(amounts),
                "unresolved": len(unresolved),
            },
        )
