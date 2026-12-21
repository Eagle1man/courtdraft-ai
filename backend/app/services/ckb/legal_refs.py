"""Case-scoped legal reference DTOs and fail-closed resolver (CKB legal interface).

This module is intentionally conservative:
- references norms/practice by IDs/provenance only (no norm text copying);
- resolves only through an injected local legal adapter (no network/fetch);
- fails closed on missing/ambiguous/conflicting provenance;
- keeps court practice as secondary context, never as verified law.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from app.services.legal_sources import EditionResolution, EditionResolver, LegalProvisionHit


class ReferenceKind(StrEnum):
    LEGAL_NORM = "legal_norm"
    COURT_PRACTICE = "court_practice"


class LegalResolutionStatus(StrEnum):
    RESOLVED = "resolved"
    EDITION_UNVERIFIED = "edition_unverified"
    DATE_UNRESOLVED = "date_unresolved"
    MISSING = "missing"
    SOURCE_CONFLICT = "source_conflict"
    METADATA_ONLY = "metadata_only"
    NOT_REQUESTED = "not_requested"


_FAIL_CLOSED_STATUSES: frozenset[LegalResolutionStatus] = frozenset(
    {
        LegalResolutionStatus.EDITION_UNVERIFIED,
        LegalResolutionStatus.DATE_UNRESOLVED,
        LegalResolutionStatus.MISSING,
        LegalResolutionStatus.SOURCE_CONFLICT,
        LegalResolutionStatus.METADATA_ONLY,
    }
)


class ReviewStatus(StrEnum):
    CANDIDATE = "candidate"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class CreatedFrom(StrEnum):
    PARTY_CITATION = "party_citation"
    COURT_CITATION = "court_citation"
    CKB_CANDIDATE = "ckb_candidate"
    USER_ATTACH = "user_attach"
    VERIFICATION = "verification"


class LinkFromType(StrEnum):
    """Case-scoped objects that may carry a legal reference link."""

    ASSERTION = "assertion"
    EVENT = "event"
    FINDING = "finding"
    PARTY_POSITION = "party_position"
    GAP = "gap"
    DISPUTE = "dispute"
    MODEL_INFERENCE = "model_inference"


class LinkRelation(StrEnum):
    """Conservative relation vocabulary (no applicability conclusion by default)."""

    CITES = "cites"
    MENTIONS = "mentions"
    CONTEXT_ONLY = "context_only"
    CANDIDATE_RELEVANCE = "candidate_relevance"


# Relations that would assert legal applicability/outcome. Blocked unless an
# explicit owner policy is wired; this module never enables them implicitly.
APPLICABILITY_RELATIONS: frozenset[str] = frozenset(
    {
        "applies",
        "violates",
        "complies_with",
        "bars_claim",
        "supports_element",
        "rebuts_element",
    }
)


class ActorRole(StrEnum):
    PARTY_PLAINTIFF = "party_plaintiff"
    PARTY_DEFENDANT = "party_defendant"
    COURT = "court"
    THIRD_PARTY = "third_party"
    SYSTEM = "system"
    REVIEWER = "reviewer"
    UNKNOWN = "unknown"


class EpistemicStatus(StrEnum):
    ASSERTED = "asserted"
    DENIED = "denied"
    ADMITTED = "admitted"
    FOUND_BY_COURT = "found_by_court"
    MODEL_HYPOTHESIS = "model_hypothesis"
    UNKNOWN = "unknown"


_COURT_FACT_EPISTEMIC: frozenset[EpistemicStatus] = frozenset({EpistemicStatus.FOUND_BY_COURT})
_MODEL_EPISTEMIC: frozenset[EpistemicStatus] = frozenset({EpistemicStatus.MODEL_HYPOTHESIS})


def _as_uuid(value: str | UUID, *, field_name: str) -> str:
    if isinstance(value, UUID):
        return str(value)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty UUID string")
    try:
        return str(UUID(value.strip()))
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid UUID string") from exc


def _as_optional_uuid(value: str | UUID | None, *, field_name: str) -> str | None:
    if value is None:
        return None
    return _as_uuid(value, field_name=field_name)


def _clean_text(value: str | None, *, field_name: str, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"{field_name} is required")
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise ValueError(f"{field_name} must not be empty")
        return None
    return cleaned


def _clean_limitations(values: list[str] | tuple[str, ...] | None) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, (list, tuple)):
        raise ValueError("limitations must be a list of strings")
    cleaned: list[str] = []
    for item in values:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("limitations items must be non-empty strings")
        cleaned.append(item.strip())
    # stable de-dup preserving order
    return list(dict.fromkeys(cleaned))


def _ensure_no_norm_text(payload: Mapping[str, Any]) -> None:
    # Guard against accidental storage/copy of legal text in reference DTOs.
    forbidden = {"norm_text", "full_text", "provision_text", "text", "excerpt_text"}
    present = sorted(key for key in forbidden if key in payload and payload[key] not in (None, ""))
    if present:
        raise ValueError(
            "legal reference DTO must not carry norm text; "
            f"remove forbidden field(s): {', '.join(present)}"
        )


@dataclass(frozen=True, slots=True)
class LegalNormReference:
    """Case-scoped reference to a legal norm (metadata/provenance only)."""

    legal_reference_id: str
    case_id: str
    reference_kind: ReferenceKind
    citation_raw: str
    source_status: str
    resolution_status: LegalResolutionStatus
    limitations: list[str] = field(default_factory=list)
    citation_normalized: str | None = None
    act_id: str | None = None
    act_external_id: str | None = None
    provision_id: str | None = None
    provision_external_id: str | None = None
    edition_id: str | None = None
    snapshot_id: str | None = None
    manifest_hash: str | None = None
    record_hash: str | None = None
    source_artifact_sha256: str | None = None
    code: str | None = None
    act_title: str | None = None
    article: str | None = None
    part: str | None = None
    point: str | None = None
    paragraph: str | None = None
    jurisdiction: str | None = None
    territory: str | None = None
    as_of_date: date | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    consolidation_status: str | None = None
    history_available: bool | None = None
    source_name: str | None = None
    source_url: str | None = None
    retrieved_at: datetime | None = None
    excerpt_ref: dict[str, Any] | None = None
    created_from: CreatedFrom = CreatedFrom.CKB_CANDIDATE
    review_status: ReviewStatus = ReviewStatus.CANDIDATE

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "legal_reference_id",
            _as_uuid(self.legal_reference_id, field_name="legal_reference_id"),
        )
        object.__setattr__(self, "case_id", _as_uuid(self.case_id, field_name="case_id"))
        object.__setattr__(self, "reference_kind", ReferenceKind(self.reference_kind))
        if self.reference_kind != ReferenceKind.LEGAL_NORM:
            raise ValueError("LegalNormReference.reference_kind must be legal_norm")
        object.__setattr__(
            self,
            "citation_raw",
            _clean_text(self.citation_raw, field_name="citation_raw", required=True),
        )
        object.__setattr__(
            self,
            "citation_normalized",
            _clean_text(self.citation_normalized, field_name="citation_normalized"),
        )
        object.__setattr__(
            self,
            "source_status",
            _clean_text(self.source_status, field_name="source_status", required=True),
        )
        object.__setattr__(self, "resolution_status", LegalResolutionStatus(self.resolution_status))
        object.__setattr__(self, "limitations", _clean_limitations(self.limitations))
        object.__setattr__(self, "created_from", CreatedFrom(self.created_from))
        object.__setattr__(self, "review_status", ReviewStatus(self.review_status))
        for name in (
            "act_external_id",
            "provision_external_id",
            "edition_id",
            "snapshot_id",
            "manifest_hash",
            "record_hash",
            "source_artifact_sha256",
            "code",
            "act_title",
            "article",
            "part",
            "point",
            "paragraph",
            "jurisdiction",
            "territory",
            "consolidation_status",
            "source_name",
            "source_url",
        ):
            object.__setattr__(self, name, _clean_text(getattr(self, name), field_name=name))
        object.__setattr__(self, "act_id", _as_optional_uuid(self.act_id, field_name="act_id"))
        object.__setattr__(
            self, "provision_id", _as_optional_uuid(self.provision_id, field_name="provision_id")
        )
        if self.effective_from and self.effective_to and self.effective_from > self.effective_to:
            raise ValueError("effective_from must not be after effective_to")
        if self.excerpt_ref is not None and not isinstance(self.excerpt_ref, dict):
            raise ValueError("excerpt_ref must be a mapping when provided")
        _ensure_no_norm_text({"excerpt_ref": self.excerpt_ref})

    @property
    def is_fail_closed(self) -> bool:
        return self.resolution_status in _FAIL_CLOSED_STATUSES

    @property
    def is_verified_law(self) -> bool:
        # A reference is not "verified law" merely because it exists; it must be
        # resolved and not fail-closed. Even then it is a reference, not a fact.
        return (
            self.resolution_status == LegalResolutionStatus.RESOLVED
            and not self.limitations_blocking()
        )

    def limitations_blocking(self) -> bool:
        blocking = {
            "metadata_only_no_full_text",
            "edition_history_unverified",
            "as_of_unresolved_due_to_missing_history",
            "source_conflict",
        }
        return any(item in blocking for item in self.limitations)


@dataclass(frozen=True, slots=True)
class CourtPracticeReference:
    """Case-scoped reference to court practice (secondary, not verified law)."""

    practice_reference_id: str
    case_id: str
    reference_kind: ReferenceKind
    doc_id: str
    source_name: str
    source_status: str
    passage_anchor: dict[str, Any] | str
    limitations: list[str] = field(default_factory=list)
    doc_type: str | None = None
    title: str | None = None
    score: float | None = None
    retrieved_at: datetime | None = None
    review_status: ReviewStatus = ReviewStatus.CANDIDATE

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "practice_reference_id",
            _as_uuid(self.practice_reference_id, field_name="practice_reference_id"),
        )
        object.__setattr__(self, "case_id", _as_uuid(self.case_id, field_name="case_id"))
        object.__setattr__(self, "reference_kind", ReferenceKind(self.reference_kind))
        if self.reference_kind != ReferenceKind.COURT_PRACTICE:
            raise ValueError("CourtPracticeReference.reference_kind must be court_practice")
        object.__setattr__(
            self, "doc_id", _clean_text(self.doc_id, field_name="doc_id", required=True)
        )
        object.__setattr__(
            self,
            "source_name",
            _clean_text(self.source_name, field_name="source_name", required=True),
        )
        object.__setattr__(
            self,
            "source_status",
            _clean_text(self.source_status, field_name="source_status", required=True),
        )
        object.__setattr__(self, "doc_type", _clean_text(self.doc_type, field_name="doc_type"))
        object.__setattr__(self, "title", _clean_text(self.title, field_name="title"))
        object.__setattr__(self, "review_status", ReviewStatus(self.review_status))
        if not isinstance(self.passage_anchor, (dict, str)) or not self.passage_anchor:
            raise ValueError("passage_anchor is required")
        if isinstance(self.passage_anchor, str):
            object.__setattr__(self, "passage_anchor", self.passage_anchor.strip())
        limitations = _clean_limitations(self.limitations)
        # Practice is secondary context only: enforce explicit limitations.
        required = {"not_verified_law", "context_only"}
        missing = sorted(required - set(limitations))
        if missing:
            limitations = list(dict.fromkeys([*limitations, *missing]))
        object.__setattr__(self, "limitations", limitations)
        if self.score is not None and not isinstance(self.score, (int, float)):
            raise ValueError("score must be a number")
        if isinstance(self.score, bool):
            raise ValueError("score must be a number")

    @property
    def is_verified_law(self) -> bool:
        return False


@dataclass(frozen=True, slots=True)
class LegalReferenceLink:
    """Case-scoped link from a case object to a legal reference."""

    link_id: str
    case_id: str
    from_type: LinkFromType
    from_id: str
    reference_kind: ReferenceKind
    reference_id: str
    relation: LinkRelation
    created_from: CreatedFrom = CreatedFrom.CKB_CANDIDATE
    review_status: ReviewStatus = ReviewStatus.CANDIDATE
    actor_role: ActorRole = ActorRole.UNKNOWN
    epistemic_status: EpistemicStatus = EpistemicStatus.UNKNOWN
    source_anchor_ids: list[str] = field(default_factory=list)
    provenance_anchor_ids: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        object.__setattr__(self, "link_id", _as_uuid(self.link_id, field_name="link_id"))
        object.__setattr__(self, "case_id", _as_uuid(self.case_id, field_name="case_id"))
        object.__setattr__(self, "from_type", LinkFromType(self.from_type))
        object.__setattr__(self, "from_id", _as_uuid(self.from_id, field_name="from_id"))
        object.__setattr__(self, "reference_kind", ReferenceKind(self.reference_kind))
        object.__setattr__(
            self, "reference_id", _as_uuid(self.reference_id, field_name="reference_id")
        )
        object.__setattr__(self, "relation", LinkRelation(self.relation))
        object.__setattr__(self, "created_from", CreatedFrom(self.created_from))
        object.__setattr__(self, "review_status", ReviewStatus(self.review_status))
        object.__setattr__(self, "actor_role", ActorRole(self.actor_role))
        object.__setattr__(self, "epistemic_status", EpistemicStatus(self.epistemic_status))
        object.__setattr__(
            self,
            "source_anchor_ids",
            [_as_uuid(v, field_name="source_anchor_ids[]") for v in (self.source_anchor_ids or [])],
        )
        object.__setattr__(
            self,
            "provenance_anchor_ids",
            [
                _as_uuid(v, field_name="provenance_anchor_ids[]")
                for v in (self.provenance_anchor_ids or [])
            ],
        )
        object.__setattr__(self, "limitations", _clean_limitations(self.limitations))
        _validate_link_semantics(self)


def _validate_link_semantics(link: LegalReferenceLink) -> None:
    # Relation safety: this module does not allow applicability conclusions.
    if link.relation.value in APPLICABILITY_RELATIONS:
        raise ValueError(
            "relation requires owner policy; not allowed in conservative "
            "mode: " + link.relation.value
        )

    # Model inference cannot become fact/court finding.
    if link.from_type == LinkFromType.MODEL_INFERENCE:
        if link.epistemic_status in _COURT_FACT_EPISTEMIC:
            raise ValueError("model inference cannot be recorded as court finding")
        if link.epistemic_status != EpistemicStatus.MODEL_HYPOTHESIS:
            # Force explicit hypothesis status for model-inference links.
            raise ValueError("model inference links must use epistemic_status=model_hypothesis")

    if (
        link.actor_role in {ActorRole.SYSTEM}
        and link.epistemic_status == EpistemicStatus.FOUND_BY_COURT
    ):
        raise ValueError("system/model actor cannot produce court finding status")

    # Court findings must come from court actor context.
    if link.epistemic_status == EpistemicStatus.FOUND_BY_COURT and link.actor_role not in {
        ActorRole.COURT,
        ActorRole.UNKNOWN,
    }:
        raise ValueError("found_by_court epistemic status requires court actor role")

    # Practice is never verified law: it can only be contextual/candidate relevance.
    # Citing practice as a reference action is allowed, but the reference itself
    # remains secondary/non-verified (enforced by CourtPracticeReference DTO).


def validate_case_scoped_link(
    *,
    link: LegalReferenceLink,
    reference: LegalNormReference | CourtPracticeReference,
    expected_case_id: str | UUID | None = None,
) -> None:
    """Validate that a link targets a legal reference within the same case.

    Fail-closed: any scope mismatch is rejected.
    """
    case_id = _as_uuid(link.case_id, field_name="link.case_id")
    if expected_case_id is not None:
        expected = _as_uuid(expected_case_id, field_name="expected_case_id")
        if case_id != expected:
            raise ValueError("link.case_id does not match expected case scope")

    ref_case_id = _as_uuid(reference.case_id, field_name="reference.case_id")
    if ref_case_id != case_id:
        raise ValueError("case scope mismatch: link and reference belong to different cases")

    if link.reference_kind != reference.reference_kind:
        raise ValueError("reference_kind mismatch between link and reference")

    reference_id = _as_uuid(
        reference.legal_reference_id
        if isinstance(reference, LegalNormReference)
        else reference.practice_reference_id,
        field_name="reference.id",
    )
    if _as_uuid(link.reference_id, field_name="link.reference_id") != reference_id:
        raise ValueError("reference_id mismatch between link and reference")

    # Practice cannot be treated as verified law.
    if isinstance(reference, CourtPracticeReference):
        if reference.is_verified_law:
            raise ValueError("court practice reference cannot be marked as verified law")
        if link.relation not in {
            LinkRelation.CITES,
            LinkRelation.MENTIONS,
            LinkRelation.CONTEXT_ONLY,
            LinkRelation.CANDIDATE_RELEVANCE,
        }:
            raise ValueError("unsupported relation for court practice")


class LocalLegalAdapterProtocol(Protocol):
    """Minimal local adapter surface required by the CKB resolver.

    This is intentionally local/read-only. No network methods.
    """

    def get_provision_sync(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit | None: ...


@dataclass(frozen=True, slots=True)
class ResolvedLegalReference:
    """Resolution result for a case-scoped legal norm reference."""

    reference: LegalNormReference
    resolution: EditionResolution
    query_mode: str = "local_only"

    def __post_init__(self) -> None:
        if self.query_mode != "local_only":
            raise ValueError("query_mode must be local_only (no external fetch)")
        if self.reference.reference_kind != ReferenceKind.LEGAL_NORM:
            raise ValueError("only legal norm references can be resolved against legal corpus")

    @property
    def status(self) -> LegalResolutionStatus:
        return self.reference.resolution_status

    @property
    def is_fail_closed(self) -> bool:
        return self.reference.is_fail_closed


class CkbLegalReferenceResolver:
    """Resolve case-scoped legal norm references using an existing local adapter.

    Fail-closed: missing/conflicting/ambiguous provenance becomes an explicit
    non-resolved status, never a silent success.
    """

    def __init__(self, adapter: LocalLegalAdapterProtocol) -> None:
        self._adapter = adapter
        self._edition_resolver = EditionResolver(adapter)  # type: ignore[arg-type]

    @property
    def adapter(self) -> LocalLegalAdapterProtocol:
        return self._adapter

    def resolve_norm_reference(
        self,
        reference: LegalNormReference,
        *,
        as_of: date | None = None,
        need_excerpt: bool = False,
    ) -> ResolvedLegalReference:
        # Explicitly local-only: there is no code path to fetch externally.
        if reference.reference_kind != ReferenceKind.LEGAL_NORM:
            raise ValueError("only legal_norm references can be resolved")
        # need_excerpt is intentionally ignored for text payload: no norm text copying.
        # Missing/unresolved references stay fail-closed regardless of excerpt request.

        effective_as_of = as_of or reference.as_of_date
        code = reference.code
        article = reference.article
        if not code or not article:
            resolution = EditionResolution(
                status=LegalResolutionStatus.MISSING.value,
                as_of=effective_as_of,
                provision=None,
                history_available=False,
                limitations=["citation_not_structured_for_resolution"],
                details={"reason": "code_or_article_missing"},
            )
            return ResolvedLegalReference(
                reference=_apply_resolution(reference, resolution, as_of=effective_as_of),
                resolution=resolution,
            )

        # Use existing EditionResolver fail-closed semantics.
        resolution = self._edition_resolver.resolve_sync(
            code,
            article,
            as_of=effective_as_of,
            part=reference.part,
            point=reference.point,
        )
        # need_excerpt is intentionally ignored for text payload: no norm text copying.
        return ResolvedLegalReference(
            reference=_apply_resolution(reference, resolution, as_of=effective_as_of),
            resolution=resolution,
        )


def _apply_resolution(
    reference: LegalNormReference,
    resolution: EditionResolution,
    *,
    as_of: date | None,
) -> LegalNormReference:
    status = _map_resolution_status(resolution.status)
    hit = resolution.provision
    limitations = list(dict.fromkeys([*reference.limitations, *resolution.limitations]))
    if hit is not None and (not hit.text.strip()):
        # Local registry can be metadata-only.
        limitations = list(dict.fromkeys([*limitations, "metadata_only_no_full_text"]))
    if status == LegalResolutionStatus.METADATA_ONLY:
        limitations = list(dict.fromkeys([*limitations, "metadata_only_no_full_text"]))

    return LegalNormReference(
        legal_reference_id=reference.legal_reference_id,
        case_id=reference.case_id,
        reference_kind=reference.reference_kind,
        citation_raw=reference.citation_raw,
        citation_normalized=reference.citation_normalized,
        act_id=reference.act_id,
        act_external_id=reference.act_external_id
        or (hit.metadata.get("act_external_id") if hit else None),
        provision_id=reference.provision_id,
        provision_external_id=reference.provision_external_id
        or (hit.metadata.get("provision_external_id") if hit else None),
        edition_id=reference.edition_id or (hit.metadata.get("edition_id") if hit else None),
        snapshot_id=reference.snapshot_id or (hit.metadata.get("snapshot_id") if hit else None),
        manifest_hash=reference.manifest_hash
        or (hit.metadata.get("manifest_hash") if hit else None),
        record_hash=reference.record_hash or (hit.record_hash if hit else None),
        source_artifact_sha256=reference.source_artifact_sha256
        or (hit.metadata.get("source_artifact_sha256") if hit else None),
        code=reference.code or (hit.code if hit else None),
        act_title=reference.act_title or (hit.title if hit else None),
        article=reference.article or (hit.article if hit else None),
        part=reference.part or (hit.part if hit else None),
        point=reference.point or (hit.point if hit else None),
        paragraph=reference.paragraph,
        jurisdiction=reference.jurisdiction,
        territory=reference.territory,
        as_of_date=as_of,
        effective_from=hit.effective_from if hit else reference.effective_from,
        effective_to=hit.effective_to if hit else reference.effective_to,
        source_status=hit.source_status if hit else reference.source_status,
        consolidation_status=hit.consolidation_status if hit else reference.consolidation_status,
        history_available=hit.history_available if hit else reference.history_available,
        source_name=hit.source_name if hit else reference.source_name,
        source_url=hit.source_url if hit else reference.source_url,
        retrieved_at=hit.retrieved_at if hit else reference.retrieved_at,
        resolution_status=status,
        limitations=limitations,
        excerpt_ref=reference.excerpt_ref,
        created_from=reference.created_from,
        review_status=reference.review_status,
    )


def _map_resolution_status(status: str) -> LegalResolutionStatus:
    try:
        return LegalResolutionStatus(status)
    except ValueError:
        # Unknown status from resolver is fail-closed.
        return LegalResolutionStatus.EDITION_UNVERIFIED


def validate_assertion_context(
    *,
    from_type: LinkFromType | str,
    actor_role: ActorRole | str,
    epistemic_status: EpistemicStatus | str,
) -> None:
    """Fail-closed guard: model inference must not become fact/court finding."""
    from_kind = LinkFromType(from_type)
    actor = ActorRole(actor_role)
    epistemic = EpistemicStatus(epistemic_status)

    if from_kind == LinkFromType.MODEL_INFERENCE:
        if epistemic in _COURT_FACT_EPISTEMIC:
            raise ValueError("model inference cannot be recorded as court finding")
        if epistemic != EpistemicStatus.MODEL_HYPOTHESIS:
            raise ValueError("model inference must remain model_hypothesis")
    if actor == ActorRole.SYSTEM and epistemic == EpistemicStatus.FOUND_BY_COURT:
        raise ValueError("system actor cannot produce court finding")
    if epistemic == EpistemicStatus.FOUND_BY_COURT and actor not in {
        ActorRole.COURT,
        ActorRole.UNKNOWN,
    }:
        raise ValueError("court finding requires court actor role")


def assert_practice_not_verified_law(reference: CourtPracticeReference) -> None:
    """Explicit guard for callers that must not treat practice as verified law."""
    if reference.reference_kind != ReferenceKind.COURT_PRACTICE:
        raise ValueError("expected court_practice reference")
    if reference.is_verified_law:
        raise ValueError("court practice cannot be treated as verified law")
    required = {"not_verified_law", "context_only"}
    missing = required - set(reference.limitations)
    if missing:
        raise ValueError("court practice reference missing required limitations")


__all__ = [
    "APPLICABILITY_RELATIONS",
    "ActorRole",
    "CkbLegalReferenceResolver",
    "CourtPracticeReference",
    "CreatedFrom",
    "EpistemicStatus",
    "LegalNormReference",
    "LegalReferenceLink",
    "LegalResolutionStatus",
    "LinkFromType",
    "LinkRelation",
    "LocalLegalAdapterProtocol",
    "ReferenceKind",
    "ResolvedLegalReference",
    "ReviewStatus",
    "assert_practice_not_verified_law",
    "validate_assertion_context",
    "validate_case_scoped_link",
]


