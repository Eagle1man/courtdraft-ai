"""Typed contracts for model-specific capability harnesses (Phase 1).

These contracts are shared by every harness profile. Model-specific profiles
may change prompts, control flow, state policy and budgets, but they may not
change these schemas, provenance rules, money rules or legal-citation statuses.

The module is intentionally dependency-free (stdlib only) so it can be used by
the runtime, offline evaluator and tests without importing the rest of the app.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

# Statuses a legal citation may carry without a verified snapshot. `verified`
# is deliberately absent: only legal_audit may grant it, and only when act,
# edition, date and content are all confirmed.
UNVERIFIED_LEGAL_STATUSES = frozenset(
    {
        "unverified",
        "edition_unverified",
        "date_unresolved",
        "source_unavailable",
        "source_conflict",
        "citation_not_found",
        "applicability_unclear",
        "insufficient_context",
        "neutral",
    }
)


class CapabilityStatus(StrEnum):
    """Terminal status of one capability execution."""

    OK = "ok"
    PARTIAL = "partial"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    CONFLICT = "conflict"
    FAILED = "failed"


class ValidationStatus(StrEnum):
    OK = "ok"
    INVALID = "invalid"


def utc_now() -> datetime:
    return datetime.now(UTC)


def sha256_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _mapping_or_empty(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


@dataclass(slots=True)
class EvidenceRef:
    """A verifiable pointer into a primary source.

    A fact that can reach a judicial act must have either a page or a character
    span, plus a quote hash (or the quote itself, from which the hash can be
    checked by the caller). A bare document id is not enough.
    """

    document_id: str
    page: int | None = None
    page_label: str | None = None
    span_start: int | None = None
    span_end: int | None = None
    quote_hash: str | None = None
    quote: str | None = None
    manifest_id: str | None = None
    match_method: str | None = None
    score: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> list[str]:
        # Контракт принимает данные из JSON: неверный тип возвращается как
        # дефект валидации, а не обрушивает runtime сравнением или float().
        errors: list[str] = []
        if not isinstance(self.document_id, str) or _is_blank(self.document_id):
            errors.append("evidence_ref.document_id must be a non-empty string")
        if self.page is not None:
            if not _is_int(self.page):
                errors.append("evidence_ref.page must be an integer")
            elif self.page < 1:
                errors.append("evidence_ref.page must be >= 1")
        if self.page_label is not None and not isinstance(self.page_label, str):
            errors.append("evidence_ref.page_label must be a string")
        has_start = self.span_start is not None
        has_end = self.span_end is not None
        if has_start != has_end:
            errors.append("evidence_ref.span_start and span_end must be set together")
        valid_span_types = True
        if self.span_start is not None and not _is_int(self.span_start):
            errors.append("evidence_ref.span_start must be an integer")
            valid_span_types = False
        if self.span_end is not None and not _is_int(self.span_end):
            errors.append("evidence_ref.span_end must be an integer")
            valid_span_types = False
        if has_start and has_end and valid_span_types:
            if self.span_start is None or self.span_end is None:
                errors.append("evidence_ref.span_start/span_end are required")
            elif self.span_start < 0 or self.span_end <= self.span_start:
                errors.append("evidence_ref.span must satisfy 0 <= start < end")
        if self.quote is not None and not isinstance(self.quote, str):
            errors.append("evidence_ref.quote must be a string")
        if self.quote_hash is not None:
            if not isinstance(self.quote_hash, str):
                errors.append("evidence_ref.quote_hash must be a string")
            elif not _SHA256_RE.fullmatch(self.quote_hash):
                errors.append("evidence_ref.quote_hash must look like sha256:<64 hex>")
        if self.score is not None:
            if isinstance(self.score, bool) or not isinstance(self.score, (int, float)):
                errors.append("evidence_ref.score must be a finite number")
            elif not 0 <= self.score <= 1:
                # Сначала проверяем диапазон целым сравнением: преобразование
                # огромного int в float в math.isfinite способно переполниться.
                errors.append("evidence_ref.score must be a finite number within [0, 1]")
        if not isinstance(self.metadata, Mapping):
            errors.append("evidence_ref.metadata must be a mapping")
        return errors

    @property
    def has_location(self) -> bool:
        return _is_int(self.page) or (_is_int(self.span_start) and _is_int(self.span_end))

    @property
    def is_traceable(self) -> bool:
        return (
            not _is_blank(self.document_id)
            and self.has_location
            and (
                (isinstance(self.quote_hash, str) and not _is_blank(self.quote_hash))
                or (isinstance(self.quote, str) and not _is_blank(self.quote))
            )
        )

    def computed_quote_hash(self) -> str | None:
        if _is_blank(self.quote):
            return None
        return sha256_text(str(self.quote))

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "page": self.page,
            "page_label": self.page_label,
            "span_start": self.span_start,
            "span_end": self.span_end,
            "quote_hash": self.quote_hash,
            "quote": self.quote,
            "manifest_id": self.manifest_id,
            "match_method": self.match_method,
            "score": self.score,
            "metadata": _mapping_or_empty(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvidenceRef:
        return cls(
            document_id=str(data.get("document_id") or ""),
            page=data.get("page"),
            page_label=data.get("page_label"),
            span_start=data.get("span_start"),
            span_end=data.get("span_end"),
            quote_hash=data.get("quote_hash"),
            quote=data.get("quote"),
            manifest_id=data.get("manifest_id"),
            match_method=data.get("match_method"),
            score=data.get("score"),
            metadata=_mapping_or_empty(data.get("metadata")),
        )


@dataclass(slots=True)
class CapabilityDescription:
    capability_id: str
    version: str
    title: str
    description: str = ""
    deterministic_primitives: list[str] = field(default_factory=list)
    requires_model: bool = True
    state_fields: list[str] = field(default_factory=list)
    evidence_required: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if _is_blank(self.capability_id):
            errors.append("capability_id is required")
        if _is_blank(self.version):
            errors.append("capability version is required")
        return errors


@dataclass(slots=True)
class CapabilityInput:
    case_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    as_of: date | None = None
    options: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> list[str]:
        errors: list[str] = []
        if _is_blank(self.case_id):
            errors.append("case_id is required")
        if not isinstance(self.payload, dict):
            errors.append("payload must be a mapping")
        return errors


@dataclass(slots=True)
class ValidationResult:
    status: ValidationStatus
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == ValidationStatus.OK and not self.errors


@dataclass(slots=True)
class CapabilityResult:
    status: CapabilityStatus
    data: dict[str, Any] = field(default_factory=dict)
    evidence_refs: list[EvidenceRef] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    uncertainties: list[str] = field(default_factory=list)
    model_profile: str = ""
    harness_id: str = ""
    harness_version: str = ""
    capability_id: str = ""
    capability_version: str = ""
    state_updates: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    trace_id: str = ""
    started_at: datetime | None = None
    finished_at: datetime | None = None

    def validate(self, *, require_provenance: bool = True) -> ValidationResult:
        errors: list[str] = []
        warnings: list[str] = []
        for idx, ref in enumerate(self.evidence_refs):
            for err in ref.validate():
                errors.append(f"evidence_refs[{idx}]: {err}")

        if require_provenance:
            errors.extend(self._provenance_errors())

        if self.status == CapabilityStatus.FAILED:
            warnings.append("capability reported failed; data must not be used as established fact")

        return ValidationResult(
            status=ValidationStatus.INVALID if errors else ValidationStatus.OK,
            errors=errors,
            warnings=warnings,
        )

    def _provenance_errors(self) -> list[str]:
        errors: list[str] = []
        refs_by_id = {
            str(_mapping_or_empty(ref.metadata).get("ref_id")): ref
            for ref in self.evidence_refs
            if _mapping_or_empty(ref.metadata).get("ref_id") is not None
        }

        for key in ("facts", "fact_atoms", "extracted_facts"):
            for idx, item in enumerate(_list_of_mappings(self.data.get(key))):
                errors.extend(
                    _validate_provenanced_item(
                        item,
                        path=f"data.{key}[{idx}]",
                        refs_by_id=refs_by_id,
                        require_calculation_sources=True,
                    )
                )

        for key in ("amounts", "money_ledger", "monetary_components"):
            for idx, item in enumerate(_list_of_mappings(self.data.get(key))):
                errors.extend(
                    _validate_provenanced_item(
                        item,
                        path=f"data.{key}[{idx}]",
                        refs_by_id=refs_by_id,
                        require_calculation_sources=False,
                    )
                )

        for key in ("legal_citations", "citations"):
            for idx, item in enumerate(_list_of_mappings(self.data.get(key))):
                errors.extend(_validate_legal_item(item, path=f"data.{key}[{idx}]"))
        return errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": str(self.status),
            "data": _jsonable(self.data),
            "evidence_refs": [ref.to_dict() for ref in self.evidence_refs],
            "warnings": list(self.warnings),
            "uncertainties": list(self.uncertainties),
            "model_profile": self.model_profile,
            "harness_id": self.harness_id,
            "harness_version": self.harness_version,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "state_updates": _jsonable(self.state_updates),
            "metrics": _jsonable(self.metrics),
            "trace_id": self.trace_id,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }


@runtime_checkable
class CapabilityHarness(Protocol):
    capability_id: str
    version: str

    def describe(self) -> CapabilityDescription: ...

    def validate_input(self, payload: CapabilityInput) -> ValidationResult: ...

    async def execute(
        self,
        payload: CapabilityInput,
        state: Any,
        model: Any,
        tools: Any,
    ) -> CapabilityResult: ...


@dataclass(slots=True)
class HarnessTools:
    """Deterministic helpers passed to capabilities.

    No network client is part of this object on purpose: runtime must stay
    local-first. Ingestion-time adapters live outside the harness runtime.
    """

    legal_adapter: Any = None
    retrieval: Any = None
    ledger: Any = None
    clock: Callable[[], datetime] = utc_now

    def now(self) -> datetime:
        return self.clock()

    def cache_key(
        self,
        *,
        document_hash: str,
        model_revision: str,
        harness_version: str,
        capability_version: str,
        input_hash: str,
    ) -> str:
        raw = "|".join(
            [
                document_hash,
                model_revision,
                harness_version,
                capability_version,
                input_hash,
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _list_of_mappings(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _validate_provenanced_item(
    item: dict[str, Any],
    *,
    path: str,
    refs_by_id: dict[str, EvidenceRef],
    require_calculation_sources: bool,
) -> list[str]:
    errors: list[str] = []

    inline_refs = item.get("evidence_refs") or item.get("evidence")
    ref_ids = item.get("evidence_ref_ids") or []
    has_inline = isinstance(inline_refs, list) and bool(inline_refs)

    item_refs: list[EvidenceRef] = []
    if isinstance(inline_refs, list):
        for raw in inline_refs:
            if isinstance(raw, dict):
                item_refs.append(EvidenceRef.from_dict(raw))
    if isinstance(ref_ids, list):
        for ref_id in ref_ids:
            ref = refs_by_id.get(str(ref_id))
            if ref is None:
                errors.append(f"{path}: evidence_ref_id {ref_id!r} is not defined")
            else:
                item_refs.append(ref)

    # A compact fact atom may carry document/page/span fields directly.
    if item.get("document_id") and (
        item.get("page") is not None
        or (item.get("span_start") is not None and item.get("span_end") is not None)
        or (
            item.get("span") is not None
            and isinstance(item.get("span"), (list, tuple))
            and len(item["span"]) == 2
        )
    ):
        span = item.get("span")
        item_refs.append(
            EvidenceRef(
                document_id=str(item.get("document_id")),
                page=item.get("page"),
                span_start=item.get("span_start")
                if item.get("span_start") is not None
                else (span[0] if span else None),
                span_end=item.get("span_end")
                if item.get("span_end") is not None
                else (span[1] if span else None),
                quote_hash=item.get("quote_hash"),
                quote=item.get("evidence_quote") or item.get("quote"),
            )
        )

    if not item_refs:
        errors.append(f"{path}: provenance is required (evidence_refs/evidence_ref_ids)")
        return errors

    if not any(ref.is_traceable for ref in item_refs):
        errors.append(f"{path}: at least one evidence ref must have page/span and quote hash/quote")

    for idx, ref in enumerate(item_refs):
        for err in ref.validate():
            errors.append(f"{path}.evidence_refs[{idx}]: {err}")

    if (
        require_calculation_sources
        and str(item.get("assertion_type") or "") == "calculation"
        and not item.get("calculation")
        and not item.get("source_refs")
        and not has_inline
    ):
        errors.append(f"{path}: calculation requires calculation/source_refs provenance")

    return errors


def _validate_legal_item(item: dict[str, Any], *, path: str) -> list[str]:
    errors: list[str] = []
    status = str(
        item.get("verification_status") or item.get("status") or item.get("source_status") or ""
    )
    if status == "verified":
        required = ("act_id", "provision_id", "edition_id", "source_url", "source_artifact_sha256")
        for field_name in required:
            if _is_blank(item.get(field_name)):
                errors.append(f"{path}: verified citation requires {field_name}")
        sha = str(item.get("source_artifact_sha256") or "")
        if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
            errors.append(f"{path}: source_artifact_sha256 must be 64 hex chars")
        if _is_blank(item.get("effective_from")):
            errors.append(f"{path}: verified citation requires effective_from")
    elif status and status not in UNVERIFIED_LEGAL_STATUSES:
        errors.append(f"{path}: unknown legal verification status {status!r}")
    return errors


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "value") and isinstance(value.value, str):
        return value.value
    return value
