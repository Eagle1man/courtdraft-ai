"""C03: fact atoms wrapper over existing trace facts and/or deterministic extraction."""

from __future__ import annotations

import uuid
from typing import Any

from app.harnesses.capabilities.common import require_case_id, result, span_to_evidence_ref
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    EvidenceRef,
    ValidationResult,
)

_CAPABILITY_ID = "c03_fact_extraction"
_CAPABILITY_VERSION = "0.1.0"


def _span_lookup(trace: dict[str, Any]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for span in trace.get("evidence_spans") or []:
        for key in (span.get("evidence_span_id"), span.get("span_id"), span.get("chunk_id")):
            if key:
                lookup[str(key)] = span
    return lookup


class C03FactExtractionCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Fact atom extraction",
            description=(
                "Wraps existing trace facts/case evidence and deterministic extraction "
                "outputs into provenance-aware fact atoms. No hallucinated facts."
            ),
            deterministic_primitives=["span_binding", "dedupe", "provenance_check"],
            requires_model=False,
            state_fields=["fact_atoms"],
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
                warnings=["trace_context is required for fact extraction wrapper"],
                uncertainties=["no trace facts available"],
            )

        lookup = _span_lookup(trace)
        facts = list(trace.get("facts") or [])
        fact_atoms: list[dict[str, Any]] = []
        untraceable: list[dict[str, Any]] = []
        evidence_refs: list[EvidenceRef] = []

        for ref_index, fact in enumerate(facts):
            span_ids = [str(x) for x in (fact.get("evidence_span_ids") or []) if x]
            linked_spans = [lookup[sid] for sid in span_ids if sid in lookup]
            primary = linked_spans[0] if linked_spans else None
            atom: dict[str, Any] = {
                "fact_id": fact.get("fact_id"),
                "fact_type": fact.get("fact_type"),
                "status": fact.get("status"),
                "source": fact.get("source"),
                "normalized_value": fact.get("normalized_value"),
                "evidence_span_ids": span_ids,
                "assertion_type": "direct_statement",
            }
            if primary is not None:
                ref = span_to_evidence_ref(
                    primary, ref_id=f"fact:{fact.get('fact_id') or ref_index}"
                )
                if ref is not None and not ref.validate() and ref.is_traceable:
                    evidence_refs.append(ref)
                    atom["document_id"] = ref.document_id
                    if ref.page is not None:
                        atom["page"] = ref.page
                    if ref.span_start is not None and ref.span_end is not None:
                        atom["span"] = [ref.span_start, ref.span_end]
                    atom["quote"] = ref.quote or ""
                    if ref.quote_hash:
                        atom["quote_hash"] = ref.quote_hash
                    atom["evidence_refs"] = [ref.to_dict()]
            has_location = atom.get("page") is not None or atom.get("span")
            has_quote = bool(atom.get("quote") or atom.get("quote_hash"))
            if atom.get("document_id") and has_location and has_quote:
                fact_atoms.append(atom)
            else:
                atom["untraceable_reason"] = "missing_span_location_or_quote"
                untraceable.append(atom)

        warnings = []
        uncertainties = []
        if untraceable:
            warnings.append(f"{len(untraceable)} fact(s) lack traceable provenance")
            uncertainties.append("untraceable facts must not be treated as established")
        if not facts:
            uncertainties.append("no persisted trace facts found for case")

        if not facts or untraceable and not fact_atoms:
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
                "fact_atoms": fact_atoms,
                "untraceable_facts": untraceable,
                "source": "case_trace_context.facts",
            },
            evidence_refs=evidence_refs,
            warnings=warnings,
            uncertainties=uncertainties,
            state_updates={"fact_atoms": fact_atoms},
            metrics={
                "facts_total": len(facts),
                "fact_atoms_traceable": len(fact_atoms),
                "facts_untraceable": len(untraceable),
            },
        )
