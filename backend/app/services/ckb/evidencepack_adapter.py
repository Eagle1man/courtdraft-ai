"""Shadow EvidencePack adapter for CKB (read-only, no production wiring).

Builds a candidate EvidencePack/context shape from CKB query records.
Fail-closed on case-scope violations, missing case_id, missing/unverified anchors.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

SOURCE_CKB_SHADOW = "ckb_shadow"
DEFAULT_CATEGORY = "claims"
VERIFIED_SPAN_STATUS = "verified"


class CkbShadowAdapterError(ValueError):
    """Base fail-closed error for shadow adapter."""


class CkbShadowCaseScopeError(CkbShadowAdapterError):
    """Case scope is missing or mismatched."""


class CkbShadowDataError(CkbShadowAdapterError):
    """CKB records are missing required fields or are not safe to use."""


class CkbQueryPort(Protocol):
    """Read-only query port. Must not mutate state."""

    def query_records(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
    ) -> Mapping[str, Any] | Awaitable[Mapping[str, Any]]:
        """Return CKB records for a case/question/version."""
        ...


class SourceSpanPort(Protocol):
    """Read-only source-span port. Must not mutate state."""

    def list_source_spans(
        self,
        *,
        case_id: str,
        source_span_ids: Sequence[str] | None = None,
    ) -> Sequence[Mapping[str, Any]]:
        """Return source spans for a case (optionally filtered by ids)."""
        ...


def _clean_id(value: Any, *, field: str) -> str:
    if value is None:
        raise CkbShadowCaseScopeError(f"{field} is required")
    text = str(value).strip()
    if not text:
        raise CkbShadowCaseScopeError(f"{field} is required")
    return text


def _clean_optional_text(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split()).strip()


def _as_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, bytes)):
        text = str(value).strip()
        return [text] if text else []
    if isinstance(value, Sequence):
        result: list[str] = []
        for item in value:
            if item is None:
                continue
            text = str(item).strip()
            if text:
                result.append(text)
        return result
    text = str(value).strip()
    return [text] if text else []


def _normalize_case_id(value: Any) -> str:
    return _clean_id(value, field="case_id")


def _ensure_mapping(record: Any, *, label: str) -> Mapping[str, Any]:
    if not isinstance(record, Mapping):
        raise CkbShadowDataError(f"{label} must be a mapping")
    return record


@dataclass(slots=True)
class ShadowEvidenceItem:
    """Candidate evidence item compatible with EvidenceItem shape."""

    category: str
    text: str
    source_document: str
    source_type: str
    page: int | None = None
    chunk_anchor: str = ""
    amounts: list[str] = field(default_factory=list)
    order: int = 0
    record_id: str = ""
    record_type: str = ""
    source_span_ids: list[str] = field(default_factory=list)
    verification_status: str = ""
    review_status: str = ""
    provenance: dict[str, Any] = field(default_factory=dict)
    case_id: str = ""

    @property
    def citation(self) -> str:
        parts = [self.source_document] if self.source_document else ["CKB"]
        if self.page is not None:
            parts.append(f"p. {self.page}")
        if self.record_id:
            parts.append(f"record={self.record_id}")
        return ", ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "text": self.text,
            "source": self.source_document,
            "document_type": self.source_type,
            "page": self.page,
            "chunk": self.chunk_anchor,
            "citation": self.citation,
            "amounts": list(self.amounts),
            "record_id": self.record_id,
            "record_type": self.record_type,
            "source_span_ids": list(self.source_span_ids),
            "verification_status": self.verification_status,
            "review_status": self.review_status,
            "provenance": dict(self.provenance),
            "case_id": self.case_id,
        }


@dataclass(slots=True)
class ShadowEvidencePack:
    """Candidate evidence pack compatible with EvidencePack shape."""

    case_id: str
    source: str = SOURCE_CKB_SHADOW
    case_number: str = ""
    court_name: str = ""
    category: str = ""
    filing_date: Any = None
    items: list[ShadowEvidenceItem] = field(default_factory=list)
    participants: list[str] = field(default_factory=list)
    amounts: list[str] = field(default_factory=list)
    dates: list[str] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    documents: dict[str, str] = field(default_factory=dict)
    court_from_docs: str = ""
    case_number_from_docs: str = ""
    jurisdiction: str = ""
    law_context: list[str] = field(default_factory=list)
    context_budget: int = 0
    trace_context: dict[str, Any] | None = None
    wiki_version_id: str | None = None
    provenance: dict[str, Any] = field(default_factory=dict)

    def by_category(self, category: str) -> list[ShadowEvidenceItem]:
        return [item for item in self.items if item.category == category]

    def categories_present(self) -> list[str]:
        return sorted({item.category for item in self.items})

    def text_for(self, category: str, limit: int = 8) -> str:
        found = self.by_category(category)[:limit]
        if not found:
            return ""
        return "\n".join(f"- {item.text} (source: {item.citation})" for item in found)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "case_id": self.case_id,
            "wiki_version_id": self.wiki_version_id,
            "case_number": self.case_number,
            "court_name": self.court_name,
            "category": self.category,
            "participants": list(self.participants),
            "amounts": list(self.amounts),
            "dates": list(self.dates),
            "gaps": list(self.gaps),
            "items": [item.to_dict() for item in self.items],
            "provenance": dict(self.provenance),
        }

    def summary(self) -> str:
        lines = [
            f"Case: {self.case_number or self.case_id}",
            f"Court: {self.court_name}",
            f"Category: {self.category}",
            f"Source: {self.source}",
        ]
        if self.wiki_version_id:
            lines.append(f"Wiki version: {self.wiki_version_id}")
        if self.participants:
            lines.append("Participants: " + "; ".join(self.participants))
        if self.amounts:
            lines.append("Amounts: " + ", ".join(self.amounts[:8]))
        if self.dates:
            lines.append("Dates: " + "; ".join(self.dates[:8]))
        if self.gaps:
            lines.append("Gaps: " + "; ".join(self.gaps))
        lines.append("Categories present: " + ", ".join(self.categories_present()))
        return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class ShadowComparisonTrace:
    case_id: str
    question: str | None
    version: str | None
    candidate_pack: dict[str, Any]
    rag_reference: dict[str, Any]
    comparison: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "question": self.question,
            "version": self.version,
            "candidate_pack": self.candidate_pack,
            "rag_reference": self.rag_reference,
            "comparison": self.comparison,
        }


class EvidencePackShadowAdapter:
    """Builds candidate EvidencePack/context from CKB records.

    The adapter is read-only: it only calls query ports and transforms data.
    It never imports production draft code and never substitutes production output.
    """

    def __init__(
        self,
        *,
        query_port: CkbQueryPort,
        source_span_port: SourceSpanPort | None = None,
        require_verified_spans: bool = True,
    ) -> None:
        self._query_port = query_port
        self._source_span_port = source_span_port
        self._require_verified_spans = require_verified_spans

    def _build_from_records(
        self,
        records: Mapping[str, Any],
        *,
        case_id: str,
        question: str | None,
        version: str | None,
    ) -> ShadowEvidencePack:
        normalized_case_id = _normalize_case_id(case_id)
        payload = _ensure_mapping(records, label="query result")
        self._assert_payload_case_scope(payload, normalized_case_id)

        source_spans = self._load_source_spans(payload, normalized_case_id)
        assertions = self._extract_assertions(payload, normalized_case_id)
        if not assertions:
            raise CkbShadowDataError("CKB query returned no assertions for candidate pack")

        items: list[ShadowEvidenceItem] = []
        gaps: list[str] = []
        for index, assertion in enumerate(assertions, start=1):
            item = self._assertion_to_item(
                assertion,
                case_id=normalized_case_id,
                order=index,
                source_spans=source_spans,
            )
            items.append(item)

        if not any(item.category == "legal_position" for item in items):
            gaps.append("No category: legal_position")
        if not any(item.category == "established_facts" for item in items):
            gaps.append("No category: established_facts")

        provenance = {
            "source": SOURCE_CKB_SHADOW,
            "case_id": normalized_case_id,
            "question": question,
            "requested_version": version,
            "wiki_version_id": self._optional_text(payload.get("wiki_version_id")),
            "build_id": self._optional_text(payload.get("build_id")),
            "publication_status": self._optional_text(payload.get("publication_status")),
            "is_current": payload.get("is_current"),
            "assertion_count": len(items),
            "source_span_count": len(source_spans),
        }

        return ShadowEvidencePack(
            case_id=normalized_case_id,
            source=SOURCE_CKB_SHADOW,
            case_number=self._optional_text(payload.get("case_number")),
            court_name=self._optional_text(payload.get("court_name")),
            category=self._optional_text(payload.get("category")),
            filing_date=payload.get("filing_date"),
            items=items,
            participants=self._string_list(payload.get("participants")),
            amounts=self._string_list(payload.get("amounts")),
            dates=self._string_list(payload.get("dates")),
            gaps=gaps,
            documents=self._string_dict(payload.get("documents")),
            court_from_docs=self._optional_text(payload.get("court_from_docs")),
            case_number_from_docs=self._optional_text(payload.get("case_number_from_docs")),
            jurisdiction=self._optional_text(payload.get("jurisdiction")),
            law_context=self._string_list(payload.get("law_context")),
            context_budget=int(payload.get("context_budget") or 0),
            trace_context=self._safe_trace_context(payload.get("trace_context")),
            wiki_version_id=self._optional_text(payload.get("wiki_version_id")) or None,
            provenance=provenance,
        )

    def build_candidate_pack(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
    ) -> ShadowEvidencePack:
        normalized_case_id = _normalize_case_id(case_id)
        records = self._query_port.query_records(
            case_id=normalized_case_id,
            question=question,
            version=version,
        )
        if inspect.isawaitable(records):
            raise TypeError(
                "query_port.query_records returned awaitable; use abuild_candidate_pack()"
            )
        return self._build_from_records(
            records,
            case_id=normalized_case_id,
            question=question,
            version=version,
        )

    async def abuild_candidate_pack(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
    ) -> ShadowEvidencePack:
        normalized_case_id = _normalize_case_id(case_id)
        records = self._query_port.query_records(
            case_id=normalized_case_id,
            question=question,
            version=version,
        )
        if inspect.isawaitable(records):
            records = await records
        return self._build_from_records(
            records,
            case_id=normalized_case_id,
            question=question,
            version=version,
        )

    def _build_context_from_pack(self, pack: ShadowEvidencePack) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        for item in pack.items:
            primary_span = item.source_span_ids[0] if item.source_span_ids else ""
            items.append(
                {
                    "fact_id": item.record_id,
                    "evidence_id": primary_span,
                    "document_id": item.chunk_anchor or item.source_document,
                    "page": item.page,
                    "quote": item.text,
                    "source_span": {"start": None, "end": None},
                    "text": item.text,
                    "case_id": pack.case_id,
                    "source": SOURCE_CKB_SHADOW,
                    "source_span_ids": list(item.source_span_ids),
                    "verification_status": item.verification_status,
                    "review_status": item.review_status,
                    "provenance": dict(item.provenance),
                }
            )
        return {
            "case_id": pack.case_id,
            "source": SOURCE_CKB_SHADOW,
            "wiki_version_id": pack.wiki_version_id,
            "items": items,
            "warnings": list(pack.gaps),
            "provenance": dict(pack.provenance),
        }

    def build_candidate_context(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        """Build a lightweight candidate context (shape-compatible in spirit).

        This does not import production EvidenceContextPack to avoid production coupling.
        """
        pack = self.build_candidate_pack(case_id=case_id, question=question, version=version)
        return self._build_context_from_pack(pack)

    async def abuild_candidate_context(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        pack = await self.abuild_candidate_pack(case_id=case_id, question=question, version=version)
        return self._build_context_from_pack(pack)

    def _build_trace_from_pack(
        self,
        *,
        pack: ShadowEvidencePack,
        question: str | None,
        version: str | None,
        rag_reference: Mapping[str, Any] | None,
    ) -> ShadowComparisonTrace:
        reference = (
            dict(rag_reference)
            if rag_reference is not None
            else self._rag_reference_placeholder()
        )
        comparison = {
            "status": "shadow_only",
            "claims": "no_product_claims",
            "candidate_source": SOURCE_CKB_SHADOW,
            "candidate_item_count": len(pack.items),
            "candidate_source_span_count": sum(len(item.source_span_ids) for item in pack.items),
            "rag_reference_present": bool(rag_reference),
            "production_used": False,
        }
        return ShadowComparisonTrace(
            case_id=pack.case_id,
            question=question,
            version=version,
            candidate_pack=pack.to_dict(),
            rag_reference=reference,
            comparison=comparison,
        )

    def build_comparison_trace(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
        rag_reference: Mapping[str, Any] | None = None,
    ) -> ShadowComparisonTrace:
        pack = self.build_candidate_pack(case_id=case_id, question=question, version=version)
        return self._build_trace_from_pack(
            pack=pack,
            question=question,
            version=version,
            rag_reference=rag_reference,
        )

    async def abuild_comparison_trace(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
        rag_reference: Mapping[str, Any] | None = None,
    ) -> ShadowComparisonTrace:
        pack = await self.abuild_candidate_pack(case_id=case_id, question=question, version=version)
        return self._build_trace_from_pack(
            pack=pack,
            question=question,
            version=version,
            rag_reference=rag_reference,
        )

    def _load_source_spans(
        self,
        payload: Mapping[str, Any],
        case_id: str,
    ) -> dict[str, dict[str, Any]]:
        raw_spans = self._safe_list(payload.get("source_spans"))
        if not raw_spans and self._source_span_port is not None:
            raw_spans = list(self._source_span_port.list_source_spans(case_id=case_id))

        spans: dict[str, dict[str, Any]] = {}
        for index, raw in enumerate(raw_spans):
            span = _ensure_mapping(raw, label=f"source_spans[{index}]")
            span_case = _clean_optional_text(span.get("case_id"))
            if span_case and span_case != case_id:
                raise CkbShadowCaseScopeError(
                    f"source span case_id mismatch: {span_case} != {case_id}"
                )
            span_id = _clean_optional_text(span.get("source_span_id") or span.get("id"))
            if not span_id:
                raise CkbShadowDataError(f"source_spans[{index}] missing source_span_id")
            normalized = dict(span)
            normalized["source_span_id"] = span_id
            normalized["case_id"] = case_id
            spans[span_id] = normalized
        return spans

    def _extract_assertions(
        self,
        payload: Mapping[str, Any],
        case_id: str,
    ) -> list[Mapping[str, Any]]:
        raw_assertions = self._safe_list(payload.get("assertions"))
        assertions: list[Mapping[str, Any]] = []
        for index, raw in enumerate(raw_assertions):
            assertion = _ensure_mapping(raw, label=f"assertions[{index}]")
            assertion_case = _clean_optional_text(assertion.get("case_id"))
            if assertion_case and assertion_case != case_id:
                raise CkbShadowCaseScopeError(
                    f"assertion case_id mismatch: {assertion_case} != {case_id}"
                )
            assertions.append(assertion)
        return assertions

    def _assertion_to_item(
        self,
        assertion: Mapping[str, Any],
        *,
        case_id: str,
        order: int,
        source_spans: Mapping[str, Mapping[str, Any]],
    ) -> ShadowEvidenceItem:
        record_id = _clean_optional_text(assertion.get("assertion_id") or assertion.get("id"))
        if not record_id:
            raise CkbShadowDataError("assertion missing assertion_id")

        source_span_ids = _as_str_list(
            assertion.get("source_span_ids") or assertion.get("source_evidence_ids")
        )
        if not source_span_ids:
            raise CkbShadowDataError(f"assertion {record_id} has no source span references")

        resolved_spans: list[Mapping[str, Any]] = []
        for span_id in source_span_ids:
            span = source_spans.get(span_id)
            if span is None:
                raise CkbShadowDataError(
                    f"assertion {record_id} references missing source span {span_id}"
                )
            status = _clean_optional_text(span.get("validation_status")).lower()
            if self._require_verified_spans and status != VERIFIED_SPAN_STATUS:
                raise CkbShadowDataError(
                    f"assertion {record_id} references non-verified source span {span_id} "
                    f"({status or 'unknown'})"
                )
            resolved_spans.append(span)

        primary = resolved_spans[0]
        text = self._assertion_text(assertion)
        if not text:
            raise CkbShadowDataError(f"assertion {record_id} has no text")

        verification_status = _clean_optional_text(assertion.get("verification_status")).lower()
        review_status = _clean_optional_text(assertion.get("review_status")).lower()
        source_document = _clean_optional_text(
            primary.get("document_filename")
            or primary.get("source_document")
            or primary.get("document_id")
        )
        page = self._optional_int(primary.get("page_no") or primary.get("page"))

        provenance = {
            "source": SOURCE_CKB_SHADOW,
            "case_id": case_id,
            "record_id": record_id,
            "record_type": "assertion",
            "source_span_ids": list(source_span_ids),
            "wiki_version_id": self._optional_text(assertion.get("wiki_version_id")),
            "build_id": self._optional_text(assertion.get("build_id")),
            "verification_status": verification_status,
            "review_status": review_status,
        }

        return ShadowEvidenceItem(
            category=self._category_for_assertion(assertion),
            text=text,
            source_document=source_document,
            source_type=_clean_optional_text(primary.get("source_type") or "CKB_SOURCE_SPAN"),
            page=page,
            chunk_anchor=_clean_optional_text(primary.get("document_id")),
            amounts=self._string_list(assertion.get("amounts")),
            order=order,
            record_id=record_id,
            record_type="assertion",
            source_span_ids=list(source_span_ids),
            verification_status=verification_status,
            review_status=review_status,
            provenance=provenance,
            case_id=case_id,
        )

    def _assertion_text(self, assertion: Mapping[str, Any]) -> str:
        for key in ("text", "quote", "summary", "statement"):
            value = _clean_optional_text(assertion.get(key))
            if value:
                return value
        subject = _clean_optional_text(assertion.get("subject"))
        predicate = _clean_optional_text(assertion.get("predicate"))
        obj = _clean_optional_text(assertion.get("object"))
        parts = [part for part in (subject, predicate, obj) if part]
        return " ".join(parts).strip()

    def _category_for_assertion(self, assertion: Mapping[str, Any]) -> str:
        explicit = _clean_optional_text(assertion.get("category")).lower()
        if explicit:
            return explicit
        assertion_type = _clean_optional_text(assertion.get("assertion_type")).upper()
        if assertion_type == "PARTY_POSITION":
            return "legal_position"
        if assertion_type == "COURT_FINDING":
            return "established_facts"
        if assertion_type == "DOCUMENT_STATEMENT":
            return "evidence"
        if assertion_type in {"MODEL_INFERENCE", "HUMAN_REVIEWED"}:
            return "claims"
        return DEFAULT_CATEGORY

    def _assert_payload_case_scope(self, payload: Mapping[str, Any], case_id: str) -> None:
        payload_case = _clean_optional_text(payload.get("case_id"))
        if not payload_case:
            raise CkbShadowCaseScopeError("query result missing case_id")
        if payload_case != case_id:
            raise CkbShadowCaseScopeError(
                f"query result case_id mismatch: {payload_case} != {case_id}"
            )

    @staticmethod
    def _optional_text(value: Any) -> str:
        return _clean_optional_text(value)

    @staticmethod
    def _optional_int(value: Any) -> int | None:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.strip():
            try:
                return int(value.strip())
            except ValueError:
                return None
        return None

    @staticmethod
    def _safe_list(value: Any) -> list[Any]:
        if value is None:
            return []
        if isinstance(value, list):
            return value
        if isinstance(value, tuple):
            return list(value)
        return []

    @staticmethod
    def _string_list(value: Any) -> list[str]:
        result: list[str] = []
        for item in EvidencePackShadowAdapter._safe_list(value):
            text = _clean_optional_text(item)
            if text:
                result.append(text)
        return result

    @staticmethod
    def _string_dict(value: Any) -> dict[str, str]:
        if not isinstance(value, Mapping):
            return {}
        result: dict[str, str] = {}
        for key, raw in value.items():
            key_text = _clean_optional_text(key)
            if not key_text:
                continue
            result[key_text] = str(raw)
        return result

    @staticmethod
    def _safe_trace_context(value: Any) -> dict[str, Any] | None:
        if value is None:
            return None
        if isinstance(value, Mapping):
            return dict(value)
        return None

    @staticmethod
    def _rag_reference_placeholder() -> dict[str, Any]:
        return {
            "source": "rag_baseline_placeholder",
            "status": "not_executed",
            "note": (
                "RAG reference is not executed by shadow adapter. "
                "Provide an external baseline artifact for comparison."
            ),
        }
