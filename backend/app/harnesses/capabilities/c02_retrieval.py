"""C02: section-scoped retrieval over trace spans/facts (BM25 + optional local dense)."""

from __future__ import annotations

from typing import Any

from app.harnesses.capabilities.common import (
    invalid_validation,
    require_case_id,
    result,
    span_to_evidence_ref,
)
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    ValidationResult,
)

_CAPABILITY_ID = "c02_retrieval"
_CAPABILITY_VERSION = "0.1.0"


class C02RetrievalCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Section-scoped evidence retrieval",
            description=(
                "Selects relevant evidence spans/facts/amount items for a section from the "
                "full trace context using existing BM25/RRF retrieval. Disk/index-backed "
                "embeddings are used only when a local provider is available."
            ),
            deterministic_primitives=["bm25", "rrf_fusion", "shortlist_budget"],
            requires_model=False,
            state_fields=[],
            evidence_required=False,
        )

    def validate_input(self, payload: CapabilityInput) -> ValidationResult:
        v = require_case_id(payload)
        if not v.ok:
            return v
        if not str(payload.payload.get("section_key") or "").strip():
            return invalid_validation("section_key is required")
        return v

    async def execute(
        self,
        payload: CapabilityInput,
        state: Any,
        model: Any,
        tools: Any,
    ) -> CapabilityResult:
        from app.services.section_retrieval import (
            retrieve_section_trace,
            retrieve_section_trace_async,
        )

        p = payload.payload
        trace_context = p.get("trace_context")
        if not isinstance(trace_context, dict):
            return result(
                capability_id=_CAPABILITY_ID,
                capability_version=_CAPABILITY_VERSION,
                status=CapabilityStatus.INSUFFICIENT_EVIDENCE,
                warnings=["trace_context is required for retrieval"],
                uncertainties=["no trace context available for evidence shortlist"],
            )

        section_key = str(p.get("section_key") or "")
        pack = p.get("pack")
        section = p.get("section")
        span_limit = int(p.get("span_limit") or 12)
        fact_limit = int(p.get("fact_limit") or 10)
        amount_limit = int(p.get("amount_limit") or 12)
        use_dense = bool(p.get("use_dense", True))

        try:
            if use_dense:
                retrieved = await retrieve_section_trace_async(
                    section_key,
                    pack,
                    trace_context,
                    section=section,
                    span_limit=span_limit,
                    fact_limit=fact_limit,
                    amount_limit=amount_limit,
                    use_dense=True,
                )
            else:
                retrieved = retrieve_section_trace(
                    section_key,
                    pack,
                    trace_context,
                    section=section,
                    span_limit=span_limit,
                    fact_limit=fact_limit,
                    amount_limit=amount_limit,
                )
        except Exception as exc:  # noqa: BLE001
            return result(
                capability_id=_CAPABILITY_ID,
                capability_version=_CAPABILITY_VERSION,
                status=CapabilityStatus.FAILED,
                warnings=[f"retrieval failed: {type(exc).__name__}: {exc}"],
            )

        selected_spans = list(retrieved.get("evidence_spans") or [])
        evidence_refs = []
        for idx, span in enumerate(selected_spans):
            ref = span_to_evidence_ref(span, ref_id=f"retrieved:{section_key}:{idx}")
            if ref is not None:
                ref.metadata["section_key"] = section_key
                ref.metadata["retrieval_rank"] = idx
                evidence_refs.append(ref)

        warnings = []
        uncertainties = []
        retrieval_meta = retrieved.get("retrieval") or {}
        if not selected_spans:
            warnings.append("retrieval returned no evidence spans")
            uncertainties.append("section generation must not assert ungrounded facts")
            status = CapabilityStatus.INSUFFICIENT_EVIDENCE
        elif retrieval_meta.get("dense", {}).get("method") == "unavailable":
            uncertainties.append("dense retrieval unavailable; BM25 shortlist only")
            status = CapabilityStatus.PARTIAL
        else:
            status = CapabilityStatus.OK

        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={
                "section_key": section_key,
                "query": retrieved.get("query"),
                "evidence_spans": selected_spans,
                "facts": list(retrieved.get("facts") or []),
                "amount_items": list(retrieved.get("amount_items") or []),
                "retrieval": retrieval_meta,
            },
            evidence_refs=evidence_refs,
            warnings=warnings,
            uncertainties=uncertainties,
            metrics={
                "selected_spans": len(selected_spans),
                "selected_facts": len(retrieved.get("facts") or []),
                "selected_amounts": len(retrieved.get("amount_items") or []),
            },
        )
