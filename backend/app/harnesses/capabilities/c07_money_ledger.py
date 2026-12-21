"""C07: monetary ledger wrapper over existing reconciled amount items."""

from __future__ import annotations

import uuid
from typing import Any

from app.harnesses.capabilities.common import require_case_id, result, span_to_evidence_ref
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    ValidationResult,
)

_CAPABILITY_ID = "c07_money_ledger"
_CAPABILITY_VERSION = "0.1.0"


def _span_lookup(trace: dict[str, Any]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for span in trace.get("evidence_spans") or []:
        for key in (span.get("evidence_span_id"), span.get("span_id"), span.get("chunk_id")):
            if key:
                lookup[str(key)] = span
    return lookup


class C07MoneyLedgerCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Money ledger and reconciliation",
            description=(
                "Wraps existing reconciled case amount items into a traceable money ledger. "
                "Amounts use minor units/currency as stored; conflicts and untraced items "
                "are surfaced explicitly."
            ),
            deterministic_primitives=[
                "decimal_minor_units",
                "ledger_reconciliation",
                "conflict_check",
            ],
            requires_model=False,
            state_fields=["money_ledger", "contradictions"],
            evidence_required=True,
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
        trace = payload.payload.get("trace_context")
        if trace is None:
            session = payload.payload.get("session")
            case_id_raw = payload.payload.get("case_uuid") or payload.case_id
            if session is not None and case_id_raw:
                try:
                    from app.services.case_trace_context import load_case_trace_context

                    case_uuid = (
                        case_id_raw
                        if isinstance(case_id_raw, uuid.UUID)
                        else uuid.UUID(str(case_id_raw))
                    )
                    trace = await load_case_trace_context(session, case_uuid)
                except Exception as exc:  # noqa: BLE001
                    return result(
                        capability_id=_CAPABILITY_ID,
                        capability_version=_CAPABILITY_VERSION,
                        status=CapabilityStatus.FAILED,
                        warnings=[f"failed to load trace context: {type(exc).__name__}: {exc}"],
                    )
        if not isinstance(trace, dict):
            return result(
                capability_id=_CAPABILITY_ID,
                capability_version=_CAPABILITY_VERSION,
                status=CapabilityStatus.INSUFFICIENT_EVIDENCE,
                warnings=["trace_context is required for money ledger"],
            )

        lookup = _span_lookup(trace)
        items = list((trace.get("amount_ledger") or {}).get("items") or [])
        ledger: list[dict[str, Any]] = []
        untraceable: list[dict[str, Any]] = []
        contradictions: list[dict[str, Any]] = []
        evidence_refs = []

        for idx, item in enumerate(items):
            span_ids = [str(x) for x in (item.get("evidence_span_ids") or []) if x]
            linked = [lookup[sid] for sid in span_ids if sid in lookup]
            primary = linked[0] if linked else None
            entry = {
                "amount_item_id": item.get("amount_item_id"),
                "amount_type": item.get("amount_type"),
                "value_minor_units": item.get("value_minor_units"),
                "currency": item.get("currency") or "RUB",
                "source_role": item.get("source_role"),
                "status": item.get("status"),
                "included_in_total_id": item.get("included_in_total_id"),
                "conflict": bool(item.get("conflict")),
                "evidence_span_ids": span_ids,
                "metadata": item.get("metadata") or {},
            }
            if primary is not None:
                ref = span_to_evidence_ref(
                    primary, ref_id=f"amount:{item.get('amount_item_id') or idx}"
                )
                if ref is not None and not ref.validate() and ref.is_traceable:
                    evidence_refs.append(ref)
                    entry["document_id"] = ref.document_id
                    if ref.page is not None:
                        entry["page"] = ref.page
                    if ref.span_start is not None and ref.span_end is not None:
                        entry["span"] = [ref.span_start, ref.span_end]
                    entry["quote"] = ref.quote or ""
                    if ref.quote_hash:
                        entry["quote_hash"] = ref.quote_hash
                    entry["evidence_refs"] = [ref.to_dict()]
            has_location = entry.get("page") is not None or entry.get("span")
            has_quote = bool(entry.get("quote") or entry.get("quote_hash"))
            if entry.get("document_id") and has_location and has_quote:
                ledger.append(entry)
            else:
                untraceable.append(entry)
            if entry.get("conflict"):
                contradictions.append(
                    {
                        "kind": "amount_conflict",
                        "amount_item_id": entry.get("amount_item_id"),
                        "amount_type": entry.get("amount_type"),
                        "status": entry.get("status"),
                        "evidence_span_ids": span_ids,
                    }
                )

        # also carry fact-level conflicts if present
        for fact in (trace.get("amount_conflicts") or {}).get("facts") or []:
            contradictions.append({"kind": "amount_fact_conflict", **fact})

        warnings = []
        uncertainties = []
        has_conflicts = bool(
            (trace.get("amount_conflicts") or {}).get("has_conflicts")
        ) or bool(contradictions)
        if has_conflicts:
            warnings.append("amount ledger has conflicts or reconciliation issues")
        if untraceable:
            warnings.append(f"{len(untraceable)} amount item(s) lack traceable provenance")
            uncertainties.append("untraceable amounts must not be used as established totals")
        if not items:
            uncertainties.append("no persisted amount items found for case")

        if not items:
            status = CapabilityStatus.INSUFFICIENT_EVIDENCE
        elif has_conflicts:
            status = CapabilityStatus.CONFLICT
        elif untraceable and not ledger:
            status = CapabilityStatus.INSUFFICIENT_EVIDENCE
        elif untraceable:
            status = CapabilityStatus.PARTIAL
        else:
            status = CapabilityStatus.OK

        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={
                "money_ledger": ledger,
                "untraceable_amounts": untraceable,
                "conflicts": contradictions,
                "by_type": (trace.get("amount_ledger") or {}).get("by_type") or {},
                "source": "case_trace_context.amount_ledger",
            },
            evidence_refs=evidence_refs,
            warnings=warnings,
            uncertainties=uncertainties,
            state_updates={
                "money_ledger": ledger,
                "contradictions": contradictions,
            },
            metrics={
                "items_total": len(items),
                "items_traceable": len(ledger),
                "items_untraceable": len(untraceable),
                "conflicts": len(contradictions),
            },
        )
