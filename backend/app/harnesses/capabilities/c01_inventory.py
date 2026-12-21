"""C01: document/evidence inventory over existing trace data."""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from typing import Any

from app.harnesses.capabilities.common import require_case_id, result, span_to_evidence_ref
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    ValidationResult,
)

_CAPABILITY_ID = "c01_inventory"
_CAPABILITY_VERSION = "0.1.0"


class C01InventoryCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Case inventory and evidence index",
            description=(
                "Builds a provenance-aware inventory from existing case trace data "
                "(evidence spans, facts, amount items). Read-only wrapper; no model call."
            ),
            deterministic_primitives=["span_index", "manifest_digest", "counting"],
            requires_model=False,
            state_fields=["document_manifest", "evidence_index"],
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
                        uncertainties=["inventory could not be built from trace storage"],
                    )
        if not isinstance(trace, dict):
            return result(
                capability_id=_CAPABILITY_ID,
                capability_version=_CAPABILITY_VERSION,
                status=CapabilityStatus.INSUFFICIENT_EVIDENCE,
                warnings=["trace_context not provided and could not be loaded"],
                uncertainties=["inventory is unavailable without trace context"],
                data={"inventory": {}},
            )

        spans = list(trace.get("evidence_spans") or [])
        facts = list(trace.get("facts") or [])
        amounts = list((trace.get("amount_ledger") or {}).get("items") or [])

        by_doc: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_manifest: dict[str, list[dict[str, Any]]] = defaultdict(list)
        evidence_refs = []
        evidence_index = []
        for idx, span in enumerate(spans):
            ref_id = f"span:{idx}"
            ref = span_to_evidence_ref(span, ref_id=ref_id)
            if ref is not None:
                evidence_refs.append(ref)
            doc_id = str(span.get("document_id") or span.get("manifest_id") or "unknown")
            by_doc[doc_id].append(span)
            manifest_id = str(span.get("manifest_id") or "")
            if manifest_id:
                by_manifest[manifest_id].append(span)
            evidence_index.append(
                {
                    "ref_id": ref_id,
                    "span_id": span.get("span_id"),
                    "evidence_span_id": span.get("evidence_span_id"),
                    "document_id": span.get("document_id"),
                    "manifest_id": span.get("manifest_id"),
                    "page_number": span.get("page_number"),
                    "char_start": span.get("char_start"),
                    "char_end": span.get("char_end"),
                    "status": span.get("status"),
                    "traceable": bool(ref and ref.is_traceable),
                }
            )

        manifest_rows: list[dict[str, Any]] = []
        for manifest_id, items in sorted(by_manifest.items()):
            pages = sorted({p for p in (it.get("page_number") for it in items) if p is not None})
            docs = sorted({str(it.get("document_id")) for it in items if it.get("document_id")})
            span_keys = sorted(
                str(it.get("evidence_span_id") or it.get("span_id") or "") for it in items
            )
            digest = hashlib.sha256("|".join(span_keys).encode("utf-8")).hexdigest()
            manifest_rows.append(
                {
                    "manifest_id": manifest_id,
                    "document_ids": docs,
                    "span_count": len(items),
                    "pages": pages,
                    "digest": digest,
                }
            )
        for doc_id, items in sorted(by_doc.items()):
            if any(doc_id in (row.get("document_ids") or []) for row in manifest_rows):
                continue
            pages = sorted({p for p in (it.get("page_number") for it in items) if p is not None})
            manifest_rows.append(
                {
                    "manifest_id": None,
                    "document_ids": [doc_id],
                    "span_count": len(items),
                    "pages": pages,
                    "digest": hashlib.sha256(doc_id.encode("utf-8")).hexdigest(),
                }
            )

        warnings = []
        uncertainties = []
        traceable = bool(trace.get("provenance", {}).get("traceable"))
        if not traceable:
            warnings.append("trace context reports no traceable evidence")
            uncertainties.append("inventory may be incomplete without traced spans/facts/amounts")
        if trace.get("amount_conflicts", {}).get("has_conflicts"):
            warnings.append("amount ledger contains conflicts")
        if trace.get("provenance", {}).get("has_untraced_amounts"):
            uncertainties.append("some amount items are not linked to evidence spans")

        status = CapabilityStatus.OK if traceable else CapabilityStatus.INSUFFICIENT_EVIDENCE
        if traceable and (warnings or uncertainties):
            status = CapabilityStatus.PARTIAL

        inventory = {
            "case_id": str(trace.get("provenance", {}).get("case_id") or payload.case_id),
            "spans_count": len(spans),
            "facts_count": len(facts),
            "amount_items_count": len(amounts),
            "documents_count": len(by_doc),
            "manifests_count": len(by_manifest),
            "traceable": traceable,
        }
        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=status,
            data={"inventory": inventory},
            evidence_refs=evidence_refs,
            warnings=warnings,
            uncertainties=uncertainties,
            state_updates={
                "document_manifest": manifest_rows,
                "evidence_index": evidence_index,
            },
            metrics={"span_refs": len(evidence_refs), "documents": len(by_doc)},
        )
