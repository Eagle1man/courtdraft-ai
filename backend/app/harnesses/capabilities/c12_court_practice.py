"""C12: court-practice retrieval (plenum rulings, reviews) with document-level provenance.

Wraps the local knowledge-base corpus (`services/court_practice.py`) as a harness
capability. Output passages are `secondary` context, not verified law.
"""

from __future__ import annotations

import hashlib
from typing import Any

from app.harnesses.capabilities.common import (
    invalid_validation,
    require_case_id,
    result,
)
from app.harnesses.contracts import (
    CapabilityDescription,
    CapabilityInput,
    CapabilityResult,
    CapabilityStatus,
    EvidenceRef,
    ValidationResult,
)

_CAPABILITY_ID = "c12_court_practice"
_CAPABILITY_VERSION = "0.1.0"


class C12CourtPracticeCapability:
    capability_id = _CAPABILITY_ID
    version = _CAPABILITY_VERSION

    def describe(self) -> CapabilityDescription:
        return CapabilityDescription(
            capability_id=_CAPABILITY_ID,
            version=_CAPABILITY_VERSION,
            title="Court-practice retrieval (plenum/reviews)",
            description=(
                "Retrieves relevant plenum/review passages from the local knowledge-base "
                "corpus with document-level provenance (doc id, sha256, score)."
            ),
            deterministic_primitives=["bm25", "russian_stemmer", "synonym_expansion"],
            requires_model=False,
            state_fields=[],
            evidence_required=False,
        )

    def validate_input(self, payload: CapabilityInput) -> ValidationResult:
        v = require_case_id(payload)
        if not v.ok:
            return v
        p = payload.payload
        if not str(p.get("query") or p.get("text") or p.get("case_text") or "").strip():
            return invalid_validation("query/text is required")
        return v

    async def execute(
        self,
        payload: CapabilityInput,
        state: Any,
        model: Any,
        tools: Any,
    ) -> CapabilityResult:
        from app.services.court_practice import corpus_stats, search_court_practice

        p = payload.payload
        query = str(p.get("query") or p.get("text") or p.get("case_text") or "")
        doc_types = p.get("doc_types") or ["plenum", "review"]
        top_k = int(p.get("top_k") or 3)
        try:
            passages = search_court_practice(query, doc_types=list(doc_types), top_k=top_k)
        except Exception as exc:  # noqa: BLE001
            return result(
                capability_id=_CAPABILITY_ID,
                capability_version=_CAPABILITY_VERSION,
                status=CapabilityStatus.FAILED,
                warnings=[f"court-practice retrieval failed: {type(exc).__name__}: {exc}"],
            )

        refs: list[EvidenceRef] = []
        for i, passage in enumerate(passages):
            text = str(passage.get("passage") or "")
            refs.append(
                EvidenceRef(
                    document_id=str(passage.get("doc_id") or f"practice:{i}"),
                    quote=text or None,
                    quote_hash=(
                        "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
                    )
                    if text
                    else None,
                    metadata={
                        "ref_id": f"practice:{i}",
                        "title": passage.get("title"),
                        "doc_type": passage.get("doc_type"),
                        "sha256": passage.get("sha256"),
                        "score": passage.get("score"),
                        "source_status": "secondary_dataset",
                    },
                )
            )
        if not passages:
            return result(
                capability_id=_CAPABILITY_ID,
                capability_version=_CAPABILITY_VERSION,
                status=CapabilityStatus.INSUFFICIENT_EVIDENCE,
                data={"passages": [], "corpus": corpus_stats()},
                uncertainties=["no court practice found for query"],
            )
        return result(
            capability_id=_CAPABILITY_ID,
            capability_version=_CAPABILITY_VERSION,
            status=CapabilityStatus.OK,
            data={"passages": passages, "corpus": corpus_stats()},
            evidence_refs=refs,
            metrics={"count": len(passages)},
        )
