"""Deterministic event identity helpers (Phase 3, D2).

Pure functions only: no DB, no LLM, no I/O. The module normalizes event
mentions, builds a stable identity key, scores mention-to-mention / event
matches, and returns an explainable merge decision.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

IDENTITY_VERSION: Final[str] = "v1"
DEFAULT_AUTO_MERGE_THRESHOLD: Final[int] = 90
DEFAULT_REVIEW_THRESHOLD: Final[int] = 60
DEFAULT_DATE_TOLERANCE_DAYS: Final[int] = 0
DEFAULT_AMOUNT_TOLERANCE_MINOR_UNITS: Final[int] = 0

_DECISION_AUTO_MERGE: Final[str] = "AUTO_MERGE"
_DECISION_REVIEW: Final[str] = "REVIEW"
_DECISION_NO_MERGE: Final[str] = "NO_MERGE"

_SPACE_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s-]+", flags=re.UNICODE)


@dataclass(frozen=True, slots=True)
class EventMentionInput:
    """Input mention/event payload for identity matching.

    The shape is intentionally small and deterministic so the same payload can
    represent an extracted mention or a normalized event candidate.
    """

    event_type: str
    factual_action_date: date | None = None
    document_date: date | None = None
    received_date: date | None = None
    amount_minor_units: int | None = None
    currency: str | None = None
    actor_text: str | None = None
    counterparty_text: str | None = None
    location_text: str | None = None
    evidence_span_id: str | None = None
    quote_text: str | None = None
    case_id: str | None = None


@dataclass(frozen=True, slots=True)
class NormalizedEventMention:
    """Normalized mention used by identity key/score functions."""

    event_type: str
    case_id: str
    factual_action_date: date | None
    document_date: date | None
    received_date: date | None
    primary_date: date | None
    primary_date_kind: str
    amount_minor_units: int | None
    currency: str
    actor_text: str
    counterparty_text: str
    location_text: str
    evidence_span_id: str
    quote_text: str
    has_provenance: bool
    anchors: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class IdentityScore:
    """Explainable identity score for two mentions/events."""

    score_total: int
    field_scores: dict[str, int]
    matched_fields: list[str]
    missing_fields: list[str]
    blockers: list[str]
    decision: str
    identity_version: str = IDENTITY_VERSION

    def to_dict(self) -> dict[str, Any]:
        """Return JSON-serializable explanation payload."""
        return {
            "identity_version": self.identity_version,
            "score_total": self.score_total,
            "decision": self.decision,
            "field_scores": dict(self.field_scores),
            "matched_fields": list(self.matched_fields),
            "missing_fields": list(self.missing_fields),
            "blockers": list(self.blockers),
        }


def _clean_text(value: str | None) -> str:
    if value is None:
        return ""
    normalized = unicodedata.normalize("NFKC", value).replace("ё", "е").replace("Ё", "Е")
    normalized = normalized.casefold().strip()
    normalized = _PUNCT_RE.sub(" ", normalized)
    normalized = _SPACE_RE.sub(" ", normalized).strip()
    return normalized


def _normalize_event_type(value: str) -> str:
    cleaned = _clean_text(value)
    return cleaned.replace(" ", "_")


def _normalize_currency(value: str | None) -> str:
    cleaned = _clean_text(value).upper().replace(" ", "")
    return cleaned


def _normalize_id(value: str | None) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _primary_date(mention: EventMentionInput) -> tuple[date | None, str]:
    if mention.factual_action_date is not None:
        return mention.factual_action_date, "factual_action_date"
    if mention.document_date is not None:
        return mention.document_date, "document_date"
    if mention.received_date is not None:
        return mention.received_date, "received_date"
    return None, "none"


def normalize_event_mention(mention: EventMentionInput) -> NormalizedEventMention:
    """Normalize mention fields for deterministic identity comparison."""

    event_type = _normalize_event_type(mention.event_type)
    case_id = _normalize_id(mention.case_id)
    actor_text = _clean_text(mention.actor_text)
    counterparty_text = _clean_text(mention.counterparty_text)
    location_text = _clean_text(mention.location_text)
    quote_text = _clean_text(mention.quote_text)
    evidence_span_id = _normalize_id(mention.evidence_span_id)
    currency = _normalize_currency(mention.currency)
    primary_date, primary_date_kind = _primary_date(mention)

    anchors: list[str] = []
    if primary_date is not None:
        anchors.append("date")
    if mention.amount_minor_units is not None:
        anchors.append("amount")
    if actor_text or counterparty_text:
        anchors.append("actor")
    if location_text:
        anchors.append("location")
    if evidence_span_id:
        anchors.append("evidence_span")

    return NormalizedEventMention(
        event_type=event_type,
        case_id=case_id,
        factual_action_date=mention.factual_action_date,
        document_date=mention.document_date,
        received_date=mention.received_date,
        primary_date=primary_date,
        primary_date_kind=primary_date_kind,
        amount_minor_units=mention.amount_minor_units,
        currency=currency,
        actor_text=actor_text,
        counterparty_text=counterparty_text,
        location_text=location_text,
        evidence_span_id=evidence_span_id,
        quote_text=quote_text,
        has_provenance=bool(evidence_span_id),
        anchors=tuple(anchors),
    )


def _bucket_date(value: date | None) -> str:
    return value.isoformat() if value is not None else "date:none"


def _bucket_amount(amount_minor_units: int | None, currency: str) -> str:
    if amount_minor_units is None:
        return "amount:none"
    currency_part = currency or "none"
    return f"amount:{currency_part}:{amount_minor_units}"


def _actor_key(actor_text: str, counterparty_text: str) -> str:
    actors = sorted(part for part in (actor_text, counterparty_text) if part)
    return "+".join(actors) if actors else "actor:none"


def build_identity_key(mention: EventMentionInput | NormalizedEventMention) -> str:
    """Build a deterministic v1 identity key.

    The key is stable for equivalent normalized mentions. Missing anchors are
    encoded explicitly; callers must not auto-merge incomplete mentions.
    """

    normalized = (
        mention
        if isinstance(mention, NormalizedEventMention)
        else normalize_event_mention(mention)
    )
    date_bucket = _bucket_date(normalized.primary_date)
    amount_bucket = _bucket_amount(normalized.amount_minor_units, normalized.currency)
    actor_bucket = _actor_key(normalized.actor_text, normalized.counterparty_text)
    location_bucket = normalized.location_text or "location:none"
    case_bucket = normalized.case_id or "case:none"
    event_type = normalized.event_type or "event:none"

    anchor_state = "complete" if _has_identity_anchors(normalized) else "incomplete"
    raw = "|".join(
        [
            IDENTITY_VERSION,
            case_bucket,
            event_type,
            date_bucket,
            amount_bucket,
            actor_bucket,
            location_bucket,
            anchor_state,
        ]
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return (
        f"{IDENTITY_VERSION}|{event_type}|{date_bucket}|{amount_bucket}"
        f"|{actor_bucket}|{location_bucket}|{digest}"
    )


def _has_identity_anchors(mention: NormalizedEventMention) -> bool:
    # Provenance is required separately; anchors here are identity attributes.
    return mention.primary_date is not None or mention.amount_minor_units is not None or bool(
        mention.actor_text or mention.counterparty_text or mention.location_text
    )


def _date_comparison(
    left: NormalizedEventMention,
    right: NormalizedEventMention,
    *,
    tolerance_days: int,
) -> tuple[str, int | None]:
    """Compare dates conservatively.

    Returns (status, score) where status is one of:
    match, conflict, missing, incomparable.
    """

    left_dates = {
        "factual_action_date": left.factual_action_date,
        "document_date": left.document_date,
        "received_date": left.received_date,
    }
    right_dates = {
        "factual_action_date": right.factual_action_date,
        "document_date": right.document_date,
        "received_date": right.received_date,
    }

    # Prefer same semantic date field when both sides have it.
    for kind in ("factual_action_date", "document_date", "received_date"):
        lval = left_dates[kind]
        rval = right_dates[kind]
        if lval is None or rval is None:
            continue
        delta = abs((lval - rval).days)
        if delta <= tolerance_days:
            return "match", 30
        return "conflict", 0

    # No common date field. If either side has no date at all -> missing.
    if left.primary_date is None or right.primary_date is None:
        return "missing", None

    # Different date kinds only (e.g. factual vs received). Do not collapse.
    return "incomparable", None


def _amount_comparison(
    left: NormalizedEventMention,
    right: NormalizedEventMention,
    *,
    tolerance_minor_units: int,
) -> tuple[str, int | None]:
    if left.amount_minor_units is None or right.amount_minor_units is None:
        return "missing", None
    if left.currency and right.currency and left.currency != right.currency:
        return "conflict", 0
    delta = abs(left.amount_minor_units - right.amount_minor_units)
    if delta <= tolerance_minor_units:
        return "match", 20
    return "conflict", 0


def _text_comparison(left: str, right: str, *, score: int) -> tuple[str, int | None]:
    if not left or not right:
        return "missing", None
    if left == right:
        return "match", score
    return "different", 0


def _actor_comparison(
    left: NormalizedEventMention, right: NormalizedEventMention
) -> tuple[str, int | None]:
    left_set = {part for part in (left.actor_text, left.counterparty_text) if part}
    right_set = {part for part in (right.actor_text, right.counterparty_text) if part}
    if not left_set or not right_set:
        return "missing", None
    if left_set == right_set:
        return "match", 25
    overlap = left_set & right_set
    if overlap:
        # Partial overlap is not an auto-merge signal but not a hard conflict.
        return "partial", 12
    return "different", 0


def score_event_match(
    left: EventMentionInput | NormalizedEventMention,
    right: EventMentionInput | NormalizedEventMention,
    *,
    date_tolerance_days: int = DEFAULT_DATE_TOLERANCE_DAYS,
    amount_tolerance_minor_units: int = DEFAULT_AMOUNT_TOLERANCE_MINOR_UNITS,
) -> IdentityScore:
    """Score two mentions/events and return explainable decision components."""

    lnorm = left if isinstance(left, NormalizedEventMention) else normalize_event_mention(left)
    rnorm = right if isinstance(right, NormalizedEventMention) else normalize_event_mention(right)

    field_scores: dict[str, int] = {
        "event_type": 0,
        "date": 0,
        "actors": 0,
        "amount": 0,
        "location": 0,
        "provenance": 0,
    }
    matched_fields: list[str] = []
    missing_fields: list[str] = []
    blockers: list[str] = []

    # Hard blockers / required checks.
    if lnorm.case_id and rnorm.case_id and lnorm.case_id != rnorm.case_id:
        blockers.append("different_case")

    if not lnorm.event_type or not rnorm.event_type:
        missing_fields.append("event_type")
        blockers.append("missing_event_type")
    elif lnorm.event_type != rnorm.event_type:
        blockers.append("different_event_types")
    else:
        field_scores["event_type"] = 20
        matched_fields.append("event_type")

    if not lnorm.has_provenance or not rnorm.has_provenance:
        blockers.append("missing_provenance")
        if not lnorm.has_provenance:
            missing_fields.append("left_evidence_span_id")
        if not rnorm.has_provenance:
            missing_fields.append("right_evidence_span_id")
    else:
        field_scores["provenance"] = 5
        matched_fields.append("provenance")

    if not _has_identity_anchors(lnorm) or not _has_identity_anchors(rnorm):
        blockers.append("no_anchors")
        if not _has_identity_anchors(lnorm):
            missing_fields.append("left_identity_anchors")
        if not _has_identity_anchors(rnorm):
            missing_fields.append("right_identity_anchors")

    date_status, date_score = _date_comparison(
        lnorm, rnorm, tolerance_days=date_tolerance_days
    )
    if date_status == "match" and date_score is not None:
        field_scores["date"] = date_score
        matched_fields.append("date")
    elif date_status == "conflict":
        blockers.append("conflicting_dates")
        missing_fields.append("date_compatible")
    elif date_status == "incomparable":
        # Different date kinds (e.g. factual vs received): cannot auto-merge.
        blockers.append("incomparable_date_kinds")
        missing_fields.append("comparable_date")
    else:
        missing_fields.append("date")

    actor_status, actor_score = _actor_comparison(lnorm, rnorm)
    if actor_status == "match" and actor_score is not None:
        field_scores["actors"] = actor_score
        matched_fields.append("actors")
    elif actor_status == "partial" and actor_score is not None:
        field_scores["actors"] = actor_score
        missing_fields.append("actors_exact")
    elif actor_status == "different":
        # Different actors are a strong signal but not always a global hard blocker.
        # For identity key safety we keep as blocker when both sides are explicit.
        blockers.append("conflicting_actors")
        missing_fields.append("actors_compatible")
    else:
        missing_fields.append("actors")

    amount_status, amount_score = _amount_comparison(
        lnorm, rnorm, tolerance_minor_units=amount_tolerance_minor_units
    )
    if amount_status == "match" and amount_score is not None:
        field_scores["amount"] = amount_score
        matched_fields.append("amount")
    elif amount_status == "conflict":
        blockers.append("conflicting_amounts")
        missing_fields.append("amount_compatible")
    else:
        missing_fields.append("amount")

    location_status, location_score = _text_comparison(
        lnorm.location_text, rnorm.location_text, score=5
    )
    if location_status == "match" and location_score is not None:
        field_scores["location"] = location_score
        matched_fields.append("location")
    elif location_status == "different":
        # Location mismatch is weak; do not hard-block, but no points.
        missing_fields.append("location_compatible")
    else:
        missing_fields.append("location")

    # Ensure deterministic order and uniqueness.
    blockers = sorted(set(blockers))
    missing_fields = sorted(set(missing_fields))
    matched_fields = sorted(set(matched_fields))

    score_total = max(0, min(100, sum(field_scores.values())))
    decision = decide_event_identity(score_total, blockers)

    return IdentityScore(
        score_total=score_total,
        field_scores=field_scores,
        matched_fields=matched_fields,
        missing_fields=missing_fields,
        blockers=blockers,
        decision=decision,
        identity_version=IDENTITY_VERSION,
    )


def decide_event_identity(
    score: IdentityScore | int,
    blockers: list[str] | tuple[str, ...] | None = None,
    *,
    auto_merge_threshold: int = DEFAULT_AUTO_MERGE_THRESHOLD,
    review_threshold: int = DEFAULT_REVIEW_THRESHOLD,
) -> str:
    """Decide merge outcome from score and blockers."""

    if isinstance(score, IdentityScore):
        score_total = score.score_total
        blocker_list = list(score.blockers)
    else:
        score_total = int(score)
        blocker_list = list(blockers or [])

    if blocker_list:
        # Conflicting/unsafe cases are NO_MERGE; missing-data-only cases are REVIEW.
        hard_conflicts = {
            "different_case",
            "different_event_types",
            "conflicting_dates",
            "conflicting_amounts",
            "conflicting_actors",
            "incomparable_date_kinds",
        }
        if any(blocker in hard_conflicts for blocker in blocker_list):
            return _DECISION_NO_MERGE
        return _DECISION_REVIEW

    if score_total >= auto_merge_threshold:
        return _DECISION_AUTO_MERGE
    if score_total >= review_threshold:
        return _DECISION_REVIEW
    return _DECISION_NO_MERGE


__all__ = [
    "DEFAULT_AUTO_MERGE_THRESHOLD",
    "DEFAULT_REVIEW_THRESHOLD",
    "IDENTITY_VERSION",
    "EventMentionInput",
    "IdentityScore",
    "NormalizedEventMention",
    "build_identity_key",
    "decide_event_identity",
    "normalize_event_mention",
    "score_event_match",
]
