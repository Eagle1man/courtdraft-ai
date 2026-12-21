"""C06: contradiction detection/reconciliation wrapper (deterministic, fail-safe)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from app.harnesses.capabilities.common import require_case_id, result
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    ValidationResult,
)

_CAPABILITY_ID = "c06_contradiction"
_CAPABILITY_VERSION = "0.1.0"


class C06ContradictionCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Contradiction detection and reconciliation",
            description=(
                "Detects incompatible fact/amount signals from available trace data. "
                "Does not pick a 'true' version without evidence; "
                "unresolved conflicts are preserved."
            ),
            deterministic_primitives=[
                "value_comparison",
                "conflict_flagging",
                "status_classification",
            ],
            requires_model=False,
            state_fields=["contradictions"],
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
        contradictions: list[dict[str, Any]] = []
        warnings: list[str] = []
        uncertainties: list[str] = []

        ac = trace.get("amount_conflicts") or {}
        for item in (ac.get("items") or []):
            contradictions.append(
                {
                    "contradiction_id": (
                        f"amt:{item.get('amount_item_id') or len(contradictions) + 1}"
                    ),
                    "type": "direct_conflict",
                    "scope": "amount",
                    "status": "unresolved",
                    "details": {
                        "amount_item_id": item.get("amount_item_id"),
                        "amount_type": item.get("amount_type"),
                        "value_minor_units": item.get("value_minor_units"),
                    },
                }
            )
        for f in (ac.get("facts") or []):
            contradictions.append(
                {
                    "contradiction_id": f"amtfact:{f.get('fact_id') or len(contradictions)+1}",
                    "type": "direct_conflict",
                    "scope": "amount_fact",
                    "status": "unresolved",
                    "details": {"fact_id": f.get("fact_id"), "fact_type": f.get("fact_type")},
                }
            )

        # Simple heuristic: same fact_type with different normalized values -> potential conflict
        by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for f in (trace.get("facts") or []):
            by_type[str(f.get("fact_type") or "unknown")].append(f)
        for ftype, items in by_type.items():
            values: dict[str, list[Any]] = {}
            for it in items:
                v = repr(it.get("normalized_value"))
                values.setdefault(v, []).append(it.get("fact_id"))
            if len(values) > 1:
                contradictions.append(
                    {
                        "contradiction_id": f"facttype:{ftype}",
                        "type": "insufficient_evidence",
                        "scope": "fact_type",
                        "status": "needs_review",
                        "details": {"fact_type": ftype, "distinct_values": len(values)},
                    }
                )
                uncertainties.append(
                    f"multiple distinct values for fact_type={ftype}; "
                    "semantic reconciliation not performed"
                )

        if not trace:
            uncertainties.append("trace_context not provided")
            status = CapabilityStatus.INSUFFICIENT_EVIDENCE
        elif contradictions:
            status = CapabilityStatus.CONFLICT
        else:
            status = CapabilityStatus.OK

        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={"contradictions": contradictions},
            warnings=warnings,
            uncertainties=uncertainties,
            state_updates={"contradictions": contradictions},
            metrics={"contradictions": len(contradictions)},
        )
