"""Deterministic builder for Fact -> EvidenceSpan link plans.

Pure module: no DB, no LLM, no I/O. It only decides which evidence candidates
should be linked to a fact and with which role/status.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.verification.source_span_resolver import resolve_span

LinkRole = Literal["supports", "contradicts", "context"]
QuoteMatchStatus = Literal["exact", "normalized", "unverified"]

_REJECTED_STATUSES = frozenset({"rejected", "source_unavailable"})
_REVIEW_STATUSES = frozenset({"review_required", "needs_review"})
_CONTRADICTION_RELATIONS = frozenset({"contradicts", "contradictory", "other"})


def _norm_status(value: str | None) -> str:
    return (value or "").strip().lower()


def _norm_relation(value: str | None) -> str:
    return (value or "supports").strip().lower()


def _norm_text(value: str | None) -> str:
    return (value or "").strip()


@dataclass(frozen=True, slots=True)
class EvidenceCandidate:
    """Evidence span candidate available for linking."""

    id: str
    quote: str
    char_start: int | None = None
    char_end: int | None = None
    status: str = "extracted"
    confidence: float | None = None
    case_id: str | None = None
    source_document: str | None = None
    relation: str = "supports"


@dataclass(frozen=True, slots=True)
class FactLinkCandidate:
    """Fact-side input for link planning."""

    fact_id: str
    case_id: str
    source_quote: str
    source_document: str | None = None
    evidence_candidates: tuple[EvidenceCandidate, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class PlannedLink:
    """Deterministic link plan. No DB IDs are invented here."""

    fact_id: str
    evidence_span_id: str
    link_role: LinkRole
    quote_match_status: QuoteMatchStatus
    confidence: float
    reason: str


@dataclass(frozen=True, slots=True)
class BuildLinksResult:
    """Builder result with an explicit reason for empty/non-empty output."""

    links: tuple[PlannedLink, ...]
    reason: str


def _confidence_for_match(
    *,
    match_status: QuoteMatchStatus,
    candidate_confidence: float | None,
) -> float:
    base = 1.0 if match_status == "exact" else 0.9 if match_status == "normalized" else 0.0
    if candidate_confidence is None:
        return base
    # Keep within [0, 1] and do not inflate above the match-derived base.
    bounded = min(1.0, max(0.0, float(candidate_confidence)))
    return min(base, bounded) if base > 0.0 else bounded


def _quote_match_status(fact_quote: str, evidence_quote: str) -> QuoteMatchStatus | None:
    if not fact_quote or not evidence_quote:
        return None
    if evidence_quote == fact_quote:
        return "exact"
    # Evidence quote may contain the fact quote; resolve_span checks this deterministically.
    resolution = resolve_span(evidence_quote, fact_quote)
    if not resolution.found or resolution.method is None:
        # Also try reverse containment for exact equality after trivial strip-only mismatch
        # is not needed; resolver already handled normalization. No match.
        return None
    if resolution.method == "exact":
        return "exact"
    return "normalized"


def build_links(candidate: FactLinkCandidate) -> BuildLinksResult:
    """Build deterministic Fact->Evidence link plans.

    Rules:
    - exact quote match -> supports + exact
    - normalized quote match -> supports + normalized
    - contradictory/other relation -> contradicts
    - REJECTED/SOURCE_UNAVAILABLE evidence -> no link
    - REVIEW_REQUIRED/NEEDS_REVIEW evidence -> context link (review)
    - no candidates / no usable links -> empty list + reason
    - duplicate (fact_id, evidence_span_id, link_role) -> deduplicated
    - evidence from a different case -> no link
    """

    if not candidate.evidence_candidates:
        return BuildLinksResult(links=(), reason="no_evidence_candidates")

    fact_quote = _norm_text(candidate.source_quote)
    fact_case_id = _norm_text(candidate.case_id)
    planned: list[PlannedLink] = []
    seen: set[tuple[str, str, str]] = set()
    skipped_rejected = 0
    skipped_case = 0
    skipped_no_match = 0
    skipped_empty_id = 0

    for evidence in candidate.evidence_candidates:
        evidence_id = _norm_text(evidence.id)
        if not evidence_id:
            skipped_empty_id += 1
            continue

        if evidence.case_id is not None and _norm_text(evidence.case_id) != fact_case_id:
            skipped_case += 1
            continue

        status = _norm_status(evidence.status)
        if status in _REJECTED_STATUSES:
            skipped_rejected += 1
            continue

        relation = _norm_relation(evidence.relation)
        evidence_quote = _norm_text(evidence.quote)
        match_status = _quote_match_status(fact_quote, evidence_quote)

        if relation in _CONTRADICTION_RELATIONS:
            link_role: LinkRole = "contradicts"
            quote_status: QuoteMatchStatus = match_status or "unverified"
            reason = "contradictory_relation"
        elif status in _REVIEW_STATUSES:
            if match_status is None:
                skipped_no_match += 1
                continue
            link_role = "context"
            quote_status = match_status
            reason = "review_required_evidence"
        else:
            if match_status is None:
                skipped_no_match += 1
                continue
            link_role = "supports"
            quote_status = match_status
            reason = "exact_quote_match" if match_status == "exact" else "normalized_quote_match"

        key = (candidate.fact_id, evidence_id, link_role)
        if key in seen:
            continue
        seen.add(key)

        planned.append(
            PlannedLink(
                fact_id=candidate.fact_id,
                evidence_span_id=evidence_id,
                link_role=link_role,
                quote_match_status=quote_status,
                confidence=_confidence_for_match(
                    match_status=quote_status,
                    candidate_confidence=evidence.confidence,
                ),
                reason=reason,
            )
        )

    if planned:
        return BuildLinksResult(links=tuple(planned), reason="links_planned")

    if skipped_case and not (skipped_rejected or skipped_no_match or skipped_empty_id):
        return BuildLinksResult(links=(), reason="case_mismatch")
    if skipped_rejected and not (skipped_case or skipped_no_match or skipped_empty_id):
        return BuildLinksResult(links=(), reason="no_linkable_evidence_status")
    if skipped_no_match and not (skipped_case or skipped_rejected or skipped_empty_id):
        return BuildLinksResult(links=(), reason="no_quote_match")
    return BuildLinksResult(links=(), reason="no_linkable_candidates")


__all__ = [
    "BuildLinksResult",
    "EvidenceCandidate",
    "FactLinkCandidate",
    "LinkRole",
    "PlannedLink",
    "QuoteMatchStatus",
    "build_links",
]
